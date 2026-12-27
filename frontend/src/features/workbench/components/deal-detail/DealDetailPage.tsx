import { useCallback, useEffect, useMemo, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { Navigate, useParams } from 'react-router'

import { EmptyBlock, ErrorBlock } from '@/components/shared/AsyncState'
import { projectEdit } from '@/app/paths'
import { CaseVerifyCard } from '@/features/material-prep'

import {
  ambiguousStages,
  caseBranches,
  chainShape,
  chainSteps,
  chainSummary,
  nextCaseSource,
  trimPlan,
} from './detail-domain'
import { CaseSection, NextStageRow } from './CaseSection'
import { CaseTreeOverview } from './CaseTreeOverview'
import { LinkPreviousCaseDialog } from './LinkPreviousCaseDialog'
import { ChainStepper } from './ChainStepper'

import { DetailHeader } from './DetailHeader'
import { DetailLoadingSkeleton } from './DetailLoadingSkeleton'
import { useDelayedLoading } from './useDelayedLoading'
import { DetailRail } from './DetailRail'
import { CaseActionsSheet } from './CaseActionsSheet'
import { DealDetailDialogs } from './DealDetailDialogs'
import { ContractFileOverlays } from './ContractFileOverlays'
import { DETAIL_PAGE_CLS, DealDocLayout } from './DealDocLayout'
import type { FolderEntryMutation } from './folder-tree-types'
import { useDocPreview } from './use-doc-preview'
import { useDraftDialog } from './use-draft-dialog'
import { useDealCopilotContext, useDealDetailPage } from './use-deal-detail-page'
import { refetchContractAndCases } from './refetch-contract'
import { ActionButton, Card, ChainDot, DetailError } from './ui'
import type { FolderOwnerKind } from '../../api'
import type { DealCase } from '../../types'

/**
 * 正在预览的文件：诉讼页有两个文件来源——右栏的合同文件夹（kind=contract）
 * 与案件卡里的案件文件夹（kind=case，诉讼项目的文件主体）。预览画布同一套
 * （FilePreviewCard + OnlyOffice），kind/ownerId 决定取文件与保存回写走哪条通道
 * （后端 OnlyOffice 域注册表按路径前缀分发：/contracts/ 与 /cases/）。
 */
type PickedFile = {
  kind: FolderOwnerKind
  ownerId: number
  subpath: string
  name: string
  size?: number
  modified_at?: string
  mtime?: number
}

/**
 * 52 号定则：过去在时间轴（案件节日志按日叙事），未来在右栏（期限只在这里预警）。
 * 左列只放案件本身（程序链 + 下一步），合同层面的当事人/收款/补充协议/要素全在右栏卡里。
 * 数据组装与助手上下文绑定在 use-deal-detail-page，与 NonLitDetailPage 共用。
 */
export function DealDetailPage() {
  const { id } = useParams<{ id: string }>()
  /**
   * 正在发起审查的文件（null = 抽屉关闭）。
   * 诉讼页的合同也要能走 AI 审查——起诉状/和解协议同样是「AI 出建议、律师逐条决策」。
   */
  const [reviewTarget, setReviewTarget] = useState<{ subpath: string; name: string } | null>(null)
  const { contractId, valid, d, deal, plan, ordered, deadlines, contacts, money, next } = useDealDetailPage(id)
  /** stepper 跳转后的短暂高亮环（案件 id） */
  const [hl, setHl] = useState<number | null>(null)
  /**
   * 「树里这一条是不是正在预览的那份」：先按 kind/ownerId 分到同一绑定文件夹，再比路径——
   * 命中的必须是正在看的文件本身或其祖先目录，同文件夹其它条目改名/删除不能关掉预览。
   */
  const pickedStillMine = useCallback((ev: FolderEntryMutation, cur: PickedFile) => {
    if (cur.kind !== ev.kind || cur.ownerId !== ev.ownerId) return false
    // rename 的旧路径是 from（to 是新路径，预览不可能已指向它）；delete 是 subpath 本身
    const affected = ev.type === 'rename' ? ev.from : ev.subpath
    return cur.subpath === affected || cur.subpath.startsWith(`${affected}/`)
  }, [])

  const {
    picked,
    setPicked,
    immersive,
    setImmersive,
    closePreview,
    onFolderMutated,
    docSideBySide,
    doc,
  } = useDocPreview<PickedFile>({ isStale: pickedStillMine })
  const guardDirty = doc.guard
  const markDirty = doc.markDirty

  /** 合同文件夹的文件 → 预览（右栏合同文件夹树） */
  const openContractFile = useCallback(
    (f: { subpath: string; name: string; size?: number; modified_at?: string; mtime?: number }) => {
      guardDirty(() => setPicked({ ...f, kind: 'contract', ownerId: deal?.id ?? 0 }))
    },
    // setPicked 是 useState 的 dispatcher（引用恒定），列进依赖只为满足 exhaustive-deps
    [deal?.id, guardDirty, setPicked],
  )
  /** 案件文件夹的文件 → 预览（左栏案件卡；ownerId 是案件 id）。柯里化：案件 id 在 map 里 */
  const openCaseFile =
    (caseId: number) =>
    (f: { subpath: string; name: string; size?: number; modified_at?: string; mtime?: number }) => {
      guardDirty(() => setPicked({ ...f, kind: 'case', ownerId: caseId }))
    }

  /** 「生成文书」弹窗：成稿落回本页画布（同样走脏标记拦截） */
  const draft = useDraftDialog((f) => guardDirty(() => setPicked(f)))

  /**
   * 新案件的默认名称。有双方当事人就拼「甲诉乙+案由」（律师的习惯写法），
   * 否则退回「合同名·阶段」——一律给可改的默认值，不让律师从空框开始打字。
   */
  const defaultCaseName = useMemo(() => {
    const cause = ordered.at(-1)?.cause ?? ''
    const a = deal?.parties?.client
    const b = deal?.parties?.other
    if (a && b) return `${a}诉${b}${cause}`
    return `${deal?.client ?? ''}·${next ?? ''}`
  }, [deal?.parties?.client, deal?.parties?.other, deal?.client, ordered, next])

  /**
   * 顶部那块画什么，由「这个委托下有几条程序线」决定（判据见 caseBranches / chainShape）：
   *
   * - `single`（一个案件）→ **什么都不画**。单案的「一审 · 在办 · 顺德法院」在下面那张
   *   案件卡的卡头与 meta 行里一个字段不少，进度条只是把它抄了一遍；「下一步是什么」
   *   由最下方的 NextStageRow 回答，且带按钮，比一个空心点有用。
   * - `chain`（多案但在同一条线）→ 横向进度条，砍掉永远空着的节点（trimPlan）。
   * - `multi`（多条互不相干的线）→ 一棵可展开的**树**（项目 → 程序线 → 案件，见 CaseTreeOverview）。
   * - `none`（一个案件都还没立）→ 只有合同勾了阶段时才画（那是**约定的代理范围**，
   *   与「走这边」无关）；阶段也没勾就和左列的空态卡重复，不画。
   */
  const branches = useMemo(() => caseBranches(ordered), [ordered])
  const shape = chainShape(branches)
  const showStepper = shape === 'chain' || (shape === 'none' && plan.length > 0)
  /**
   * 顶部总览：`multi` 一律画**一棵树**（项目 → 程序线 → 案件），见 CaseTreeOverview。
   * 树把层级摊开，所以下面的案件卡不再重复分组标题：结构在上面的树里看一次就够。
   */
  const showOverview = shape === 'multi'
  /** 新建下一程序案件时接在谁后面：最后一个已启动阶段恰好一个案件才接（否则留空） */
  const nextSource = useMemo(() => nextCaseSource(plan), [plan])
  /**
   * 页头的代理阶段 chip：直接取**未被 trimPlan 裁剪**的计划——
   * 页头回答「合同约定了哪些程序」，进度条回答「走到哪了」，两件事。
   * 只在顶部既不画进度条也不画程序图时传（single / none）；multi 的泳道图已有
   * 阶段列头、卡头也有阶段名，页头再来一排 chip 就是三遍。
   */
  const stageChips = useMemo(() => plan.map((p) => ({ stage: p.stage, state: p.state })), [plan])
  /**
   * 主列的分组：`multi` 按程序线分组（同一条线上的案件挨着放、带标题），
   * 其余形态就是把所有案件当一个组——单案/单链上分组没有意义。
   */
  const caseGroups = useMemo(() => (shape === 'multi' ? branches : [ordered]), [shape, branches, ordered])
  const steps = useMemo(() => chainSteps(trimPlan(plan)), [plan])
  const ambiguous = useMemo(() => ambiguousStages(plan), [plan])

  /* 三个创建动作都接了真实表单：记日志（案件卡内联输入）/ 新增期限 / 新建下一程序案件
     （见 CaseSection + quick-capture / AddDeadlineDialog / AddCaseDialog） */
  const onCreateNext = useCallback(() => setCaseOpen(true), [])

  /** 新增期限弹窗（右栏「期限」节的 ＋ 新增） */
  const [deadlineOpen, setDeadlineOpen] = useState(false)
  /** 新建下一程序案件弹窗 */
  const [caseOpen, setCaseOpen] = useState(false)
  /**
   * 「办理」抽屉。`id` 是当前案件，也是**作用域开关**：
   * - 从案件卡打开 → 有 id，抽屉只摆「本案级」（立案 / 担保 / 所函与用印）；
   * - 从页头打开 → `null`，只摆项目级（OA 立案 / 开票 / 归档）。
   * 两处共用同一个抽屉和同一份运行态，区别只在作用域，不在两套代码。
   * 合同级的一次性动作（建卷 / 开票 / 归档）**不进案件抽屉**：一个委托只做一次，
   * 摆在某个审级的抽屉里会让人以为二审要再做一遍。
   */
  const [actionsFor, setActionsFor] = useState<{ id: number | null; label: string } | null>(null)
  /**
   * 「关联前序案件」正在补血缘的案件（null = 弹窗关闭）。
   *
   * 入口只在 `multi` 形态的案件卡上露：那种页面每一行都是一条独立程序线，
   * 「这一案接在谁后面」正好是缺的那块信息；单案/单链没有这个缺口。
   */
  const [linkFor, setLinkFor] = useState<DealCase | null>(null)
  /** 刚建好的案件 id：等它出现在 ordered 里再滚过去高亮（列表刷新是异步的） */
  const [newCaseId, setNewCaseId] = useState<number | null>(null)
  /**
   * 期限/日志写完后要刷的三处：合同（合同直挂期限）、案件（时间轴里的日志与日志级
   * 期限）、案件直挂提醒（开庭这类）——缺一处就会出现「记了但列表里没有」。
   */
  const queryClient = useQueryClient()
  const onScheduleChanged = useCallback(() => {
    refetchContractAndCases(queryClient, contractId)
    void queryClient.invalidateQueries({ queryKey: ['workbench', 'case-reminders', contractId] })
  }, [queryClient, contractId])

  /** 记收款弹窗：粘贴到账短信 / 拖发票进来（见 PaymentDialog） */
  const [payOpen, setPayOpen] = useState(false)
  /**
   * 收费节里的写操作完成后刷新合同 + 案件：统计格 / 收款徽标 / 案件卡的钱都由合同数据算出，
   * 只刷收费节自己的发票列表会出现「票挂上了、已开票还是 ¥0」的半新半旧状态。口径见 refetch-contract.ts。
   */
  const onMoneyChanged = useCallback(() => {
    refetchContractAndCases(queryClient, contractId)
  }, [queryClient, contractId])

  const onAddPayment = useCallback(() => setPayOpen(true), [])

  // 本页就是「这个委托」——把全局助手绑到该委托的业务上下文（详见 use-deal-detail-page）
  useDealCopilotContext(deal, '委托详情')

  const jump = useCallback((caseId: number) => {
    // 减少动态偏好下用即时滚动：smooth 是装饰，不是信息
    const reduce = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
    document.getElementById('case-' + caseId)?.scrollIntoView({
      behavior: reduce ? 'auto' : 'smooth',
      block: 'start',
    })
    setHl(caseId)
  }, [])

  /**
   * 建案成功后滚过去。建完立刻 scrollIntoView 是找不到节点的（案件列表还在重取），
   * 所以以「新 id 真的出现在 ordered 里」为触发条件，出现一次即用掉这次意图。
   */
  useEffect(() => {
    if (newCaseId == null) return
    if (!ordered.some((c) => c.id === newCaseId)) return
    jump(newCaseId)
    setNewCaseId(null)
  }, [newCaseId, ordered, jump])
  useEffect(() => {
    if (hl == null) return
    const t = window.setTimeout(() => setHl(null), 1800)
    return () => window.clearTimeout(t)
  }, [hl])

  const showSkeleton = useDelayedLoading(d.isLoading)
  if (!valid) return <Navigate to="/projects" replace />
  if (d.isLoading) {
    return <DetailLoadingSkeleton variant="deal" visual={showSkeleton} />
  }
  if (d.error || !deal) {
    return <DetailError error={d.error ?? '委托不存在'} onRetry={() => d.refetch()} />
  }
  return (
    <main className={DETAIL_PAGE_CLS}>
      <DetailHeader
        deal={deal}
        /* 画了进度条（chain）或程序图（multi）时，阶段已在顶部/卡头说过，页头不再重复 */
        stageChips={showStepper || showOverview ? undefined : stageChips} deadlines={deadlines} today={d.today}
        onOpenActions={() => setActionsFor({ id: null, label: '' })}
      />

      {showOverview ? (
        <CaseTreeOverview cases={ordered} onJump={jump} />
      ) : showStepper ? (
        <ChainStepper steps={steps} summary={chainSummary(plan)} onJump={jump} />
      ) : null}

      {/* Bot 入口只在导航栏（全局侧边栏 CopilotPanel，⌘J 同效）：页面内既不挂
          对话区、页头也不放按钮，避免与导航栏入口重复 */}
      {/* 文档单独成栏（四态见 DealDocLayout）。要点是**档案卡不再跟着文档变宽**：
          此前预览长在档案卡里，为了塞下 A4 只能把整张卡拉到 720–780px，期限/
          当事人/收费被摊成一排空行，看着像侧栏被人硬拽开；而卡里那点高度
          （70vh 再扣 DS 工具栏）连一页都放不下。
          横/竖排与文档宽度归 DealDocLayout；这里只负责「案件链写在左列」。 */}
      <DealDocLayout
        kind={picked?.kind ?? 'contract'}
        picked={picked}
        docSideBySide={docSideBySide}
        ownerId={picked?.ownerId ?? deal.id}
        widthStorageKey="fachuan:deal:preview-width"
        immersive={immersive}
        onToggleImmersive={() => setImmersive((v) => !v)}
        onClose={closePreview}
        onSaved={() => void d.refetch()}
        onReview={picked?.kind === 'contract' ? (f) => setReviewTarget(f) : undefined}
        onDirtyChange={markDirty}
        rail={
          <DetailRail
            deadlines={deadlines}
            today={d.today}
            contactGroups={contacts}
            team={deal.team}
            deal={deal}
            moneyRows={money}
            onAddDue={() => setDeadlineOpen(true)}
            onAddPayment={onAddPayment}
            onMoneyChanged={onMoneyChanged}
            onOpenFile={openContractFile}
            onReviewFile={(f) => setReviewTarget(f)}
            folderSelectedSubpath={picked?.kind === 'contract' ? picked.subpath : null}
            onFolderMutated={onFolderMutated}
          />
        }
      >
        {/* 左列占满 `DETAIL_PAGE_CLS` / `COLUMNS_CLS` 给出的主列（1680 封顶时约 1220）：
            此前单案在这里又加了一层 `max-w-[880px]`，而右栏仍贴到容器最右，中间就
            出现 400–800px 的纯白空洞（本次修复的根因之一）。列宽统一由外层 container
            决定，卡内不再二次限宽；多案瀑布流在 `min-[1900px]` 仍自己分两列。 */}
        <div className="min-w-0">
          {d.casesError ? (
            /* 案件列表错不能当空列表：律师会读成「本案没有程序」 */
            <ErrorBlock
              error={d.casesError}
              onRetry={() => d.refetch()}
              retryText="重试"
              className="px-5 py-4 text-body"
            />
          ) : plan.length === 0 ? (
            <Card>
              <EmptyBlock
                className="px-5 py-8 text-body text-muted-foreground"
                action={<ActionButton to={projectEdit(deal.id)} sm>去编辑代理阶段</ActionButton>}
              >
                合同没有勾选代理阶段，也还没有立案的程序
              </EmptyBlock>
            </Card>
          ) : (
            /* 超宽屏瀑布流两列：卡片高度本就不同，columns 顺次填充不留 grid 行对齐的空格子。
               仅两案及以上才分栏——单案分栏会让卡片只占半宽、右侧留白反而更空 */
            <div
              className={
                'space-y-[18px] ' +
                (ordered.length >= 2 && !docSideBySide
                  ? 'min-[1900px]:columns-2 min-[1900px]:gap-[18px] min-[1900px]:space-y-0'
                  : '')
              }
            >
              {/* 一条程序线 = 一张卡（用户 2026-11-29：同一个子项目的子子项目收进一张卡，
                  靠时间轴区分；只有同层级时（一审 → 二审 → 执行）也是同一张卡里的三段）。
                  卡内不再画分组标题：树里已经说过一遍。 */}
              {caseGroups.map((group) => (
                <Card
                  key={group[0]?.id ?? 0}
                  className={
                    'overflow-hidden ' +
                    (ordered.length >= 2 ? 'min-[1900px]:mb-[18px] min-[1900px]:break-inside-avoid' : '')
                  }
                >
                  {group.map((c, i) => (
                    <div
                      key={c.id}
                      className={
                        'grid grid-cols-[40px_minmax(0,1fr)] max-[680px]:grid-cols-[24px_minmax(0,1fr)] ' +
                        (i > 0 ? 'border-t border-border ' : '')
                      }
                    >
                      {/* 时间轴：点 + 上下连接线（首段不画上线、末段不画下线）。
                          点对齐段头标题的行盒中心，不按段头块中心——见 ChainDot。
                          「已结 / 在办」的区分全部落在这一列：点的大小与颜色（在办=蓝环）、
                          段间线的轻重、以及段头标题的字号字重——**不再给整段铺底色**。
                          一层底色看起来是「区分」，实际上是给卡里又加了一个面：
                          卡(白) → 段(灰) → 当事人块(近白) 三层叠起来，一屏三段就是九层面，
                          这正是「灰得累」的真正来源（参考项目 visual-style.md:30-31
                          把灰白深浅定为自由审美而非语义，分层交给字号与线）。 */}
                      <ChainDot state={c.done ? 'done' : 'cur'} size={c.done ? 9 : 13} top={i > 0} bottom={i < group.length - 1} />
                      <div className="min-w-0">
                        <CaseSection
                          c={c}
                          projectId={contractId}
                          hideGroupName={group.length > 1}
                          ambiguous={ambiguous.has(c.proc)}
                          highlighted={hl === c.id}
                          onLogSaved={onScheduleChanged}
                          onOpenActions={setActionsFor}
                          onOpenFile={openCaseFile(c.id)}
                          onDraft={draft.openFor}
                          onLinkPrevious={setLinkFor}
                          showLineageHint={shape === 'multi'}
                          selectedSubpath={picked?.kind === 'case' && picked.ownerId === c.id ? picked.subpath : null}
                          onFolderMutated={onFolderMutated}
                        />
                        <CaseVerifyCard caseId={c.id} />
                      </div>
                    </div>
                  ))}
                </Card>
              ))}
            </div>
          )}
          {next && !d.casesError && (
            <div className="mt-[18px]">
              <NextStageRow stage={next} onCreate={onCreateNext} />
            </div>
          )}
        </div>
      </DealDocLayout>

      <ContractFileOverlays
        ownerId={deal.id}
        client={deal.parties?.client}
        reviewTarget={reviewTarget}
        onReviewClose={() => setReviewTarget(null)}
      />

      <DealDetailDialogs
        contractId={contractId}
        deal={deal}
        ordered={ordered}
        next={next}
        nextCaseSource={nextSource}
        defaultCaseName={defaultCaseName}
        payOpen={payOpen}
        onPayClose={() => setPayOpen(false)}
        onPaymentSaved={onMoneyChanged}
        caseOpen={caseOpen}
        onCaseClose={() => setCaseOpen(false)}
        onCaseSaved={(caseId) => {
          // 建完先刷合同+案件；滚动由上面的 effect 在「id 出现」时接手
          refetchContractAndCases(queryClient, contractId)
          setNewCaseId(caseId)
        }}
        onScheduleSaved={onScheduleChanged}
        deadlineOpen={deadlineOpen}
        onDeadlineClose={() => setDeadlineOpen(false)}
        doc={doc}
        draft={draft}
      />

      {/* 补录血缘：改完重新取合同+案件，顶部的形态会跟着从「多条线」变成「一条线」 */}
      <LinkPreviousCaseDialog
        open={linkFor !== null}
        current={linkFor}
        cases={ordered}
        onClose={() => setLinkFor(null)}
        onSaved={() => refetchContractAndCases(queryClient, contractId)}
      />

      {/* 办理：两个互斥作用域，进哪个看 `actionsFor.id`（见 CaseActionsSheet 抬头） */}
      <CaseActionsSheet
        open={actionsFor !== null}
        onClose={() => setActionsFor(null)}
        caseId={actionsFor?.id ?? null}
        caseLabel={actionsFor?.label ?? ''}
        contractId={contractId}
        contractName={deal.client}
        litigation={deal.lit}
        invoicedAmount={deal.totalInvoiced}
        oaCaseNumber={deal.no}
        oaUrl={deal.oaUrl}
        oaGuid={deal.oaGuid}
        archived={deal.status === 'archived'}
        onChanged={() => refetchContractAndCases(queryClient, contractId)}
      />
    </main>
  )
}
