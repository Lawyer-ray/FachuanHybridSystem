/**
 * 证据域的纯函数：页码/大小展示、审计色调、按序号排序、表单脏检查、审计发现分组。
 *
 * 全部无副作用、不碰 react / DOM / 缓存：`sortItemsByOrder` 之类如果就地改数组，
 * 改的就是 react-query 缓存里那一份，所以这里一律返回新数组。
 */

import type {
  AuditFinding,
  EvidenceItem,
  EvidenceItemDraft,
  EvidenceItemPatch,
  ThreeProperties,
} from './types'

/** 页码范围文案：缺任一端回 '-'，同页只写一个数（与后端明细 `page_range_display` 同口径） */
export function pageRangeText(start: number | null, end: number | null): string {
  if (start === null || end === null) return '-'
  return start === end ? String(start) : `${start}-${end}`
}

/**
 * 人类可读的文件大小，**固定一位小数**（「512.0B」「1.5KB」「12.0MB」）。
 *
 * 不直接用 `@/lib/format` 的 formatBytes：那个按档位改小数位（B/KB 取整），
 * 证据表里上下行单位一跳列就歪。证据文件上限 50MB（见 backend/apps/evidence
 * 的 README），不到 GB 档，所以只做三档。非法入参（负值 / NaN）回 '0.0B'，
 * 不让一条脏数据撑破表格。
 */
export function formatFileSize(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return '0.0B'
  if (bytes < 1024) return `${bytes.toFixed(1)}B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)}KB`
  return `${(bytes / 1024 / 1024).toFixed(1)}MB`
}

/** 审计摘要：清单列表行上只有这两个计数（EvidenceListSummary 直接可传） */
type AuditCounts = { audit_red: number; audit_yellow: number }

/** 清单色调：红 > 黄 > 无。红色优先，与 auditLabelOf 的口径一致 */
export function auditToneOf(summary: AuditCounts): 'red' | 'yellow' | 'neutral' {
  if (summary.audit_red > 0) return 'red'
  if (summary.audit_yellow > 0) return 'yellow'
  return 'neutral'
}

/** 清单审计文案：「1 需处理」/「3 待确认」/「无问题」。红黄都有时只报红色条数 */
export function auditLabelOf(summary: AuditCounts): string {
  if (summary.audit_red > 0) return `${summary.audit_red} 需处理`
  if (summary.audit_yellow > 0) return `${summary.audit_yellow} 待确认`
  return '无问题'
}

/**
 * 按清单起始页推算每条明细的页码区间（key = 明细 id）。
 *
 * 口径对齐后端 `services/core/page_range_calculator.py`：按 order 顺序累加，只有
 * page_count > 0 的条目占页码（这类条目后端才写 page_start / page_end），
 * page_count 为 0 的条目跳过、不推进游标。
 *
 * 用途：律师改了页数/顺序、还没保存时，表单就能提示「将变成第 12-15 页」——不能拿
 * items 上的 page_start / page_end 当预期值，那两个要等后端重算才变。
 */
export function expectedPageRanges(
  items: EvidenceItem[],
  startPage: number,
): Map<number, { start: number; end: number }> {
  const ranges = new Map<number, { start: number; end: number }>()
  let cursor = startPage
  for (const item of sortItemsByOrder(items)) {
    if (item.page_count <= 0) continue
    const end = cursor + item.page_count - 1
    ranges.set(item.id, { start: cursor, end })
    cursor = end + 1
  }
  return ranges
}

/** 按 order 升序的**新数组**（不就地改入参）。order 相同时保持原顺序（sort 稳定） */
export function sortItemsByOrder(items: EvidenceItem[]): EvidenceItem[] {
  return [...items].sort((a, b) => a.order - b.order)
}

/**
 * 明细 → 编辑草稿（表单初值）。
 *
 * 空串归一成 undefined：明细上「未设置」是 ''，草稿里用 undefined 表示「没选」，
 * 表单据此显示占位文案；两者在 isDraftDirty 里视为相同。
 */
export function draftFromItem(item: EvidenceItem): EvidenceItemDraft {
  return {
    name: item.name,
    purpose: item.purpose,
    evidence_type: item.evidence_type || undefined,
    direction: item.direction || undefined,
    original_status: item.original_status || undefined,
    original_location: item.original_location || undefined,
    source_channel: item.source_channel || undefined,
  }
}

const PROPERTY_KEYS = ['authenticity', 'legality', 'relevance'] as const

/** 三性/质证逐项比对：缺项与空意见等价（都是「没写」） */
function sameProperties(a: ThreeProperties | undefined, b: ThreeProperties | undefined): boolean {
  return PROPERTY_KEYS.every((key) => {
    const left = a?.[key]
    const right = b?.[key]
    return (left?.opinion ?? '') === (right?.opinion ?? '') && (left?.reason ?? '') === (right?.reason ?? '')
  })
}

/** 补丁里参与脏检查的标量字段（EvidenceItemPatch 的可选标量一一对应，写漏 tsc 会报） */
const SCALAR_PATCH_KEYS = [
  'name',
  'purpose',
  'direction',
  'evidence_type',
  'original_status',
  'original_location',
  'source_channel',
] as const satisfies readonly (keyof EvidenceItem & keyof EvidenceItemPatch)[]

/** 空串 / null / undefined 都算「没填」：表单清空再选回原值不该显示成有未保存改动 */
const filled = (value: unknown): unknown => (value === null || value === undefined ? '' : value)

/**
 * 补丁里是否真有改动（决定「保存」按钮是否可点）。
 *
 * 只看补丁里出现过的键：`undefined` = 这次不改。三性 / 质证逐项比而不是
 * JSON.stringify 比——对象键序不同会假报脏。
 */
export function isDraftDirty(item: EvidenceItem, patch: EvidenceItemPatch): boolean {
  const scalarDirty = SCALAR_PATCH_KEYS.some(
    (key) => patch[key] !== undefined && filled(item[key]) !== filled(patch[key]),
  )
  if (scalarDirty) return true
  if (patch.three_properties !== undefined && !sameProperties(item.three_properties, patch.three_properties)) {
    return true
  }
  // 质证与三性同口径：逐项比对，同值 / 全空都不算脏
  return patch.cross_examination !== undefined && !sameProperties(item.cross_examination, patch.cross_examination)
}

/**
 * 把审计发现按明细分组（key = item_id，null = 清单级问题）。
 *
 * 组内保持传入顺序（不重排：要按严重度排是调用方的事），渲染直接平铺。
 */
export function groupFindingsByItem(findings: AuditFinding[]): Map<number | null, AuditFinding[]> {
  const grouped = new Map<number | null, AuditFinding[]>()
  for (const finding of findings) {
    const bucket = grouped.get(finding.item_id)
    if (bucket) bucket.push(finding)
    else grouped.set(finding.item_id, [finding])
  }
  return grouped
}
