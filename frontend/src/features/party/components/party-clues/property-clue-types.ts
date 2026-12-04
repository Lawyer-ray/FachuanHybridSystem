/**
 * 财产线索的类型词表（前端唯一一份）。
 *
 * 后端 `PropertyClue.CLUE_TYPE_CHOICES`（`backend/apps/client/models/property_clue.py:28-34`）
 * 是唯一真相。列表行的中文名一律用后端回的 `clue_type_label`；这里的 LABEL 只服务两处：
 * 新建 / 编辑弹窗的「类型」下拉（还没建记录，拿不到后端 label），以及后端新增类型而
 * 前端还没发版时的兜底（未知值原样显示，不吞成空白）。
 */

import type { Tone } from '@/lib/tone'

/** 顺序与后端 choices 一致：银行 → 支付宝 → 微信 → 不动产 → 其他 */
export const CLUE_TYPES = ['bank', 'alipay', 'wechat', 'real_estate', 'other'] as const

export type ClueType = (typeof CLUE_TYPES)[number]

export const CLUE_TYPE_LABEL: Record<ClueType, string> = {
  bank: '银行账户',
  alipay: '支付宝账户',
  wechat: '微信账户',
  real_estate: '不动产',
  other: '其他',
}

/** 徽章配色只为扫读时区分三类「钱袋子」与不动产，不含业务语义 */
export const CLUE_TYPE_TONE: Record<ClueType, Tone> = {
  bank: 'blue',
  alipay: 'blue',
  wechat: 'blue',
  real_estate: 'purple',
  other: 'neutral',
}

/** 不用 `as` 断言收窄：查表写法对未知值天然返回 false */
export function isClueType(value: string | null | undefined): value is ClueType {
  return CLUE_TYPES.some((type) => type === value)
}

/** 后端默认 `bank`：空值 / 未知值都落这里（下拉框总得有个选中项，而不是留空） */
export function toClueType(value: string | null | undefined): ClueType {
  return isClueType(value) ? value : 'bank'
}

/** 行内中文名：后端 label 优先（前端发版落后时以服务端为准），其次本地表，最后原样 */
export function clueTypeLabel(clue: { clue_type: string; clue_type_label?: string }): string {
  if (clue.clue_type_label) return clue.clue_type_label
  return isClueType(clue.clue_type) ? CLUE_TYPE_LABEL[clue.clue_type] : clue.clue_type
}

/** 行内徽章配色：未知类型（后端新增）给中性色，不崩 */
export function clueTypeTone(type: string): Tone {
  return isClueType(type) ? CLUE_TYPE_TONE[type] : 'neutral'
}
