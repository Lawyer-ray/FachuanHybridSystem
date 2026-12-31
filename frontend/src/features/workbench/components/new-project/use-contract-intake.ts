import { useCallback, useEffect, useRef, useState, type ChangeEvent, type RefObject } from 'react'

import { errMessage } from '@/lib/errors'

import type { EnrichPartiesResult, EnrichPartyInput } from '@/lib/enterprise-lookup'

import type { IntakeAnalyzeResult, IntakePartyAnalyzeResult } from '../../api/intake'
import type { FeeMode } from './FeeClauseField'
import type { PartyRole } from './PartyChips'
import type { CaseType } from './TypePicker'
import {
  usePartyIntake,
  type PartyIntakeSelection,
} from './use-party-intake'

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
 * ═══ 两个入口，一条路 ═══
 * 点图标选文件、或者把合同**拖进窗口任意位置**（`useWindowFileDrop`），最后都落到同一个
 * `run(file)`：能被拖进来的东西和能选进来的东西必须一样。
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
  /** 服务期起止 / 签约日期（YYYY-MM-DD）；空串 = 合同没写/模型没抽到，保留表单原值 */
  startDate: string
  endDate: string
  specifiedDate: string
  parties: { name: string; role?: PartyRole; clientId: number | null }[]
}

/** 解析成功后的摘要行（文件名 / 字数 / 模型 / 待复核 / 警示） */
export interface ContractIntakeNote {
  filename: string
  charCount: number
  model: string
  needsReview: string[]
  warnings: string[]
}

/** 文件选择框的类型过滤：文书类（docx/txt）走合同回填，图片与扫描 PDF 走多当事人识别 */
export const INTAKE_ACCEPT = '.docx,.pdf,.txt,.jpg,.jpeg,.png'

/** 图片后缀：直接走多当事人识别（判决书照片等，没有文字层） */
const IMAGE_SUFFIXES = ['.jpg', '.jpeg', '.png']

function suffixOf(filename: string): string {
  const i = filename.lastIndexOf('.')
  return i >= 0 ? filename.slice(i).toLowerCase() : ''
}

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
  sign_date: '签约日期',
  specified_date: '签约日期',
}

/** 拖的是不是文件：拖一段选中文字 / 一个链接进来，不该弹「松开识别」 */
function isFileDrag(event: globalThis.DragEvent): boolean {
  return Array.from(event.dataTransfer?.types ?? []).includes('Files')
}

/**
 * dragover 停发多久算「指针已经离开窗口」。
 *
 * 悬停期间浏览器会**持续**发 dragover（Chrome 约 50–100ms 一次，Firefox 规范上约 350ms），
 * 所以「还有没有心跳」比 dragenter/dragleave 配对可靠得多——后者在各个浏览器上的顺序、
 * 次数都不一致（拖过子元素会成对增发、relatedTarget 常常是 null），用计数或 relatedTarget
 * 判断轻则闪，重则提示层卡住不收。留 500ms 余量，离开窗口后最多半秒提示层自己消失。
 */
const DROP_IDLE_MS = 500

/**
 * 文件被拖进窗口 = 想导入这份合同；挂在 window 上而不是弹窗面板上。
 *
 * ═══ 为什么是整窗，不是面板 ═══
 * 1. **面板边界不是用户的边界**。文件在弹窗外一点点松手，浏览器会直接打开它——整个 SPA
 *    被替换掉，填了一半的表单全没了。窗口级必须拦掉这个默认行为，这是正确性问题不是体验问题；
 * 2. 面板本身是滚动容器，投放区做成「面板矩形」还会跟滚动、遮罩、子元素各写一套；
 * 3. 拖放期间用户想的是「松手放到这里」，不是「这块区域是否精确覆盖」。
 *
 * ═══ 为什么只有 dragover + drop + 心跳 ═══
 * 见 `DROP_IDLE_MS`：亮/灭各由一个可靠信号决定（有心跳 = 亮；drop / 心跳断 = 灭），
 * 不依赖任何 enter/leave 配对。
 */
