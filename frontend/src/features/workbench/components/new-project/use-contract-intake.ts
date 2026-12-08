import { useCallback, useState, type ChangeEvent, type RefObject } from 'react'

import { errMessage } from '@/lib/errors'

import type { IntakeAnalyzeResult } from '../../api/intake'
import type { FeeMode } from './FeeClauseField'
import type { PartyRole } from './PartyChips'
import type { CaseType } from './TypePicker'

/**
 * 「从合同文件识别」这一整块：点图标 → 选文件 → 上传解析（`POST /contracts/intake/analyze`）
 * → 把草稿回填进表单。
 *
 * ═══ 为什么是「回填表单」而不是「按草稿直接建项目」═══
 * 旧版（`components/NewProjectDialog.tsx`）解析完把草稿存成独立状态，提交时走另一条出口
 * （`createProjectFromDraft`）——于是律师在表单里改的当事人 / 收费**根本没有被提交**，
 * 屏幕上看到的是 A、落库的是 B。新版只有一条出口（容器的 `createProject`），草稿被拆成
 * 名称 / 类型 / 收费 / 当事人写进同一份表单状态，改完再提交，看到什么就落什么。
 *
 * ═══ 失败只是「这次没帮上忙」═══
 * 解析失败、LLM 没配好、超时，都只在本行下面给一句可读原因：已经填好的内容一个都不动，
 * 手填照旧能提交。绝不因为识别失败就锁住「创建项目」。
 */

/** 后端草稿 → 表单要填的东西（认不出的字段一律 null / 空串 = 保留表单原值，不猜） */
export interface ContractIntakeApply {
  name: string
  caseType: CaseType | null
  feeMode: FeeMode | null
  /** 原样进输入框的字符串（金额允许空） */
  fixedAmount: string
  customTerms: string
  parties: { name: string; role: PartyRole; clientId: number | null }[]
}

/** 解析成功后的摘要行（文件名 / 字数 / 模型 / 待复核 / 警示） */
export interface ContractIntakeNote {
  filename: string
  charCount: number
  model: string
  needsReview: string[]
  warnings: string[]
}

/** 后端 `SUPPORTED_SUFFIXES` 的镜像；真正的类型校验在服务端，这里只影响文件选择框的默认过滤 */
export const INTAKE_ACCEPT = '.docx,.pdf,.txt'

const CASE_TYPE_CODES: readonly string[] = [
  'civil',
  'criminal',
  'administrative',
  'labor',
  'intl',
  'special',
  'advisor',
]
const FEE_MODE_CODES: readonly string[] = ['FIXED', 'SEMI_RISK', 'FULL_RISK', 'CUSTOM']

/**
 * 待复核字段的代码 → 律师看得懂的中文。
 *
 * `needs_review` 回的是字段代码（`fixed_amount` / `case_type`…），原样贴给律师等于让他
 * 猜；认不出的代码原样保留——宁可露出一个生代码，也不静默吞掉「这条要人看一眼」。
 */
const FIELD_LABELS: Readonly<Record<string, string>> = {
  name: '项目名称',
  case_type: '项目类型',
  fee_mode: '收费方式',
  fixed_amount: '前期律师费',
  custom_terms: '收费条款',
  parties: '当事人',
  client_name: '委托人',
  start_date: '开始日期',
  end_date: '结束日期',
  specified_date: '签约日期',
}

export function reviewFieldLabel(code: string): string {
  return FIELD_LABELS[code] ?? code
}

export function mapIntakeDraft(result: IntakeAnalyzeResult): ContractIntakeApply {
  const fields = result.draft.fields ?? {}
  const caseType = String(fields.case_type ?? '')
  const feeMode = String(fields.fee_mode ?? '')
  return {
    name: String(fields.name ?? result.draft.raw_title ?? '').trim(),
    caseType: CASE_TYPE_CODES.includes(caseType) ? (caseType as CaseType) : null,
    feeMode: FEE_MODE_CODES.includes(feeMode) ? (feeMode as FeeMode) : null,
    fixedAmount: fields.fixed_amount == null ? '' : String(fields.fixed_amount).trim(),
    customTerms: String(fields.custom_terms ?? '').trim(),
    // `suggested_role` 只有两档（首当事人 = 委托人，其余 = 对方），受益人这类细身份
    // 由律师在 chip 上改；`client_id` 非空 = 后端已按证照号/全称匹配到本地客户档案
    parties: (result.draft.parties ?? [])
      .map((party) => ({
        name: String(party.name ?? '').trim(),
        role: party.suggested_role === 'OPPOSING' ? ('OPPOSING' as const) : ('PRINCIPAL' as const),
        clientId: party.client_id ?? null,
      }))
      .filter((party) => party.name.length > 0),
  }
}

export function useContractIntake({
  inputRef,
  analyze,
  onApply,
}: {
  /** 隐藏的文件输入框（由渲染方持有：hook 的返回值里不放 ref，否则读它会被当成渲染期读 ref） */
  inputRef: RefObject<HTMLInputElement | null>
  /** 上传并解析；不传（没接后端）就不该出现入口 */
  analyze?: (file: File) => Promise<IntakeAnalyzeResult>
  onApply: (apply: ContractIntakeApply) => void
}) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [note, setNote] = useState<ContractIntakeNote | null>(null)

  /** 打开文件选择框；上一次的失败原因 / 旧摘要先清掉，否则新的一次看起来像「没反应」 */
  const open = useCallback(() => {
    setError(null)
    setNote(null)
    inputRef.current?.click()
  }, [inputRef])

  const run = useCallback(
    async (file: File) => {
      if (!analyze) return
      setBusy(true)
      setError(null)
      setNote(null)
      try {
        const result = await analyze(file)
        onApply(mapIntakeDraft(result))
        setNote({
          filename: result.document?.filename || file.name,
          charCount: result.document?.char_count ?? 0,
          model: result.model ?? '',
          needsReview: result.draft?.needs_review ?? [],
          warnings: [...(result.warnings ?? []), ...(result.draft?.warnings ?? [])],
        })
      } catch (e) {
        setError(errMessage(e, '解析失败，可以直接手填'))
      } finally {
        setBusy(false)
      }
    },
    [analyze, onApply],
  )

  const onFileChange = useCallback(
    (event: ChangeEvent<HTMLInputElement>) => {
      const file = event.target.files?.[0]
      // 清空 value：同一份文件改完再选一次，不重置就永远不触发 change
      event.target.value = ''
      if (file) void run(file)
    },
    [run],
  )

  return {
    /** 接没接后端：没接就别让按钮看起来可点 */
    available: analyze != null,
    busy,
    error,
    note,
    open,
    run,
    onFileChange,
  }
}

/** 这一整块的状态与入口，供 `ProjectNameRow` 渲染（对话框据 `busy` 锁住「创建项目」） */
export type ContractIntakeController = ReturnType<typeof useContractIntake>
