import type { OaPreviewPayload } from '../../api/oa-link'
import type { PartyRole } from './PartyChips'
import type { FeeMode } from './FeeClauseField'
import type { CaseType } from './TypePicker'

/**
 * 「OA 案号 → 一张填好的表」的全部换算规则（纯函数：无副作用、无网络、无 React）。
 *
 * ═══ 为什么单独一个文件 ═══
 * 这条链路最容易出错的地方不是取数，而是**取舍**：OA 的字段和本地表单不是一一对应
 * （案件类别 → 项目类型、案件阶段 → 代理阶段、客户/利冲表 → 我方/对方），而且同一个
 * 案号在 OA 里可能有几份卷。这些判断必须能单测，不能埋在 hook 的 `try` 块里。
 *
 * ═══ 三条不猜的口径 ═══
 * 1. **认不出的值一律 null / 空串**（类型、收费方式、阶段），由表单保留原值或走默认集；
 *    硬塞一个猜出来的值，律师看到的是一份"看起来对"的错表。
 * 2. **同案其他当事人 / 第三人默认不进名册**：本地只有「委托人 / 受益人 / 对方当事人」
 *    三个法律地位，OA 的同案被告塞成我方还是对方都可能错——宁可让律师在项目页补。
 * 3. **多份卷不制造假选择**：内容完全一致（案名 + 案号 + 当事人名单）的重复建卷只留一份，
 *    剩下的按「立案日期最新 → 已建档当事人最多 → 案名最长」排序，默认取第一份并允许换。
 */
