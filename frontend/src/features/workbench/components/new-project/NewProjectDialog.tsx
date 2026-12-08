import { useCallback, useMemo, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Loader2 } from 'lucide-react'

import { errMessage } from '@/lib/errors'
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
import type { IntakeAnalyzeResult } from '../../api/intake'
import type { PartyClientHit } from '../../api'
import { listCauseDictionary } from '../../api/project-name'
import { conflictSideOfRole } from '../../conflict-domain'
import { parseProjectName } from '../../project-name-parse'
import type { ConflictResultLike } from '../ConflictPanel'
import { OaLoginDialog } from '../OaLoginDialog'
import { PartyPicker } from '../party-picker/PartyPicker'
import { ProjectNameRow } from './ProjectNameRow'
import { useContractIntake, type ContractIntakeApply } from './use-contract-intake'
import { FeeClauseField, type FeeClauseDraftInput, type FeeClauseResultLike, type FeeDraft } from './FeeClauseField'
import { StageChips } from './StageChips'
import { resolveStages } from './stage-selection'
import { usePrefillStaging } from './use-prefill-staging'
import { PartyChips, type CompanyHit, type CreateClientInput, type PartyRole } from './PartyChips'
import { useNewProjectParties } from './use-new-project-parties'
import { TypePicker, type CaseType } from './TypePicker'

/**
 * 新建项目对话框（新版）：**一句话录完一个项目**，其余当场给结论。
 *
 * ═══ 与旧版的差别 ═══
 * 旧版把 AI 合同解析、OA 案号预览做成了两个大区块，律师得先决定「从哪开始」。新版只留
 * 一个项目名输入框——律师本来就习惯写「甲诉乙买卖合同纠纷」——当事人和案由从这句话里
 * 认出来，利冲**边打边查**，类型/收费各一排 chip，最后只有一个出口：创建项目。
 * 两个导入入口收成输入框右侧的两个图标按钮（语义不变：文件 / OA 案号）。
 *
 * ═══ 当事人不只能「从句子里认」 ═══
 * 项目名里根本没写「甲诉乙」的时候（常法、专项、只记得公司名），旧版一个当事人都没有，
 * 利冲也就无从查起。现在当事人区可以直接**手动添加**（搜客户库 / 查企业 / 新增档案），
 * 并且和认出来的当事人**同住一张名册**：能改身份、能摘掉，每一个都走同一套利冲预查
 * （立场规则见 `conflict-domain.conflictSideOfRole`，分批缓存见 `use-party-conflicts`）。
 *
 * ═══ 为什么副作用全部走 props ═══
 * 这个目录先于后端落地：利冲检索、收费条款 AI 起草、企业检索、客户建档、创建项目
 * 都还没有真实端点。伪造一个本地实现比没有更糟（律师会以为查过了）。所以这一版只定义
 * 契约、只渲染结果；谁接后端谁把 `onXxx` 传进来，没传就不显示对应能力。
 *
 * ═══ 三条不伪造的规则 ═══
 * 1. 没接 `onCheckConflicts` → 当事人 chip 不出现利冲徽标（不出「无冲突」这种没查过的断言）；
 * 2. 利冲没查成 → 徽标是灰的「没查成」，**绝不显示成绿色**；
 * 3. 没接 `onCreateClient` → 未建档当事人不出现 ＋（点了也建不出档案）；
 * 4. 没同时接 `onSearchPartyClients` 与 `onCreateClient` → 「添加当事人」整块不出现。
 */

export interface NewProjectParty {
  name: string
  clientId: number | null
  role: PartyRole
}

/** 创建项目的入参；落库由注入的 `onSubmit` 负责（本组件不发请求） */
export interface NewProjectPayload {
  name: string
  caseType: string
  /** 从项目名里认出的案由（认不出就是空串）；落到案件的 `cause_of_action` 上 */
  causeOfAction: string
  feeMode: 'FIXED' | 'SEMI_RISK' | 'FULL_RISK' | 'CUSTOM'
  fixedAmount: number | null
  riskRate: number | null
  customTerms: string
  /**
   * 代理阶段（代码值）。没给 = 落该案型的默认集（容器里 `?? DEFAULT_STAGES_BY_CASE_TYPE`）。
   * 空数组是「明确一个阶段都不要」，与「没选」不是一个意思，所以不用空数组表达后者。
   */
  representationStages?: string[]
  parties: NewProjectParty[]
}

