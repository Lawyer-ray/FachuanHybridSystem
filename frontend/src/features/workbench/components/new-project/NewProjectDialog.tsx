import { useMemo, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Loader2 } from 'lucide-react'

import { errMessage } from '@/lib/errors'
import { cn } from '@/lib/utils'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'

import type { ConflictSide } from '../../api/conflict'
import type { IntakeAnalyzeResult, IntakePartyAnalyzeResult } from '../../api/intake'
import type { OaPreviewPayload } from '../../api/oa-link'
import type { PartyClientHit } from '../../api'
import type { EnrichPartiesResult, EnrichPartyInput } from '@/lib/enterprise-lookup'
import type { LawyerSource } from './use-lawyer-choices'
import { listCauseDictionary } from '../../api/project-name'
import { conflictSideOfRole } from '../../conflict-domain'
import { parseProjectName } from '../../project-name-parse'
import type { ConflictLookup, ConflictResultLike } from '../ConflictPanel'
import { PartyPicker } from '../party-picker/PartyPicker'
import { ContractDropOverlay } from './ContractDropOverlay'
import { focusDialogRatherThanName, toAmount } from './dialog-helpers'
import { ProjectDatesRow } from './ProjectDatesRow'
import { ProjectNameRow } from './ProjectNameRow'
import { inferCaseType } from './case-type-infer'
import { useContractIntake } from './use-contract-intake'
import { EMPTY_DATES, useFormFills, type NewProjectDates } from './use-form-fills'
import { useOaIntake } from './use-oa-intake'
import { FeeClauseField, type FeeClauseDraftInput, type FeeClauseResultLike, type FeeDraft } from './FeeClauseField'
import { LeadLawyerPicker } from './LeadLawyerPicker'
import { StageChips } from './StageChips'
import { PartyIntakePanel } from './PartyIntakePanel'
import type { NewProjectPayload, NewProjectPrefill } from './new-project-types'
import { SubProjectList, type SubProjectPayload } from './SubProjectList'
import { resolveStages } from './stage-selection'
import { usePrefillStaging } from './use-prefill-staging'
import { PartyChips, type CompanyHit, type CreateClientInput, type PartyRole } from './PartyChips'
import { NewProjectSidebar } from './NewProjectSidebar'
import { useNewProjectParties } from './use-new-project-parties'
import { TypePicker, type CaseType } from './TypePicker'

/**
 * 新建项目对话框（新版）：**一句话录完一个项目**。当事人与案由从项目名里认出来，利冲边打边查，
 * 类型/阶段/收费各一排 chip，最底下是可选的子项目（= 后端案件）；副作用全部走 props
 * （没传 `onXxx` 就不显示对应能力，绝不伪造一个本地实现——律师会以为查过了）。
 *
 * 三条不伪造的规则：没接 `onCheckConflicts` 就不出利冲徽标；利冲没查成就是灰的「没查成」，
 * 绝不显示成绿色；没接 `onCreateClient` 就未建档当事人不出现 ＋。
 */

export type { NewProjectParty, NewProjectPayload, NewProjectPrefill } from './new-project-types'

export interface NewProjectDialogProps {
  open: boolean
  onOpenChange: (v: boolean) => void
  onSubmit?: (p: NewProjectPayload) => Promise<void>
  /** 生产传分页查询，离线演示可传固定候选；默认主办取当前登录人。 */
  lawyers?: LawyerSource
  defaultLawyerId?: number | null
  /** `side` 是**利冲立场**（不是法律地位）：只有对方当事人单侧，其余算我方（见 `conflictSideOfRole`） */
  onCheckConflicts?: (names: string[], side: ConflictSide) => Promise<ConflictResultLike>
  onDraftFeeClause?: (input: FeeClauseDraftInput) => Promise<FeeClauseResultLike>
  onSearchCompany?: (keyword: string) => Promise<CompanyHit[]>
  onCreateClient?: (input: CreateClientInput) => Promise<{ id: number; name: string }>
  /**
   * 客户库检索（「添加当事人」用）。与 `onCreateClient` 两者都接上才出现添加入口：
   * 只能搜不能建档、或只能建档不能搜，都会让律师点了以后无路可走。
   */
  onSearchPartyClients?: (keyword: string) => Promise<PartyClientHit[]>
  /**
   * 上传一份合同，回解析出的草稿（`POST /contracts/intake/analyze`）。
   * 不传 = 识别入口不可用（按钮保持禁用）；回填由弹窗自己做——草稿只填表，不建项目。
   */
  onAnalyzeContract?: (file: File) => Promise<IntakeAnalyzeResult>
  /** 多当事人文书（判决书图片 / 扫描 PDF）解析：结果进可编辑多方预览 */
  onAnalyzeParties?: (file: File) => Promise<IntakePartyAnalyzeResult>
  /** 预览阶段批量查企业信息（只读）；不传则只展示识别结果 */
  onEnrichParties?: (parties: EnrichPartyInput[]) => Promise<EnrichPartiesResult>
  /**
   * 「从 OA 案号带出」的两个端点：按案号查律所ID → 按律所ID 拉回填数据（都不写库）。
   * 两个都接上才出现入口（只接一个等于随时卡在半路），回填由弹窗自己做，见 `useOaIntake`。
   */
  onLookupOa?: (caseNo: string) => Promise<string[]>
  onPreviewOa?: (guid: string) => Promise<OaPreviewPayload>
  /** 演示自动预填（仅在 URL 显式带 ?demoAction=new-project 时注入） */
  prefill?: NewProjectPrefill | null
  /**
   * 预填是否「一步到位」（单测用；默认 false = 逐字填，观众看得到填写过程）。
   * 走 `prefers-reduced-motion` 时也会自动一步到位，不必由调用方判断。
   */
  prefillInstant?: boolean
}

