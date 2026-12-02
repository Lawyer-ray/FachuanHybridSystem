/** 续封申请书的前端纯函数：期限口径、缺项定位、可提交判定。
 *
 * 期限表必须与后端 `term_rules.STATUTORY_TERM_MONTHS` 一致——两边各写一份是没办法的事
 * （一端要离线算给用户看，不能为改一个下拉就发请求），但**只有这一份**前端副本，
 * 组件里禁止再拼中文标签或期限数字。
 */

import type { AssetType, Measure, RenewalDraft } from './types'

/** 《民诉法解释》第 487 条：存款/网络资金 1 年、动产 2 年、不动产与其他财产权 3 年。 */
export const TERM_MONTHS_BY_ASSET: Record<AssetType, number> = {
  bank_deposit: 12,
  online_funds: 12,
  movable: 24,
  real_estate: 36,
  equity: 36,
  other: 12,
}

export const ASSET_TYPE_LABEL: Record<AssetType, string> = {
  bank_deposit: '银行存款',
  online_funds: '网络资金（财付通·支付宝）',
  real_estate: '不动产',
  movable: '动产',
  equity: '股权及其他财产权',
  other: '其他',
}

export const ASSET_TYPES: AssetType[] = [
  'bank_deposit',
  'online_funds',
  'real_estate',
  'movable',
  'equity',
  'other',
]

/**
 * 法院联系人角色的本地兜底标签。
 *
 * 后端 `CourtContact.role` 存的是 `ContactRole` 的枚举值，中文标签由后端 `role_label`
 * 带出（docx 渲染也走那一份）。但历史留痕快照与旧部署里没有 `role_label`，直接渲染
 * `role` 会把 `clerk` 原样给律师看——所以这里留一份**只覆盖续封会取的三类**的兜底，
 * 其它值原样透出（法院侧岗位名各院叫法不一，硬映射一定会漏，不能瞎翻）。
 */
export const COURT_CONTACT_ROLE_LABEL: Record<string, string> = {
  clerk: '书记员',
  judge: '法官',
  execution_officer: '执行员',
}

/** 联系人的展示岗位名：后端 `role_label` 优先 → 本地映射 → 原样枚举值（不猜、不吞）。 */
export function courtContactRoleLabel(contact: { role: string; role_label?: string | null }): string {
  const fromBackend = contact.role_label?.trim()
  if (fromBackend) return fromBackend
  return COURT_CONTACT_ROLE_LABEL[contact.role] ?? contact.role
}

/** 加 N 个月，月末溢出夹到目标月最后一天（2025-01-31 + 1 月 → 2025-02-28）。
 *
 * 用 `Date` 的 `setMonth` 会溢出到 3 月 3 日——保全期限跨 2 月极常见，差三天就是错的日期，
 * 所以手动夹 day。日期按 UTC 解析，避免本地时区把「2025-01-16」算成前一天。
 */
