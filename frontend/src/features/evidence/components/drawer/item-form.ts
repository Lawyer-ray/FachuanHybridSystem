/**
 * 证据明细抽屉的表单模型：明细 ↔ 表单 ↔ 请求体的纯函数。
 *
 * 不碰 react / DOM：空串、未填、清空这几种口径全靠这里统一，单独放 node 环境单测
 * 就能钉住（`item-form.test.ts`），不必起 jsdom 渲染抽屉。
 */
import { draftFromItem, formatFileSize } from '../../domain'
import type {
  EvidenceDirection,
  EvidenceItem,
  EvidenceItemDraft,
  EvidenceItemPatch,
  EvidenceType,
  OriginalStatus,
  ThreeProperties,
} from '../../types'

export interface ItemForm {
  name: string
  purpose: string
  evidenceType: EvidenceType | ''
  direction: EvidenceDirection | ''
  originalStatus: OriginalStatus | ''
  originalLocation: string
  sourceChannel: string
  threeProperties: ThreeProperties
}

export const EMPTY_FORM: ItemForm = {
  name: '', purpose: '', evidenceType: '', direction: '', originalStatus: '', originalLocation: '', sourceChannel: '',
  threeProperties: {},
}
export const emptyForm = (): ItemForm => ({ ...EMPTY_FORM, threeProperties: {} })

/** 明细 → 表单初值；空串/缺项统一成「未填」（枚举字段是 ''） */
export function formFromItem(item: EvidenceItem): ItemForm {
  const draft = draftFromItem(item)
  return {
    ...EMPTY_FORM,
    name: draft.name,
    purpose: draft.purpose,
    evidenceType: draft.evidence_type ?? '',
    direction: draft.direction ?? '',
    originalStatus: draft.original_status ?? '',
    originalLocation: draft.original_location ?? '',
    sourceChannel: draft.source_channel ?? '',
    threeProperties: item.three_properties,
  }
}

/** 新建请求体：后端只认名称 / 证明目的 + 四个可选字段，三性要等明细存在后走补丁 */
export function toDraft(form: ItemForm): EvidenceItemDraft {
  return {
    name: form.name.trim(),
    purpose: form.purpose.trim(),
    evidence_type: form.evidenceType || undefined,
    direction: form.direction || undefined,
    original_status: form.originalStatus || undefined,
    original_location: form.originalLocation.trim() || undefined,
    source_channel: form.sourceChannel.trim() || undefined,
  }
}

/** 局部更新请求体：空串是「清空」，不能归一成 undefined（那等于这次不改） */
export function toPatch(form: ItemForm): EvidenceItemPatch {
  return {
    name: form.name.trim(),
    purpose: form.purpose.trim(),
    evidence_type: form.evidenceType,
    direction: form.direction,
    original_status: form.originalStatus,
    original_location: form.originalLocation.trim(),
    source_channel: form.sourceChannel.trim(),
    three_properties: form.threeProperties,
  }
}

/** 文件区一行：「名称 · N 页 · 1.5MB」 */
export function fileMetaText(item: EvidenceItem): string {
  return [item.file_name, item.page_count > 0 ? `${item.page_count} 页` : '', formatFileSize(item.file_size)].filter(Boolean).join(' · ')
}

/* ── 三性字段的键与结论词：纯常量，与表单换算同处一个纯模块（放 .tsx 里会让 Fast Refresh 退化）── */

export type ThreeKey = keyof ThreeProperties

export const THREE_KEYS: ThreeKey[] = ['authenticity', 'legality', 'relevance']
export const THREE_LABEL: Record<ThreeKey, string> = { authenticity: '真实性', legality: '合法性', relevance: '关联性' }
/** 三性只给这三个结论词；空串 = 还没写 */
export const OPINION_OPTIONS = ['认可', '部分认可', '不认可'] as const
