import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useQueries, useQuery } from '@tanstack/react-query'
import { FileUp, Link2, Loader2 } from 'lucide-react'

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

import { listCauseDictionary, searchClientSuggestions } from '../../api/project-name'
import { parseProjectName } from '../../project-name-parse'
import { ProjectNameInput } from '../ProjectNameInput'
import type { ConflictLookup, ConflictResultLike } from '../ConflictPanel'
import { FeeClauseField, type FeeClauseDraftInput, type FeeClauseResultLike, type FeeDraft } from './FeeClauseField'
import { StageChips } from './StageChips'
import { resolveStages } from './stage-selection'
import { usePrefillStaging } from './use-prefill-staging'
import {
  PartyChips,
  type CompanyHit,
  type CreateClientInput,
  type PartyRole,
  type ProjectPartyDraft,
} from './PartyChips'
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
 * ═══ 为什么副作用全部走 props ═══
 * 这个目录先于后端落地：利冲检索、收费条款 AI 起草、企业检索、客户建档、创建项目
 * 都还没有真实端点。伪造一个本地实现比没有更糟（律师会以为查过了）。所以这一版只定义
 * 契约、只渲染结果；谁接后端谁把 `onXxx` 传进来，没传就不显示对应能力。
 *
 * ═══ 三条不伪造的规则 ═══
 * 1. 没接 `onCheckConflicts` → 当事人 chip 不出现利冲徽标（不出「无冲突」这种没查过的断言）；
 * 2. 利冲没查成 → 徽标是灰的「没查成」，**绝不显示成绿色**；
 * 3. 没接 `onCreateClient` → 未建档当事人不出现 ＋（点了也建不出档案）。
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
  onCheckConflicts?: (names: string[], side: PartyRole) => Promise<ConflictResultLike>
  onDraftFeeClause?: (input: FeeClauseDraftInput) => Promise<FeeClauseResultLike>
  onSearchCompany?: (keyword: string) => Promise<CompanyHit[]>
  onCreateClient?: (input: CreateClientInput) => Promise<{ id: number; name: string }>
  onImportFromFile?: () => void
  onImportFromOa?: () => void
  /** 演示自动预填（仅在 URL 显式带 ?demoAction=new-project 时注入） */
  prefill?: NewProjectPrefill | null
  /**
   * 预填是否「一步到位」（单测用；默认 false = 逐字填，观众看得到填写过程）。
   * 走 `prefers-reduced-motion` 时也会自动一步到位，不必由调用方判断。
   */
  prefillInstant?: boolean
}