export function useWindowFileDrop({
  enabled,
  onFile,
}: {
  /** 只有弹窗打开、且接上了上传实现才接管拖放 */
  enabled: boolean
  onFile: (file: File) => void
}) {
  const [dragging, setDragging] = useState(false)
  const hideTimer = useRef<number | null>(null)

  useEffect(() => {
    if (!enabled) return
    const clearTimer = () => {
      if (hideTimer.current != null) {
        window.clearTimeout(hideTimer.current)
        hideTimer.current = null
      }
    }
    const scheduleHide = () => {
      clearTimer()
      hideTimer.current = window.setTimeout(() => {
        hideTimer.current = null
        setDragging(false)
      }, DROP_IDLE_MS)
    }

    const handleDragOver = (event: globalThis.DragEvent) => {
      if (!isFileDrag(event)) return
      // 必须拦下：不拦就是浏览器接管——把文件当页面打开，弹窗和表单一起没
      event.preventDefault()
      if (event.dataTransfer) event.dataTransfer.dropEffect = 'copy'
      setDragging(true)
      scheduleHide()
    }
    const handleDrop = (event: globalThis.DragEvent) => {
      if (!isFileDrag(event)) return
      event.preventDefault()
      clearTimer()
      setDragging(false)
      const file = event.dataTransfer?.files?.[0]
      if (file) onFile(file)
    }

    window.addEventListener('dragover', handleDragOver)
    window.addEventListener('drop', handleDrop)
    return () => {
      clearTimer()
      window.removeEventListener('dragover', handleDragOver)
      window.removeEventListener('drop', handleDrop)
      setDragging(false)
    }
  }, [enabled, onFile])

  return dragging
}

/** 只认形如 `YYYY-MM-DD` 的字符串：后端认不出的值是空串，其他形态不能塞给 <input type=date> */
function isoDate(value: unknown): string {
  if (typeof value !== 'string') return ''
  const text = value.trim()
  return /^\d{4}-\d{2}-\d{2}$/.test(text) ? text : ''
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
    // 后端 normalize 已经用确定性规则把原文日期解析成 ISO；解析不出/没写就是空串。
    // 这里以前完全没有把日期带进表单，导致「合同写了期限、建出来的项目起止日全是空」
    startDate: isoDate(fields.start_date),
    endDate: isoDate(fields.end_date),
    specifiedDate: isoDate(fields.specified_date),
    // `suggested_role` 只有两档（委托人 / 对方，多个共同甲方都算委托人——由后端按
    // role_in_contract 与 client_name 判定，不是「首当事人之外全是对方」），
    // 受益人这类细身份由律师在 chip 上改；`client_id` 非空 = 后端已按证照号/全称匹配到本地客户档案
    parties: (result.draft.parties ?? [])
      .map((party) => {
        const role =
          party.suggested_role === 'OPPOSING'
            ? ('OPPOSING' as const)
            : party.suggested_role === 'PRINCIPAL'
              ? ('PRINCIPAL' as const)
              : undefined
        return {
          name: String(party.name ?? '').trim(),
          ...(role ? { role } : {}),
          clientId: party.client_id ?? null,
        }
      })
      .filter((party) => party.name.length > 0),
  }
}