export interface OaIntakeApply {
  name: string
  /** null = OA 没说清楚，保留律师已选的类型 */
  caseType: CaseType | null
  /** null = OA 没给阶段，跟该案型默认集（空数组是「一个阶段都不要」的意思，不能混用） */
  stages: string[] | null
  feeMode: FeeMode | null
  /** 原样进输入框的字符串（后端 `_normalize_amount` 回的是两位小数字符串） */
  fixedAmount: string
  customTerms: string
  /** OA 收案日期（ISO）；null = 不知道，建项目时按今天 */
  startDate: string | null
  parties: { name: string; role: PartyRole; clientId: number | null }[]
  /** OA 里的律所案号（回写合同要用，可能与律师输入的不同：OA 才是权威） */
  caseNo: string
  guid: string
  detailUrl: string
  /** OA 上的主办律师（只展示，不落库：本地律师 id 要另查，挂错人比不挂更难发现） */
  responsibleLawyer: string
  /** 名册里还没本地档案的人数（大于 0 时界面上要说，否则律师以为都挂上了） */
  unresolved: number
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
 * 金额统一成**输入框里的字符串**。
 *
 * 后端 `_normalize_amount` 回的是 `"20000.00"` 这种字符串（不是数字）——按 number 处理
 * 会让人直接 `+` 或比较，线上静默算错。这里再兜一次数字，历史回包两种都吃得下。
 */
export function amountText(value: string | number | null | undefined): string {
  if (value == null) return ''
  return String(value).trim()
}

/** OA 的两组当事人 → 名册行（委托人 = 我方，利冲表里的对立方 = 对方） */
function partyRows(payload: OaPreviewPayload): OaIntakeApply['parties'] {
  const rows: OaIntakeApply['parties'] = []
  for (const party of payload.clients ?? []) {
    rows.push({ name: String(party.name ?? '').trim(), role: 'PRINCIPAL', clientId: party.client_id ?? null })
  }
  for (const party of payload.opponents ?? []) {
    rows.push({ name: String(party.name ?? '').trim(), role: 'OPPOSING', clientId: party.client_id ?? null })
  }
  // 同名只留第一条：OA 的客户 tab 与利冲表常常各列一次同一个人
  const seen = new Set<string>()
  return rows.filter((row) => {
    if (!row.name || seen.has(row.name)) return false
    seen.add(row.name)
    return true
  })
}

/** OA 案件详情 → 表单要填的东西（认不出的字段一律 null / 空串，见文件头第 1 条） */
export function mapOaPreview(payload: OaPreviewPayload, typedCaseNo: string): OaIntakeApply {
  const parties = partyRows(payload)
  const caseType = String(payload.case_type ?? '')
  const feeMode = String(payload.fee_mode ?? '')
  const stages = (payload.representation_stages ?? []).filter(
    (code): code is string => typeof code === 'string' && code.length > 0,
  )
  return {
    name: String(payload.name || payload.case_number || typedCaseNo).trim(),
    caseType: CASE_TYPE_CODES.includes(caseType) ? (caseType as CaseType) : null,
    stages: stages.length > 0 ? stages : null,
    feeMode: FEE_MODE_CODES.includes(feeMode) ? (feeMode as FeeMode) : null,
    fixedAmount: amountText(payload.fixed_amount),
    customTerms: String(payload.custom_terms ?? '').trim(),
    startDate: payload.start_date ? String(payload.start_date) : null,
    parties,
    caseNo: String(payload.case_number || typedCaseNo).trim(),
    guid: String(payload.guid ?? '').trim(),
    detailUrl: String(payload.detail_url ?? '').trim(),
    responsibleLawyer: String(payload.responsible_lawyer ?? '').trim(),
    unresolved: parties.filter((party) => party.clientId == null).length,
  }
}

/** 「是不是同一份卷」的指纹：案名 + 案号 + 当事人名单（顺序无关） */
export function oaFingerprint(payload: OaPreviewPayload): string {
  const names = partyRows(payload)
    .map((party) => party.name)
    .sort()
    .join('|')
  return [String(payload.name ?? '').trim(), String(payload.case_number ?? '').trim(), names].join('／')
}

export interface OaCandidateSet {
  best: OaPreviewPayload
  /** 其余**内容不同**的卷（供「换一个」） */
  alternatives: OaPreviewPayload[]
  /** 同一案号在 OA 里的总卷数 */
  total: number
  /** 其中内容完全重复、被合并掉的份数 */
  duplicates: number
}

function dateValue(iso: string | null | undefined): number {
  if (!iso) return 0
  const t = Date.parse(iso)
  return Number.isFinite(t) ? t : 0
}

function resolvedParties(payload: OaPreviewPayload): number {
  return partyRows(payload).filter((party) => party.clientId != null).length
}

/**
 * 多命中时定一个默认卷，其余留作备选。
 *
 * 排序：立案日期最新 → 已建档当事人最多 → 案名最长。全部并列时保持 OA 返回顺序
 * （`sort` 是稳定的，别在这里再打乱一次——同一案号反复查，结果必须一模一样）。
 */
export function rankOaCandidates(payloads: readonly OaPreviewPayload[]): OaCandidateSet | null {
  const usable = payloads.filter((payload) => String(payload.guid ?? '').trim().length > 0)
  if (usable.length === 0) return null

  const sorted = [...usable].sort((a, b) => {
    const byDate = dateValue(b.start_date) - dateValue(a.start_date)
    if (byDate !== 0) return byDate
    const byParties = resolvedParties(b) - resolvedParties(a)
    if (byParties !== 0) return byParties
    return String(b.name ?? '').length - String(a.name ?? '').length
  })

  const unique: OaPreviewPayload[] = []
  const seen = new Set<string>()
  let duplicates = 0
  for (const payload of sorted) {
    const key = oaFingerprint(payload)
    if (seen.has(key)) {
      duplicates += 1
      continue
    }
    seen.add(key)
    unique.push(payload)
  }

  return { best: unique[0]!, alternatives: unique.slice(1), total: usable.length, duplicates }
}

/**
 * 失败原因里出现这些词 = OA 登录态没了。它是唯一**有明确下一步**的失败（扫码登录），
 * 所以值得自动弹窗；VPN 没连、超时这类弹登录窗只会让人莫名其妙。
 */
const LOGIN_HINTS = /登录|扫码|Cookie|会话无效|凭证/i

export function looksLikeOaLoginMissing(message: string): boolean {
  return LOGIN_HINTS.test(message)
}

/**
 * 输入框里这个值，看起来是 OA 案号还是项目名称？
 *
 * 新版把「项目名称」和「OA 案号」合成**一个输入框**（少一个按钮、少一行），所以要在输入
 * 第 N 个字的时候判断它是什么。判据必须是**保守**的：漏判只是少了自动带出的便利（律师
 * 照样手填），误判却会拿一个不存在的案子去敲 OA。
 *
 * 三条全中才算案号：
 * 1. 只有 ASCII 字母 / 数字 / `- _ / . ( )`——项目名几乎必然含汉字，OA 案号几乎必然不含；
 * 2. 至少有 4 个连续数字——案号都带年份或流水号（光一个「2026」不算：6 位起）；
 * 3. 6–24 个字符——太短是噪音（年份、编号），太长多半是粘错了东西。
 */
const CASE_NO_SHAPE = /^[A-Za-z0-9][A-Za-z0-9\-_/.()（）]*$/

export function looksLikeOaCaseNo(text: string): boolean {
  const value = text.trim()
  if (value.length < 6 || value.length > 24) return false
  if (!CASE_NO_SHAPE.test(value)) return false
  return /\d{4}/.test(value)
}