export interface NewProjectPrefill {
  name: string
  feeMode: 'FIXED' | 'SEMI_RISK' | 'FULL_RISK' | 'CUSTOM'
  fixedAmount?: string
  riskRate?: string
}

export interface NewProjectDialogProps {
  open: boolean
  onOpenChange: (v: boolean) => void
  onSubmit?: (p: NewProjectPayload) => Promise<void>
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
  onImportFromOa?: () => void
  /** 演示自动预填（仅在 URL 显式带 ?demoAction=new-project 时注入） */
  prefill?: NewProjectPrefill | null
  /**
   * 预填是否「一步到位」（单测用；默认 false = 逐字填，观众看得到填写过程）。
   * 走 `prefers-reduced-motion` 时也会自动一步到位，不必由调用方判断。
   */
  prefillInstant?: boolean
}

/**
 * 从项目名里认**明确的**案型线索——认不出就返回 null，不猜。
 *
 * 只在律师没自己点过类型 chip 时生效：点过之后 `caseTypePicked` 为真，再改项目名也不会
 * 把手选的类型冲掉（改一个字就换掉人选的类型，比不推断更烦）。
 *
 * 顺序有意义：「劳动」必须排在「商事仲裁」之前，否则「劳动仲裁」会被 仲裁 抢走；
 * 这里刻意不认光秃秃的「仲裁」二字（劳动仲裁 ≠ 商事仲裁）。
 */
const CASE_TYPE_HINTS: ReadonlyArray<{ type: CaseType; words: readonly string[] }> = [
  { type: 'criminal', words: ['刑事'] },
  { type: 'labor', words: ['劳动', '工伤'] },
  { type: 'administrative', words: ['行政'] },
  { type: 'intl', words: ['商事仲裁', '涉外', '国际贸易'] },
  { type: 'advisor', words: ['常法', '顾问'] },
  { type: 'special', words: ['专项'] },
]

function inferCaseType(text: string): CaseType | null {
  for (const rule of CASE_TYPE_HINTS) {
    if (rule.words.some((word) => text.includes(word))) return rule.type
  }
  return null
}

/**
 * 项目名已经是一整句时的开场焦点：**不交给项目名输入框**。
 *
 * 建议下拉的渲染条件是「聚焦过 + 光标前有查询词」（`ProjectNameInput` 的 `open && keyword`）。
 * 输入框里已经是一整句「甲诉乙买卖合同纠纷」时，光标落在句尾 → 所谓「查询词」就是整句 →
 * 当事人库与案由词库都命中不了 → 下拉里只剩一行「没有匹配的当事人或案由」，正好压住下面
 * 的「当事人」标题。演示预填（`/?demoAction=new-project`）走的就是这条路径，而且 React
 * StrictMode 下挂载副作用会重跑一次、第二次才夺到焦点，此时值已经填好，必然弹出来。
 *
 * 所以修的是「开场谁拿焦点」，不是事后 blur：焦点落到 DialogContent 自己身上（Radix
 * FocusScope 的容器，tabIndex=-1），焦点陷阱、Esc 关闭、Tab 进第一个输入框全部照旧。
 */
function focusDialogRatherThanName(event: Event) {
  event.preventDefault()
  const container = event.currentTarget
  if (container instanceof HTMLElement) container.focus()
}

/** 空串 / 非数字 → null（金额允许空，但不把 NaN 写进库） */
function toAmount(text: string): number | null {
  const trimmed = text.trim()
  if (!trimmed) return null
  const n = Number(trimmed)
  return Number.isFinite(n) ? n : null
}