export function useContractIntake({
  inputRef,
  open: dialogOpen,
  analyze,
  analyzeParties,
  enrichParties,
  onApply,
  onApplyParties,
}: {
  /** 隐藏的文件输入框（由渲染方持有：hook 的返回值里不放 ref，否则读它会被当成渲染期读 ref） */
  inputRef: RefObject<HTMLInputElement | null>
  /** 弹窗是否打开：关着的时候不接管窗口拖放（否则页面里别的拖放会被我们吃掉） */
  open: boolean
  /** 上传合同并解析；不传（没接后端）就不该出现入口 */
  analyze?: (file: File) => Promise<IntakeAnalyzeResult>
  /** 多当事人文书（判决书图片 / 扫描 PDF）解析；不传则图片直接报不可用 */
  analyzeParties?: (file: File) => Promise<IntakePartyAnalyzeResult>
  /** 批量查企业信息（只读）；不传则预览不补全 */
  enrichParties?: (parties: EnrichPartyInput[]) => Promise<EnrichPartiesResult>
  onApply: (apply: ContractIntakeApply) => void
  /** 律师确认后的多方当事人整批进名册 */
  onApplyParties?: (list: PartyIntakeSelection[]) => void
}) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [note, setNote] = useState<ContractIntakeNote | null>(null)
  const partyIntake = usePartyIntake({ enrich: enrichParties, onConfirm: onApplyParties })
  const { start: startPartyIntake, cancel: cancelPartyIntake } = partyIntake

  /** 打开文件选择框；上一次的失败原因 / 旧摘要先清掉，否则新的一次看起来像「没反应」 */
  const open = useCallback(() => {
    setError(null)
    setNote(null)
    inputRef.current?.click()
  }, [inputRef])

  const run = useCallback(
    async (file: File) => {
      // 正在解析时再拖一份进来：忽略，否则两次解析回来会把表单互相覆盖
      const hasAny = analyze != null || analyzeParties != null
      if (!hasAny || busy) return
      setBusy(true)
      setError(null)
      setNote(null)
      const suffix = suffixOf(file.name)
      try {
        if (IMAGE_SUFFIXES.includes(suffix)) {
          if (!analyzeParties) throw new Error('图片识别未接入，请手填或改用 PDF / Word')
          startPartyIntake(await analyzeParties(file), file)
          return
        }
        if (!analyze) throw new Error('文书识别未接入')
        try {
          const result = await analyze(file)
          cancelPartyIntake()
          onApply(mapIntakeDraft(result))
          setNote({
            filename: result.document?.filename || file.name,
            charCount: result.document?.char_count ?? 0,
            model: result.model ?? '',
            needsReview: result.draft?.needs_review ?? [],
            warnings: [...(result.warnings ?? []), ...(result.draft?.warnings ?? [])],
          })
        } catch (contractError) {
          // PDF 合同解析失败（常见：扫描件没有可提取的文字层）→ 回退多当事人识别
          if (suffix !== '.pdf' || !analyzeParties) throw contractError
          try {
            startPartyIntake(await analyzeParties(file), file, '扫描件按文书识别了当事人')
          } catch {
            throw contractError
          }
        }
      } catch (e) {
        setError(errMessage(e, '解析失败，可以直接手填'))
      } finally {
        setBusy(false)
      }
    },
    [analyze, analyzeParties, busy, cancelPartyIntake, onApply, startPartyIntake],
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

  /* ── 拖放：整块面板都是投放区（律师手上就摆着那份合同，不该先想「往哪拖」）── */
  // 包一层：`run` 是 async，直接传进去会被当成「返回 Promise 的 void 回调」
  const acceptDropped = useCallback((file: File) => {
    void run(file)
  }, [run])
  const dragging = useWindowFileDrop({
    enabled: (analyze != null || analyzeParties != null) && dialogOpen,
    onFile: acceptDropped,
  })

  return {
    /** 接没接后端：没接就别让按钮看起来可点 */
    available: analyze != null || analyzeParties != null,
    busy,
    error,
    note,
    /** 多当事人可编辑预览（图片 / 扫描 PDF） */
    partyIntake,
    /** 有文件正被拖着悬在窗口上：面板据此盖一层「松开即识别」 */
    dragging,
    open,
    run,
    onFileChange,
  }
}

/** 这一整块的状态与入口，供 `ProjectNameRow` 渲染（对话框据 `busy` 锁住「创建项目」） */
export type ContractIntakeController = ReturnType<typeof useContractIntake>
