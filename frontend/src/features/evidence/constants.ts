/**
 * 证据域的枚举值 → 中文标签。
 *
 * 四张枚举标签表刻意写满每个枚举值：后端新增一个枚举值时 tsc 会在
 * 类型上直接报缺项，而不是让界面在运行时显示成空字符串。
 */

import type { AuditSeverity, EvidenceDirection, EvidenceType, OriginalStatus } from './types'

/** 证据方向（后端 EvidenceDirection.choices 的中文） */
export const DIRECTION_LABEL: Record<EvidenceDirection, string> = {
  our: '我方证据',
  opponent: '对方证据',
  court: '法院调取',
}

/** 证据种类（后端 EvidenceType.choices 的中文） */
export const EVIDENCE_TYPE_LABEL: Record<EvidenceType, string> = {
  documentary: '书证',
  physical: '物证',
  audiovisual: '视听资料',
  electronic: '电子数据',
  witness: '证人证言',
  appraisal: '鉴定意见',
  inspection: '勘验笔录',
  statement: '当事人陈述',
}

/** 原件状态（后端 OriginalStatus.choices 的中文） */
export const ORIGINAL_STATUS_LABEL: Record<OriginalStatus, string> = {
  has_original: '有原件',
  copy_only: '仅复印件',
  electronic: '电子原件',
}

/**
 * 清单类型（后端 ListType.choices 的中文）。
 *
 * 键类型是 string 而不是联合类型：list_type 从后端原样透传，将来多一份清单
 * （list_7）时界面应显示 `LIST_TYPE_LABEL[t] ?? t`（原始值）而不是 `undefined`。
 */
export const LIST_TYPE_LABEL: Record<string, string> = {
  list_1: '证据清单一',
  list_2: '证据清单二',
  list_3: '证据清单三',
  list_4: '证据清单四',
  list_5: '证据清单五',
  list_6: '证据清单六',
}

/** 清单类型的固定先后（后端 LIST_TYPE_ORDER 的键序）。不在表里的值排在已知值之后 */
export const LIST_TYPE_ORDER: string[] = [
  'list_1',
  'list_2',
  'list_3',
  'list_4',
  'list_5',
  'list_6',
]

/** 审计等级文案：红 = 必须处理，黄 = 需要人确认一遍 */
export const AUDIT_SEVERITY_LABEL: Record<AuditSeverity, string> = {
  red: '需处理',
  yellow: '待确认',
}