export function addMonths(iso: string, months: number): string | null {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso)
  if (!match) return null
  const [, y, m, d] = match
  const year = Number(y)
  const month = Number(m) - 1 + months
  const targetYear = year + Math.floor(month / 12)
  const targetMonth = ((month % 12) + 12) % 12
  const lastDay = new Date(Date.UTC(targetYear, targetMonth + 1, 0)).getUTCDate()
  const day = Math.min(Number(d), lastDay)
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${targetYear}-${pad(targetMonth + 1)}-${pad(day)}`
}

/** 到期日：文书明写的优先，否则按起始日 + 期限推算，都没有返回 null。 */
export function resolveEndDate(measure: Measure): string | null {
  if (measure.freeze_end) return measure.freeze_end
  if (!measure.freeze_start) return null
  const term = measure.term_months || TERM_MONTHS_BY_ASSET[measure.asset_type] || 12
  return addMonths(measure.freeze_start, term)
}

/** 到期提示的语气档：已过期 / 45 天内（后端续封窗口）/ 还早。颜色由组件决定，域内不写 class。 */
export type DueTone = 'past' | 'soon' | 'later'

export interface DueHint {
  /** 距今天数：负=已过期，0=今天到期 */
  days: number
  /** 人话文案，如「剩 12 天」（超过两个月折算成月，与 workbench 的到期口径一致） */
  label: string
  tone: DueTone
}

/** 后端约定的续封窗口（天）：落在窗口内的到期日算「快了」。 */
const RENEWAL_WINDOW_DAYS = 45

/**
 * 历史列表的「还剩几天」：按留痕的 `next_due_date`（YYYY-MM-DD）算到 `today` 的天数。
 *
 * 日期先过 4-2-2 数字段再交给 `Date`：脏值（`"0-0-0"` / 缺字段）会让 `Date` 得到
 * 1899 年或 NaN，渲染成「已到期 46000 天」比不显示更糟，所以一律返回 `null` 由调用方
 * 决定不渲染。口径对齐 `workbench/domain.ts` 的 `relDue`（今日到期 / 已到期 N 天 /
 * 剩 N 天，超 60 天折成月）——同一批到期日不该因为在哪张卡上看而给出两种说法。
 */
export function dueHint(nextDueDate: string | null | undefined, today: Date = new Date()): DueHint | null {
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(nextDueDate ?? '')
  if (!match) return null
  const year = Number(match[1])
  const month = Number(match[2])
  const day = Number(match[3])
  if (month < 1 || month > 12 || day < 1 || day > 31) return null
  const target = new Date(year, month - 1, day)
  if (Number.isNaN(target.getTime())) return null

  const rounded = Math.round((target.getTime() - today.getTime()) / 86_400_000)
  // `-0` 归一成 `0`：两者 `===` 相等但 `Object.is` 不等，留着会在等值断言与序列化里
  // 冒出诡异差异（"今日到期"那一天算出来的正是 `-0`）
  const days = rounded === 0 ? 0 : rounded
  const label =
    days === 0
      ? '今日到期'
      : days < 0
        ? `已到期 ${-days} 天`
        : days <= 60
          ? `剩 ${days} 天`
          : `剩 ${Math.round(days / 30)} 个月`
  const tone: DueTone = days < 0 ? 'past' : days <= RENEWAL_WINDOW_DAYS ? 'soon' : 'later'
  return { days, label, tone }
}

/** 缺项 key 是否落在 `missing` 里。支持 `respondents[2].id_number` 这种带下标的形态。 */
export function isMissing(draft: RenewalDraft, key: string): boolean {
  return draft.missing.includes(key)
}

export function missingCount(draft: RenewalDraft): number {
  return draft.missing.length
}

/** 缺项 key → 人话，用于「还差什么」提示。未知 key 原样显示，方便发现前后端漂移。 */
export const MISSING_LABEL: Record<string, string> = {
  court_name: '法院名称',
  execution_number: '执行案号',
  ruling_date: '裁定日期',
  'applicant.name': '申请人名称',
  'applicant.address': '申请人地址',
  'applicant.id_number': '申请人统一社会信用代码',
  'applicant.legal_rep': '申请人法定代表人',
  'respondents[].name': '被申请人名称',
  'respondents[].id_number': '被申请人证件号/信用代码',
  'respondents[].address': '被申请人地址',
  'respondents[].phone': '被申请人电话',
  'measures[].debtor': '措施的被执行人',
  'measures[].institution': '开户行/支付机构',
  'measures[].account_tail': '账号尾号',
  'measures[].freeze_start': '冻结起始日',
  'measures[].freeze_end': '冻结到期日',
}

export function missingLabel(key: string): string {
  const generic = key.replace(/\[\d+\]/g, '[]')
  return MISSING_LABEL[generic] ?? key
}

/** 能不能生成：案号与法院是文书的骨，至少要有一条填全了被执行人与到期日的措施。 */
export function canSubmit(draft: RenewalDraft): boolean {
  if (!draft.court_name.trim() || !draft.execution_number.trim()) return false
  return draft.measures.some((m) => m.debtor.trim() !== '' && resolveEndDate(m) !== null)
}

/**
 * 本地重算缺项 key（与后端 `CONTRACT.md §2.7` 同一批字符串）。
 *
 * 放纯函数里而不是组件里：它要能被单测，也要能进 react-refresh 的白名单
 * （组件文件只导出组件）。
 */
export function recomputeMissing(draft: RenewalDraft): Set<string> {
  const missing = new Set<string>()
  if (!draft.court_name.trim()) missing.add('court_name')
  if (!draft.execution_number.trim()) missing.add('execution_number')
  if (!draft.ruling_date) missing.add('ruling_date')
  if (!draft.applicant.name.trim()) missing.add('applicant.name')
  if (!draft.applicant.id_number.trim()) missing.add('applicant.id_number')
  if (!draft.applicant.address.trim()) missing.add('applicant.address')
  draft.respondents.forEach((person, index) => {
    if (!person.name.trim()) missing.add(`respondents[${index}].name`)
    if (!person.id_number.trim()) missing.add(`respondents[${index}].id_number`)
    if (!person.address.trim()) missing.add(`respondents[${index}].address`)
  })
  draft.measures.forEach((measure, index) => {
    if (!measure.debtor.trim()) missing.add(`measures[${index}].debtor`)
    if (!measure.institution.trim()) missing.add(`measures[${index}].institution`)
    // 起始日不再要求：律师只关心什么时候到期，起始日只是推算到期日的中间量
    if (!resolveEndDate(measure)) missing.add(`measures[${index}].freeze_end`)
  })
  return missing
}
