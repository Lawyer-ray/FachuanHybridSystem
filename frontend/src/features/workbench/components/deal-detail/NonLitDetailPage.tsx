import { useCallback, useMemo, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { Navigate, useParams } from 'react-router'
import { toast } from 'sonner'

import { useUiPendingAction } from '@/features/copilot/ui-tools/contract'

import { DETAIL_PAGE_CLS, DealDocLayout, type PickedFile } from './DealDocLayout'
import { DetailLoadingSkeleton } from './DetailLoadingSkeleton'
import { useDelayedLoading } from './useDelayedLoading'
import type { FolderEntryMutation } from './folder-tree-types'
import { useDocPreview } from './use-doc-preview'
import { DetailHeader } from './DetailHeader'
import { CaseActionsSheet } from './CaseActionsSheet'
import { DetailRail } from './DetailRail'
import { ContractFileOverlays } from './ContractFileOverlays'
import { ServiceItemStream } from './ServiceItemStream'
import { PhaseListCard } from './PhaseListCard'
import { ContractFolderSection } from './ContractFolderSection'
import { AdvisorWorkbench, CrossBorderWorkbench } from './nonlit-workbench'
import { ClientUploadAction } from './ClientUploadAction'
import { parseDraftStages } from './phase-draft-from-stages'
import { PHASE_DESIGN_APPLY_EVENT } from './phase-design-events'
import { useContractLogs } from './use-contract-logs'
import type { ContractLogRow } from '../../api'
import { byDateDescThenTitle } from './service-items'
import { ServiceLogDialog } from './ServiceLogDialog'
import { ServiceLogList } from './ServiceLogList'
import { useServiceItems } from './use-service-items'
import { useSpecialPhases } from './use-special-phases'
import { listFolderEntries } from '../../api'
import { NonLitDetailDialogs } from './NonLitDetailDialogs'
import { NonLitTermBar } from './NonLitTermBar'
import { NonLitIntakeSlot, NonLitProposalSlot } from './NonLitIntakeSlot'
import { useDealCopilotContext, useDealDetailPage } from './use-deal-detail-page'
import { refetchContractAndCases } from './refetch-contract'
import { usePhaseFileActions } from './use-phase-file-actions'
import { Card, DetailError, RailSection } from './ui'

/**
 * 非诉工作台那一段的纵向栅格。
 *
 * 三个工作台组件返回的都是**一串 <Card> 兄弟节点**（Fragment 直接展开），
 * `DealDocLayout` 的 `space-y-[18px]` 只作用于「本层与相邻层」，管不到本层内部的
 * 兄弟卡——不在这里补栅格，卡就是贴死的（实测第 2 张 bottom === 第 3 张 top）。
 *
 * 用 `flex flex-col gap-[18px]` 而不是 `space-y-*`：本层内可能整段为空（无内容时
 * 返回 null），space-y 会给「第一个非空子元素」打 margin-top 依赖相邻选择器，
 * 有子元素条件渲染时容易算错；flex gap 只认实际参与布局的孩子，稳。
 */
const NONLIT_STACK = 'flex flex-col gap-[18px] mb-[18px]'

/**
 * 非诉项目详情页。
 *
 * 与争议解决详情页的差别只在**左栏**：诉讼是案件程序链，非诉是合同工作本身。
 *
 * **非诉内部还有两种工作脊椎**（54 号原型的结论：推进方式本质不同）：
 * - 常法顾问（caseType=advisor）：按「哪天做了什么」推进 → **服务事项流**
 * - 专项服务（caseType=special）：按合同约定的阶段交付 → **阶段与交付物表**
 *   阶段可设计（含层级与验收标准），交付物就地编辑；右栏顶端是**真实的合同
 *   文件夹卡**（绑定 / 改绑定 / 新建子夹 / 拖入上传 / 点文件就地预览）。
 *
 * 判据是后端 case_type 代码值，不是页面里的猜测：阶段接口未上线时专项页仍给出
 * 「阶段与交付物」的空态（并告诉律师怎么建阶段），而不是默默退回流水视图。
 *
 * 右栏（期限 / 当事人 / 律师 / 收费 / 合同要素 / 文件夹）完全复用——那些都是合同
 * 层面的事实，与诉讼非诉无关。数据组装与助手上下文绑定在 use-deal-detail-page。
 *
 * **文件夹卡为什么在 aside 而不是事实卡里**（专项页）：这类项目的主产物就是那棵
 * 目录树，放在期限/当事人/收费之后要滚过两屏才看得到；而它的能力（绑定、浏览、
 * 新建、上传、点开预览）与位置无关——用的仍是 ContractFolderSection 同一份实现。
 */
export function NonLitDetailPage() {
  const { id } = useParams<{ id: string }>()
  const { valid, d, deal, deadlines, contacts, money, next } = useDealDetailPage(id)
  const qc = useQueryClient()

  /** 用户手动指定的事项源目录（null = 自动识别「办案」） */
  const [manualSource, setManualSource] = useState<string | null>(null)
  /** 今天（yyyy-mm-dd）：服务期条与「今天」高亮共用，跨天刷新时只改这一处 */
  const todayStr = useMemo(() => {
    const n = new Date()
    return `${n.getFullYear()}-${String(n.getMonth() + 1).padStart(2, '0')}-${String(n.getDate()).padStart(2, '0')}`
  }, [])
  const [payOpen, setPayOpen] = useState(false)
  /** 「记事项」弹窗（常法：写一条日志 + 可选的往来素材） */
  const [logOpen, setLogOpen] = useState(false)
  /** 正在改的那条手记（null = 新建） */
  const [editingLog, setEditingLog] = useState<ContractLogRow | null>(null)
  /** 新增期限弹窗（非诉没有案件卡，期限一律挂合同） */
  const [deadlineOpen, setDeadlineOpen] = useState(false)
  /** 新建下一程序案件（非诉项目通常没有阶段，只有数据漂移时才会出现这一行） */
  const [caseOpen, setCaseOpen] = useState(false)
  /**
   * 「办理」抽屉。非诉 / 顾问项目**没有案件**，所以只能从页头进，而且只有
   * 项目级两件（OA 立案 / 项目归档）——它们是这类项目唯一需要跑外部系统的动作
   * （旧版把入口只挂在案件卡上，等于非诉项目完全没有 OA 立案入口）。
   */
  const [actionsOpen, setActionsOpen] = useState(false)
  const onScheduleChanged = useCallback(() => {
    const id = deal?.id
    if (id == null) return
    refetchContractAndCases(qc, id)
    void qc.invalidateQueries({ queryKey: ['workbench', 'case-reminders', id] })
  }, [qc, deal?.id])
  /** 正在发起审查的文件（null = 抽屉关闭） */
  const [reviewTarget, setReviewTarget] = useState<{ subpath: string; name: string } | null>(null)
  /**
   * 非诉页的预览只有合同文件夹这一个来源，所以「是否同一份」先认 contract + 本项目 id，
   * 再比路径：命中的必须是正在看的文件本身或其祖先目录，同文件夹里其它条目改名/删除
   * 不能把预览关掉（诉讼页同口径，见 use-doc-preview 的说明）。
   * 必须在 hook 之前定义：hook 会把它收进 onFolderMutated 的依赖里。
   */
  const contractFileStale = useCallback(
    (ev: FolderEntryMutation, cur: PickedFile) => {
      if (ev.kind !== 'contract' || ev.ownerId !== deal?.id) return false
      // rename 的旧路径是 from（to 是新路径，预览不可能已指向它）；delete 是 subpath 本身
      const affected = ev.type === 'rename' ? ev.from : ev.subpath
      return cur.subpath === affected || cur.subpath.startsWith(`${affected}/`)
    },
    [deal?.id],
  )

  const {
    picked,
    immersive,
    setImmersive,
    openPreview,
    closePreview,
    onFolderMutated,
    docSideBySide,
    doc,
  } = useDocPreview<PickedFile>({ isStale: contractFileStale })
  const markDirty = doc.markDirty

  const svc = useServiceItems('contract', deal?.id ?? null, { sourceSubpath: manualSource })
  /**
   * 事务（往来）= 一条日志（与诉讼的 CaseLog 同构）。它与目录派生的事项**并列**：
   * 目录是「有产的活」，日志是「记的一笔」——两者都要进事项流，按日期倒序混排。
   */
  const cl = useContractLogs(deal?.id ?? null)
  const serviceItems = useMemo(
    () => [...cl.items, ...svc.items].sort(byDateDescThenTitle),
    [cl.items, svc.items],
  )
  /**
   * 专项服务：阶段树 + 交付物（54 号原型脊椎）。两类非诉都调它（就是两次读请求），
   * 但只有专项页渲染——放在组件顶层是为了让分流不靠条件 Hook。
   */
  const special = useSpecialPhases('contract', deal?.id ?? null)
  const isSpecial = deal?.caseType === 'special'
  /**
   * 跨境合同审查（泰国工厂租赁）：项目名带「合同审查」的专项服务走跨境工作台。
   *
   * 判据只能是合同名——后端 case_type 只有 special / advisor 两个代码值，
   * 而跨境审查与关厂清盘在流程上不是一回事（前者是合同正文逐条审 + 外国法核验，
   * 后者是阶段与交付物）。没有这一层，泰国租赁项目会落到「设计阶段 / 校验交付物」卡上。
   */
  const isCrossBorder = isSpecial && (deal?.client ?? '').includes('合同审查')

  useDealCopilotContext(deal, '非诉项目详情')

  /**
   * Bot 的「改阶段设计草稿」在本页落地。
   *
   * 正常路径：执行器直接广播 window 事件（页面已挂载，`PhaseListCard` 收到就起稿）。
   * 这条 hook 兜的是**排队**那一路——动作落在还没挂载的项目页上时，`runUiTool`
   * 先排队再跳转，页面挂载后由这里把同一份载荷重新广播出去。两条路都走同一个
   * 事件名，页面侧只认那一个。
   */
  useUiPendingAction('/projects', (request) => {
    if (request.action !== 'ui_phase_design_apply') return
    const stages = parseDraftStages(request.args?.stages)
    if (stages && stages.length > 0) {
      window.dispatchEvent(new CustomEvent(PHASE_DESIGN_APPLY_EVENT, { detail: { stages } }))
    }
  })

  const tree = special.tree
  const { fileCountOf, draftIntoPhase } = usePhaseFileActions({
    tree,
    saveStages: special.saveStages,
    openPreview,
  })

  const showSkeleton = useDelayedLoading(d.isLoading)
  if (!valid) return <Navigate to="/projects" replace />
  if (d.isLoading) {
    // 同形骨架复用 DETAIL_PAGE_CLS 与一屏减页头的最小高度，数据到手换真内容时纵向不跳；
    // 前 300ms 只留同底色空容器与 sr-only 播报，不闪灰块。
    return <DetailLoadingSkeleton variant="nonlit" visual={showSkeleton} />
  }
  if (d.error || !deal) {
    return <DetailError error={d.error ?? '项目不存在'} onRetry={() => d.refetch()} />
  }

  /** 右栏事实卡的完整入参（未预览 / 退到左栏底部两处都要用）；deal 由上一行守卫收窄为非空 */
  const railProps = {
    deadlines,
    today: d.today,
    contactGroups: contacts,
    team: deal.team,
    deal,
    moneyRows: money,
    onOpenFile: openPreview,
    onReviewFile: (f: { subpath: string; name: string }) => setReviewTarget(f),
    onAddDue: () => setDeadlineOpen(true),
    onAddPayment: () => setPayOpen(true),
    // 发票关联/解除改了合同的开票金额：刷新合同（统计格、收款徽标、案件卡的钱）
    onMoneyChanged: () => refetchContractAndCases(qc, deal.id),
  }

  return (
    <main className={DETAIL_PAGE_CLS}>
      <DetailHeader
        deal={deal}
        deadlines={deadlines}
        today={d.today}
        onOpenActions={() => setActionsOpen(true)}
        extraActions={<ClientUploadAction deal={deal} />}
      />

      {/* 周期轴：常法 → 服务期 + 事项刻度；专项 → 项目周期 + 阶段里程碑 */}
      <NonLitTermBar
        from={deal.from}
        to={deal.to}
        today={todayStr}
        isSpecial={isSpecial}
        tree={tree}
        /* 周期轴只上办案产物：往来（邮件往来里那些）又多又碎，上轴会把刻度挤满 */
        serviceItems={svc.workItems}
      />

      {/* 栅格三态（就地编辑）：① 左内容 + 右事实卡；② 净宽≥1100 时文档在右、事实卡退左栏底部；
          ③ 净宽不足时文档通栏、事实卡在其下。判定口径与实现见 DealDocLayout / use-net-width。 */}
      <DealDocLayout
        picked={picked}
        docSideBySide={docSideBySide}
        ownerId={deal.id}
        immersive={immersive}
        onToggleImmersive={() => setImmersive((v) => !v)}
        onClose={closePreview}
        onSaved={() => void d.refetch()}
        onReview={(f) => setReviewTarget(f)}
        onDirtyChange={markDirty}
        aside={
          isSpecial ? (
            /* 专项项目的**真实**合同文件夹：绑定 / 改绑定 / 新建子夹 / 拖入上传 /
               点文件就地预览，全在这一张卡里。放在右栏顶端而不是事实卡底部：
               这类项目的主产物就是文件夹，律师一进页就该看见它（此前这里是
               一棵「由阶段树派生」的只读清单，「＋ 新建文件夹」只弹一句
               「正在开发中」——磁盘上有绑定、有目录，界面上却既不能设也不能看）。 */
            <Card>
              <ContractFolderSection
                contractId={deal.id}
                standalone
                selectedSubpath={picked?.subpath ?? null}
                onOpenFile={openPreview}
                onReviewFile={(f) => setReviewTarget(f)}
                onFolderMutated={onFolderMutated}
              />
            </Card>
          ) : null
        }
        rail={
          <DetailRail
            {...railProps}
            showFolder={!isSpecial}
            folderSelectedSubpath={picked?.subpath ?? null}
            onFolderMutated={onFolderMutated}
          />
        }
      >
        {/* 非诉工作台：按脊椎分流到对应的一屏（数据全部来自真实来源）。
            包一层是因为工作台返回的都是一串 <Card>（Fragment 直接展开成一排兄弟），
            栅格由这一层统一给——**必须写在这里**：`DealDocLayout` 的 space-y 作用在本层
            与下层之间，管不到本层内部的兄弟卡，漏写就是两张卡贴死（实测 bottom === top）。

            专项服务**没有工作台**：那一屏的主交互就是下面的阶段与交付物表，
            读数（阶段 / 已完成 / 进行中 / 交付物 / 完成度）已经并进那张表的卡头——
            原先这里另挂一张只读的「阶段进度」卡，下半截又把同一棵阶段树列了一遍，
            与下面的 `PhaseTable` 逐行重复，2026-12 整体并表、不再套一层版面。 */}
        <div className={NONLIT_STACK}>
          <NonLitIntakeSlot />
          {isCrossBorder ? (
            <CrossBorderWorkbench deal={deal} tree={tree} today={todayStr} />
          ) : isSpecial ? (
            /* 专项没有工作台卡：主交互就是下方的阶段与交付物表（读数在它的卡头） */
            null
          ) : deal.caseType === 'advisor' ? (
            <AdvisorWorkbench deal={deal} items={serviceItems} today={todayStr} />
          ) : (
            <CrossBorderWorkbench deal={deal} tree={tree} today={todayStr} />
          )}
          {/* 手记（没有素材的往来）与事项流分开：事项流是磁盘目录的镜像，手记不对应目录 */}
          {!isSpecial && (
            <ServiceLogList
              logs={cl.logs}
              onEdit={(l) => {
                setEditingLog(l)
                setLogOpen(true)
              }}
              onRemove={(l) => void cl.remove(l.id)}
            />
          )}
        </div>

        {isSpecial ? (
          <PhaseListCard
            tree={tree}
            saving={special.saving}
            isLoading={special.isLoading}
            endpointNote={special.stagesError}
            fileCountOf={fileCountOf}
            onTreeChange={(next) => special.setTreeLocal(next)}
            onSave={(next) => void special.saveStages(next)}
            contractId={deal.id}
            dealTitle={deal.client}
            onOpenDeliverable={(deliverable) => {
              if (!deliverable.subpath) {
                toast.info('计划中的交付物还没有文件', { description: '先起草，或把文件放进该阶段目录' })
                return
              }
              openPreview({
                subpath: deliverable.subpath,
                name: deliverable.subpath.split('/').pop() ?? deliverable.name,
              })
            }}
            onDraftInto={draftIntoPhase}
            /* 阶段只认「办案」子树：自动识别不到时，卡头下拉让律师自己指定
               （传的都是 hook 的现值，页面不自己算目录） */
            dirErrors={special.dirErrors}
            stageRoot={special.stageRoot}
            stageRootCandidates={special.rootCandidates}
            onChangeStageRoot={special.setStageRoot}
            note={deal.from && deal.to ? `项目周期 ${deal.from} 至 ${deal.to} 内按阶段验收的交付物` : '按阶段验收的交付物'}
          />
        ) : (
          <ServiceItemStream
            items={serviceItems}
            sourceSubpath={svc.sourceSubpath}
            candidates={svc.candidates}
            onChangeSource={setManualSource}
            isLoading={svc.isLoading}
            error={svc.errorText}
            note={
              deal.from && deal.to
                ? `本服务期 ${deal.from} 至 ${deal.to} 内的服务事项与交付物`
                : '本服务期内的服务事项与交付物'
            }
            loadFiles={(subpath) => listFolderEntries('contract', deal.id, subpath).then((r) => r.files ?? [])}
            onOpenDeliverable={(f) => openPreview(f)}
            onAdd={() => setLogOpen(true)}
          />
        )}

        {/* 待确认推进建议：放在阶段 / 服务事项区下方，应用前人点确认才生效 */}
        <NonLitProposalSlot />

        {/* 记事项：一条日志 + 可选的往来素材（落进合同根的「邮件往来」，不建办案目录） */}
        <ServiceLogDialog
          open={logOpen}
          initial={editingLog}
          onOpenChange={(o) => {
            setLogOpen(o)
            if (!o) setEditingLog(null)
          }}
          saving={cl.saving}
          onSubmit={(input) => {
            setLogOpen(false)
            if (editingLog) {
              void cl.update(editingLog.id, input)
              setEditingLog(null)
            } else {
              void cl.add(input)
            }
          }}
        />

        {next && (
          <Card>
            <RailSection title="下一程序">
              <div className="text-small leading-[1.7] text-muted-foreground">
                合同已勾选的下一程序：<b className="font-[620] text-foreground">{next}</b>
                <button
                  type="button"
                  className="ml-3 cursor-pointer underline underline-offset-3 transition-colors hover:text-foreground"
                  onClick={() => setCaseOpen(true)}
                >
                  新建{next}
                </button>
              </div>
            </RailSection>
          </Card>
        )}
      </DealDocLayout>

      <ContractFileOverlays
        ownerId={deal.id}
        client={deal.parties?.client}
        reviewTarget={reviewTarget}
        onReviewClose={() => setReviewTarget(null)}
      />

      <CaseActionsSheet
        open={actionsOpen}
        onClose={() => setActionsOpen(false)}
        caseId={null}
        contractId={deal.id}
        contractName={deal.client}
        litigation={deal.lit}
        invoicedAmount={deal.totalInvoiced}
        oaCaseNumber={deal.no}
        oaUrl={deal.oaUrl}
        oaGuid={deal.oaGuid}
        archived={deal.status === 'archived'}
        onChanged={() => refetchContractAndCases(qc, deal.id)}
      />

      <NonLitDetailDialogs
        deal={deal}
        next={next}
        payOpen={payOpen}
        onPayClose={() => setPayOpen(false)}
        onPaymentSaved={() => refetchContractAndCases(qc, deal.id)}
        caseOpen={caseOpen}
        onCaseClose={() => setCaseOpen(false)}
        onCaseSaved={() => refetchContractAndCases(qc, deal.id)}
        deadlineOpen={deadlineOpen}
        onDeadlineClose={() => setDeadlineOpen(false)}
        onScheduleSaved={onScheduleChanged}
        doc={doc}
      />
    </main>
  )
}