export function NewProjectDialog({
  open,
  onOpenChange,
  onSubmit,
  onCheckConflicts,
  onDraftFeeClause,
  onSearchCompany,
  onCreateClient,
  onSearchPartyClients,
  onAnalyzeContract,
  onImportFromOa,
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

  /* ── 收费 ── */
  const [fee, setFee] = useState<FeeDraft>({ mode: 'FIXED', fixedAmount: '', riskRate: '', customTerms: '' })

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

  const partySlots = useMemo(() => {
    const slots: Array<{ name: string; role: PartyRole }> = []
    // 「诉」左边是起诉方（绝大多数情况就是委托人），右边去掉案由是他方
    for (const n of parsed.claimants) slots.push({ name: n, role: 'PRINCIPAL' })
    for (const n of parsed.defendants) slots.push({ name: n, role: 'OPPOSING' })
    return slots
  }, [parsed])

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
  // 取出引用：`partyApi` 每轮都是新对象，把它整个放进依赖会让 `applyIntake` 每轮重建
  const { applyParsed: applyParsedParties } = partyApi

  /* ── 合同文件识别：只往**同一份表单**里填，识别错了最坏是几个字段要改 ── */
  // 三条备注：① 名称照填（上传合同是明确动作，律师就是想让文件决定这一句）；
  // ② 类型算**手选**（`caseTypePicked`），否则刚填进来的名字会把它重新推断一遍；
  // ③ 认出几个字段就只覆盖几格，认不出的保留律师已填的内容（见 `mapIntakeDraft`）。
  const applyIntake = useCallback(
    (apply: ContractIntakeApply) => {
      if (apply.name) setName(apply.name)
      if (apply.caseType) {
        setCaseType(apply.caseType)
        setCaseTypePicked(true)
      }
      setFee((prev) => ({
        mode: apply.feeMode ?? prev.mode,
        fixedAmount: apply.fixedAmount || prev.fixedAmount,
        riskRate: prev.riskRate,
        customTerms: apply.customTerms || prev.customTerms,
      }))
      if (apply.parties.length > 0) applyParsedParties(apply.parties)
    },
    [applyParsedParties],
  )
  // 隐藏文件框的 ref 由这里持有：hook 只负责点它，返回值里不放 ref（避免渲染期读 ref）
  const contractFileRef = useRef<HTMLInputElement>(null)
  const intake = useContractIntake({ inputRef: contractFileRef, analyze: onAnalyzeContract, onApply: applyIntake })

  /* ── 提交 ── */
  // 解析中不许提交：名字可能马上就变，建出来的是半截项目名
  const canSubmit = name.trim().length > 0 && !busy && !intake.busy && onSubmit != null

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

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      {/* 当事人能加多行，这块表单只增不减：矮屏（笔记本 800px）下必须能滚，
          否则「创建项目」被顶到视口外——那是唯一出口，不能被撑没 */}
      <DialogContent
        className="max-h-[calc(100dvh-2rem)] overflow-y-auto sm:max-w-[620px]"
        onOpenAutoFocus={nameHasText ? focusDialogRatherThanName : undefined}
      >
        <DialogHeader>
          <DialogTitle>新建项目</DialogTitle>
          <DialogDescription>当事人和案由从这个句子里认出来（也可以直接添加），利冲当场给结论。</DialogDescription>
        </DialogHeader>

        <div className="flex flex-col gap-4 pt-1">
          {/* 项目名 + 两个导入入口（语义与旧版一致：合同文件 / OA 案号） */}
          <ProjectNameRow
            name={name}
            onNameChange={setName}
            intake={intake}
            fileInputRef={contractFileRef}
            onImportFromOa={onImportFromOa}
          />

          <PartyChips
            parties={parties}
            cause={parsed.cause}
            conflicts={partyApi.conflicts}
            onSearchCompany={onSearchCompany}
            onCreateClient={onCreateClient}
            onClientCreated={partyApi.markClientCreated}
            onRetryConflict={partyApi.retryConflict}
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
            {!caseTypePicked && inferredCaseType != null && (
              <span className="text-micro text-muted-foreground">按项目名认出来的，点一下就是手选</span>
            )}
          </div>

          {/* 代理阶段：决定项目页「下一步」推哪些程序案件，默认已按案型选好 */}
          <StageChips caseType={activeCaseType} value={pickedStages} onChange={setPickedStages} />

          <FeeClauseField
            value={fee}
            onChange={setFee}
            onDraft={onDraftFeeClause}
            context={{ caseType: activeCaseType, ourParty, otherParty, cause: parsed.cause }}
          />

          {/* 建档失败（法人缺法代、信用代码撞号…）：就地说明，不把已经填好的表单关掉 */}
          {partyApi.error && <p className="text-meta leading-[1.6] text-status-yellow-fg">{partyApi.error}</p>}
          {submitError && <p className="text-meta leading-[1.6] text-status-yellow-fg">{submitError}</p>}
        </div>

        <DialogFooter>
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

      {/*
        利冲没查成且原因是 OA 登录态失效时自己弹出来（见 `use-party-conflicts`）。
        「没查成」若没有下一步，律师只能跳过利冲去立项——那正好是这套预查要防的事。
      */}
      <OaLoginDialog
        open={partyApi.oaLogin != null}
        onClose={partyApi.dismissOaLogin}
        onSuccess={partyApi.retryAfterOaLogin}
      />
    </Dialog>
  )
}