export function NewProjectDialog(props: NewProjectDialogProps) {
  // 对话框在 AppNavbar 常驻挂载：关掉就卸载表单，重开是一张空表——否则上一项目的 name /
  // 名册 / 收费 / 阶段 / oa.link（含旧 guid 与 startDate）会跟着留到下一个项目上
  return props.open ? <NewProjectDialogForm {...props} /> : null
}

function NewProjectDialogForm({
  open,
  onOpenChange,
  onSubmit,
  lawyers = [],
  defaultLawyerId = null,
  onCheckConflicts,
  onDraftFeeClause,
  onSearchCompany,
  onCreateClient,
  onSearchPartyClients,
  onAnalyzeContract,
  onAnalyzeParties,
  onEnrichParties,
  onLookupOa,
  onPreviewOa,
  prefill,
  prefillInstant = false,
}: NewProjectDialogProps) {
  const [name, setName] = useState('')
  const [busy, setBusy] = useState(false)
  const [submitError, setSubmitError] = useState<string | null>(null)

  /* ── 类型：默认 civil；手选过之后不再被名称推断覆盖 ── */
  const [caseType, setCaseType] = useState<CaseType>('civil')
  const [caseTypePicked, setCaseTypePicked] = useState(false)
  const inferredCaseType = useMemo(() => inferCaseType(name), [name])
  const activeCaseType: CaseType = caseTypePicked ? caseType : (inferredCaseType ?? 'civil')

  /* ── 代理阶段：默认给该案型的默认集，律师可增减（选项与默认值见 `StageChips`） ── */
  /** null = 没动过 chip → 跟默认集；动过之后以手选的为准 */
  const [pickedStages, setPickedStages] = useState<string[] | null>(null)
  const activeStages = useMemo(() => resolveStages(activeCaseType, pickedStages), [activeCaseType, pickedStages])

  /* ── 主办律师 / 子项目：子项目组件自己管表单，这里只收「提交时要带什么」 ── */
  const [chosenLawyer, setLeadLawyer] = useState<number | null>(null)
  const leadLawyer = chosenLawyer ?? defaultLawyerId
  const [subProjectPayload, setSubProjectPayload] = useState<SubProjectPayload>({})

  const [fee, setFee] = useState<FeeDraft>({ mode: 'FIXED', fixedAmount: '', riskRate: '', customTerms: '' })
  const [dates, setDates] = useState<NewProjectDates>(EMPTY_DATES)

  // 演示预填：分步填进去（项目名逐字 → 半风险 → 金额按位长），具体时序见该 hook 头注释。
  // 非演示路径传 prefill=null，hook 只负责把表单复位成空表。
  const { typing: prefillTyping } = usePrefillStaging({
    prefill,
    open,
    instant: prefillInstant,
    onName: setName,
    onFee: setFee,
  })

  /* ── 项目名 → 当事人 / 案由 ── */
  // 与 ProjectNameInput 共用同一个 queryKey（['cause-dict']），不会多打一次接口
  const dictQ = useQuery({ queryKey: ['cause-dict'], queryFn: listCauseDictionary, staleTime: 30 * 60_000 })
  const parsed = useMemo(() => parseProjectName(name, dictQ.data ?? []), [name, dictQ.data])

  /**
   * OA 已经给了当事人清单时，**不再从案名里猜一遍**。
   *
   * OA 案名带当地写法（如「张某诉某公司劳动仲裁」），而本地词库只认案由不认案型：
   * 分句之后多出来一个「乙实业劳动仲裁」这种碎片当事人，利冲还得为一个不存在的主体跑一次。
   * OA 的「客户信息」与利冲表本就是权威名单，从它走。
   */
  const [oaOwnsParties, setOaOwnsParties] = useState(false)

  const partySlots = useMemo(() => {
    if (oaOwnsParties) return []
    const slots: Array<{ name: string; role: PartyRole }> = []
    // 「诉」左边是起诉方（绝大多数情况就是委托人），右边去掉案由是他方
    for (const n of parsed.claimants) slots.push({ name: n, role: 'PRINCIPAL' })
    for (const n of parsed.defendants) slots.push({ name: n, role: 'OPPOSING' })
    return slots
  }, [parsed, oaOwnsParties])

  /* ── 当事人：名册（解析出的 + 手动加的）/ 客户库回查 / 利冲预查 / 三种添加方式 ── */
  // 这一块是对话框里唯一连着四个副作用的地方（见 `use-new-project-parties` 头注释）：
  // 名册、已建档回查、利冲分批、添加入口都收在那个 hook 里，对话框只负责编排面板。
  const partyApi = useNewProjectParties({
    parsedSlots: partySlots,
    onCheckConflicts,
    onSearchPartyClients,
    onCreateClient,
  })
  const parties = partyApi.parties
  /**
   * 右栏正在看谁的利冲详情（null = 收起）。
   *
   * 选中态放在对话框这一层而不是 chip 里：详情是**右栏的一列**，谁开它得由对话框决定
   * （要连带把窗口拉宽），chip 只负责说「点的是谁」。
   * 名册里已经没有这个名字（换身份 / 摘掉）时派生结果自然变 null，不需要再用 effect 兜。
   */
  const [conflictTarget, setConflictTarget] = useState<string | null>(null)
  const conflictLookup: ConflictLookup | undefined =
    conflictTarget != null ? partyApi.conflicts[conflictTarget] : undefined
  // 取出引用：`partyApi` 每轮都是新对象，把它整个放进依赖会让 `applyIntake` 每轮重建
  const { applyParsed: applyParsedParties } = partyApi

  /* ── 两个外部来源（合同文件 / OA 案号）：都只往**同一份表单**里填，没有旁路出口 ── */
  // 回填规则的唯一实现是 `useFormFills`：两份来源共用「名称照填、类型算手选、只覆盖来源给了的格子」。
  const { applyIntake, applyOa } = useFormFills({
    activeCaseType,
    applyParsedParties,
    setOaOwnsParties,
    setName,
    setCaseType,
    setCaseTypePicked,
    setPickedStages,
    setFee, setDates,
  })
  // 隐藏文件框的 ref 由这里持有：hook 只负责点它，返回值里不放 ref（避免渲染期读 ref）
  const contractFileRef = useRef<HTMLInputElement>(null)
  const intake = useContractIntake({
    inputRef: contractFileRef,
    open,
    analyze: onAnalyzeContract,
    analyzeParties: onAnalyzeParties,
    enrichParties: onEnrichParties,
    onApply: applyIntake,
    onApplyParties: applyParsedParties,
  })
  const partyPreview = intake.partyIntake
  const oa = useOaIntake({ value: name, lookupOa: onLookupOa, previewOa: onPreviewOa, onApply: applyOa })

  /* ── 提交 ── */
  // 解析 / OA 查询中不许提交：名字和收费可能马上就变，建出来的是半截项目
  const canSubmit = name.trim().length > 0 && !busy && !intake.busy && !oa.busy && onSubmit != null

  async function submit() {
    if (!onSubmit || !canSubmit) return
    setBusy(true)
    setSubmitError(null)
    try {
      await onSubmit({
        name: name.trim(),
        caseType: activeCaseType,
        causeOfAction: parsed.cause,
        feeMode: fee.mode,
        fixedAmount: toAmount(fee.fixedAmount),
        riskRate: toAmount(fee.riskRate),
        customTerms: fee.customTerms.trim(),
        representationStages: activeStages,
        parties,
        startDate: dates.startDate || null,
        endDate: dates.endDate || null,
        specifiedDate: dates.specifiedDate || null,
        oa: oa.link,
        lawyerId: leadLawyer,
        // 只把真的填了名字的行交下去：空行是律师点了「添加」又没填，不该交出一个无名案件
        ...subProjectPayload,
      })
      onOpenChange(false)
    } catch (e) {
      setSubmitError(errMessage(e, '建项目失败'))
    } finally {
      setBusy(false)
    }
  }

  // 收费条款里的「我方 / 对方」用**利冲同一套立场**（委托人 + 受益人都是我方），
  // 否则同一份名册在当事人区算我方、在条款里算对方
  const ourParty = parties
    .filter((p) => conflictSideOfRole(p.role) === 'PRINCIPAL')
    .map((p) => p.name)
    .join('、')
  const otherParty = parties
    .filter((p) => conflictSideOfRole(p.role) === 'OPPOSING')
    .map((p) => p.name)
    .join('、')

  // 项目名里已经有整句内容（演示预填，或上次打开留下的输入）时不抢焦点，理由见上方
  // focusDialogRatherThanName：空输入框照旧自动聚焦，打了字才开始查候选
  const nameHasText = prefill != null || name.trim().length > 0

  // 利冲预查与 OA 案号带出用的是**同一个** OA 登录态：任一边失效就拉起扫码。
  // 扫完该重查哪个就重查哪个（可能两个都要），关掉也不打断正在扫的那次会话。
  const loginOpen = partyApi.oaLogin != null || oa.oaLogin
  // 任一右栏内容（扫码 / 利冲详情）在，就开两列：它们是同一套「右侧就地展开」的版式
  const sideOpen = loginOpen || conflictLookup != null

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      {/* 当事人能加多行，这块表单只增不减：矮屏（笔记本 800px）下必须能滚，
          否则「创建项目」被顶到视口外——那是唯一出口，不能被撑没。
          拖放由 `useContractIntake.useWindowFileDrop` 接管**整个窗口**：文件在面板外一点点
          松手时浏览器会直接打开它（SPA 被替换、表单全丢），这是必须拦掉的默认行为。
          ⚠️ 这里**不能**加 `relative` / `absolute`：DialogContent 自己是 `fixed` 定位的
          （`components/ui/dialog.tsx:64`），tailwind-merge 会让后写的定位类赢——
          面板会掉进文档流（页面滚到哪里它就落在哪里），弹窗直接看不见。
          拖放提示层用的是 `fixed`，不需要定位祖先，见 `ContractDropOverlay`。 */}
      <DialogContent
        className={cn(
          // 桌面端（sm+）整张弹窗不滚动：header / 两栏主体 / footer 用 flex 纵向排，
          // 左列表单在主体内滚、右侧利冲卡片列表自己滚 → 不出现「整窗 + 列表」双滚动条。
          // 窄屏（<sm）退回整窗滚动（只有一列，右栏也在表单下方）。
          'max-h-[calc(var(--app-vh)*100-2rem)] overflow-y-auto sm:flex sm:flex-col sm:overflow-hidden',
          // 登录态失效时右栏多一列扫码：窄窗塞两列会把项目名压成一条缝，所以整窗拉宽，
          // 表单那列宽度不变（`sm:max-w-[620px]` 减去内边距 ≈ 左列宽）。
          // `min(…, calc(100% - 2rem))` 是为了 640–960px 的窄屏也留出边距，
          // 否则 `sm:max-w-*` 会把基类里的 `max-w-[calc(100%-2rem)]` 覆盖掉、弹窗贴满两边。
          sideOpen ? 'sm:max-w-[min(1000px,calc(100%-2rem))]' : 'sm:max-w-[620px]',
        )}
        onOpenAutoFocus={nameHasText ? focusDialogRatherThanName : undefined}
      >
        {intake.dragging && <ContractDropOverlay />}
        <DialogHeader className="flex-none">
          <DialogTitle>新建项目</DialogTitle>
          {/* Radix 缺 Description 会在控制台告警，且读屏少一段上下文：留着但不上屏 */}
          <DialogDescription className="sr-only">新建项目表单</DialogDescription>
        </DialogHeader>

        {/* 单列 = 只有表单；登录态失效时右栏就地铺二维码，**不再叠第二个弹窗** */}
        <div
          className={cn(
            'grid grid-cols-1 gap-4 pt-1',
            'sm:min-h-0 sm:flex-1',
            sideOpen && 'sm:grid-cols-[minmax(0,1fr)_20rem] sm:items-stretch sm:gap-5',
          )}
        >
          <div className="flex min-w-0 flex-col gap-4 sm:min-h-0 sm:overflow-y-auto">
            {/* 项目名这一格兼作 OA 案号入口；右侧图标是「从合同文件识别」 */}
            <ProjectNameRow name={name} onNameChange={setName} intake={intake} fileInputRef={contractFileRef} oa={oa} />
            {partyPreview.rows && (
              <PartyIntakePanel
                rows={partyPreview.rows}
                meta={partyPreview.meta}
                enriching={partyPreview.enriching}
                selectedCount={partyPreview.selectedCount}
                onToggle={partyPreview.toggle}
                onSide={partyPreview.setSide}
                onChange={partyPreview.change}
                onConfirm={partyPreview.confirm}
                onCancel={partyPreview.cancel}
              />
            )}
            <ProjectDatesRow dates={dates} onChange={setDates} />

            <PartyChips
              parties={parties}
              cause={parsed.cause}
              conflicts={partyApi.conflicts}
              onSearchCompany={onSearchCompany}
              onCreateClient={onCreateClient}
              onClientCreated={partyApi.markClientCreated}
              selectedConflict={conflictTarget}
              onSelectConflict={setConflictTarget}
              onRoleChange={partyApi.changeRole}
              onRemove={partyApi.removeParty}
              addSlot={
                partyApi.canAdd ? (
                  <PartyPicker
                    excludeIds={
                      new Set(
                        parties
                          .map((p) => p.clientId)
                          .filter((id): id is number => id != null),
                      )
                    }
                    placeholder="添加当事人：搜客户库，或建新档案…"
                    searchClients={partyApi.searchPartyClients}
                    onPick={partyApi.addExisting}
                    onAddFromCompany={(input) => {
                      void partyApi.addFromCompany(input)
                    }}
                    onCreateManual={(input) => {
                      void partyApi.addManual(input)
                    }}
                  />
                ) : null
              }
            />

            <div className="flex flex-col gap-1.5">
              <span className="text-small font-[600] text-secondary-foreground">类型</span>
              <TypePicker
                value={activeCaseType}
                onChange={(next) => {
                  setCaseType(next)
                  setCaseTypePicked(true)
                }}
              />
            </div>

            {/* 代理阶段：决定项目页「下一步」推哪些程序案件，默认已按案型选好 */}
            <StageChips caseType={activeCaseType} value={pickedStages} onChange={setPickedStages} />

            <LeadLawyerPicker lawyers={lawyers} value={leadLawyer} onChange={setLeadLawyer} />

            <FeeClauseField
              value={fee}
              onChange={setFee}
              onDraft={onDraftFeeClause}
              context={{ caseType: activeCaseType, ourParty, otherParty, cause: parsed.cause }}
            />

            {/* 子项目 = 案件：放在最底下、自带分隔线——它是另一个层级的东西，不与项目字段混排 */}
            <SubProjectList caseType={activeCaseType} lawyers={lawyers} onChange={setSubProjectPayload} />

            {/* 建档失败（法人缺法代、信用代码撞号…）：就地说明，不把已经填好的表单关掉 */}
            {partyApi.error && <p className="text-meta leading-[1.6] text-status-yellow-fg">{partyApi.error}</p>}
            {submitError && <p className="text-meta leading-[1.6] text-status-yellow-fg">{submitError}</p>}
          </div>

          {sideOpen && (
            <NewProjectSidebar
              conflictName={conflictTarget}
              conflictLookup={conflictLookup}
              parties={parties}
              onCloseConflict={() => setConflictTarget(null)}
              onRetryConflict={partyApi.retryConflict}
              loginOpen={loginOpen}
              onLoginSuccess={() => {
                // 两条链路的登录态是同一个：谁在等，扫完就重查谁
                if (partyApi.oaLogin != null) partyApi.retryAfterOaLogin()
                if (oa.oaLogin) oa.retryAfterOaLogin()
              }}
            />
          )}
        </div>

        <DialogFooter className="flex-none">
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            取消
          </Button>
          {/* 演示逐字填的过程中禁用创建：名字只敲到一半就点，建出来的是半截项目名 */}
          <Button disabled={!canSubmit || prefillTyping} onClick={() => void submit()}>
            {busy || prefillTyping ? <Loader2 className="size-3.5 animate-spin" /> : null}
            创建项目
          </Button>
        </DialogFooter>
      </DialogContent>

    </Dialog>
  )
}