/** 名字还在变的时候不发利冲请求；600ms 没有新输入才真正查一次 */
const CONFLICT_DEBOUNCE_MS = 600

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
  onImportFromFile,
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

  // 每个当事人回查一次客户库：用来判「已建档 / 未建档」，也拿来填 payload 的 clientId
  const clientLookups = useQueries({
    queries: partySlots.map((slot) => ({
      queryKey: ['name-suggest', 'client', slot.name],
      queryFn: () => searchClientSuggestions(slot.name),
      staleTime: 60_000,
    })),
  })

  const [createdClientIds, setCreatedClientIds] = useState<Record<string, number>>({})

  const parties = useMemo<ProjectPartyDraft[]>(
    () =>
      partySlots.map((slot, i) => {
        const rows = clientLookups[i]?.data ?? []
        // 只认完全同名：模糊命中的候选不自动绑定（「张伟」≠「张伟建材」）
        const matched = rows.find((row) => row.label === slot.name)
        return { name: slot.name, role: slot.role, clientId: createdClientIds[slot.name] ?? matched?.id ?? null }
      }),
    [partySlots, clientLookups, createdClientIds],
  )

  /* ── 利冲预查：防抖 600ms，结果按名缓存，不重查 ── */
  const [conflicts, setConflicts] = useState<Record<string, ConflictLookup>>({})
  const checkedRef = useRef<Record<string, true>>({})

  // 依赖 partySlots（不是带 clientId 的 parties）：客户回查落地引起的重渲染不该重置防抖
  /**
   * 待查批次**按立场分组**：同一批只查一侧。
   *
   * 利冲结论是相对于「站哪一边」的——我方主体命中「本所代理过别人打他」才算冲突，
   * 对方主体命中「他是本所客户」才算冲突。把两侧混在一批里，后端只能给一个口径，
   * 结论必错一半。
   */
  const namesToCheck = useMemo(() => {
    const bySide = new Map<PartyRole, string[]>()
    for (const slot of partySlots) {
      const name = slot.name.trim()
      if (name.length < 2) continue
      const arr = bySide.get(slot.role) ?? []
      if (!arr.includes(name)) arr.push(name)
      bySide.set(slot.role, arr)
    }
    return Array.from(bySide, ([side, names]) => ({ side, names }))
  }, [partySlots])

  const setLookup = useCallback((names: string[], lookup: ConflictLookup) => {
    setConflicts((prev) => {
      const next = { ...prev }
      for (const n of names) next[n] = lookup
      return next
    })
  }, [])

  const runConflictCheck = useCallback(
    async (list: string[], side: PartyRole) => {
      if (!onCheckConflicts) return
      setLookup(list, { loading: true, result: null, error: null })
      try {
        // 一次查一批：后端按批给一个合并结论，所以同批（同一立场）的 chip 共享同一份结果
        const result = await onCheckConflicts(list, side)
        setLookup(list, { loading: false, result, error: null })
      } catch (e) {
        setLookup(list, { loading: false, result: null, error: errMessage(e, '利冲预查没查成') })
      }
    },
    [onCheckConflicts, setLookup],
  )

  useEffect(() => {
    if (!onCheckConflicts) return
    const groups = namesToCheck
      .map((g) => ({ side: g.side, pending: g.names.filter((n) => !checkedRef.current[n]) }))
      .filter((g) => g.pending.length > 0)
    if (groups.length === 0) return
    const timer = window.setTimeout(() => {
      // 先打标记再发请求：期间名字再变也不会对同一批重复发起
      for (const g of groups) {
        for (const n of g.pending) checkedRef.current[n] = true
        void runConflictCheck(g.pending, g.side)
      }
    }, CONFLICT_DEBOUNCE_MS)
    return () => window.clearTimeout(timer)
  }, [namesToCheck, onCheckConflicts, runConflictCheck])

  const retryConflict = useCallback(
    (partyName: string, side: PartyRole) => {
      checkedRef.current[partyName] = true
      void runConflictCheck([partyName], side)
    },
    [runConflictCheck],
  )

  /* ── 提交 ── */
  const canSubmit = name.trim().length > 0 && !busy && onSubmit != null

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

  const ourParty = parties.filter((p) => p.role === 'PRINCIPAL').map((p) => p.name).join('、')
  const otherParty = parties.filter((p) => p.role === 'OPPOSING').map((p) => p.name).join('、')

  // 项目名里已经有整句内容（演示预填，或上次打开留下的输入）时不抢焦点，理由见上方
  // focusDialogRatherThanName：空输入框照旧自动聚焦，打了字才开始查候选
  const nameHasText = prefill != null || name.trim().length > 0

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        className="sm:max-w-[620px]"
        onOpenAutoFocus={nameHasText ? focusDialogRatherThanName : undefined}
      >
        <DialogHeader>
          <DialogTitle>新建项目</DialogTitle>
          <DialogDescription>当事人和案由从这个句子里认出来，利冲当场给结论。</DialogDescription>
        </DialogHeader>

        <div className="flex flex-col gap-4 pt-1">
          {/* 项目名 + 两个导入入口（语义与旧版一致：合同文件 / OA 案号） */}
          <div className="flex flex-col gap-1.5">
            <label htmlFor="new-project-name" className="text-[12px] font-medium">
              项目名称
            </label>
            <div className="flex items-start gap-1.5">
              <div className="min-w-0 flex-1">
                <ProjectNameInput
                  id="new-project-name"
                  value={name}
                  onChange={setName}
                  placeholder="例：某市百货有限公司诉乙某买卖合同纠纷"
                />
              </div>
              <div className="flex flex-none gap-1">
                <Button
                  type="button"
                  variant="outline"
                  size="icon-sm"
                  aria-label="从合同文件识别"
                  title="从合同文件识别"
                  disabled={!onImportFromFile}
                  onClick={() => onImportFromFile?.()}
                >
                  <FileUp className="size-3.5" />
                </Button>
                <Button
                  type="button"
                  variant="outline"
                  size="icon-sm"
                  aria-label="从 OA 案号带出"
                  title="从 OA 案号带出"
                  disabled={!onImportFromOa}
                  onClick={() => onImportFromOa?.()}
                >
                  <Link2 className="size-3.5" />
                </Button>
              </div>
            </div>
          </div>

          <PartyChips
            parties={parties}
            cause={parsed.cause}
            conflicts={conflicts}
            onSearchCompany={onSearchCompany}
            onCreateClient={onCreateClient}
            onClientCreated={(created) =>
              setCreatedClientIds((prev) => ({ ...prev, [created.partyName]: created.id }))
            }
            onRetryConflict={retryConflict}
          />

          <div className="flex flex-col gap-1.5">
            <span className="text-[12px] font-[600] text-secondary-foreground">类型</span>
            <TypePicker
              value={activeCaseType}
              onChange={(next) => {
                setCaseType(next)
                setCaseTypePicked(true)
              }}
            />
            {!caseTypePicked && inferredCaseType != null && (
              <span className="text-[10.5px] text-muted-foreground">按项目名认出来的，点一下就是手选</span>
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

          {submitError && <p className="text-[11.5px] leading-[1.6] text-status-yellow">{submitError}</p>}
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
    </Dialog>
  )
}
