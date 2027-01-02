/**
 * 案件独立页「就绪度 / 材料齐备度 / 案号」纯展示逻辑的文案与档位映射。
 *
 * 利益冲突审查属于项目（合同）层面，其档位映射统一在 `workbench/conflict-domain.ts`。
 */

import type { Tone } from '@/lib/tone'

/* ---- 材料齐备度（MaterialSlotOut.status） ---- */
export interface MaterialSlotMeta {
  tone: Tone
  label: string
}

export const MATERIAL_SLOT_META: Record<string, MaterialSlotMeta> = {
  ok: { tone: 'green', label: '齐全' },
  stale: { tone: 'yellow', label: '待更新' },
  miss: { tone: 'red', label: '缺件' },
  na: { tone: 'neutral', label: '不适用' },
}

export function materialSlotMeta(status: string): MaterialSlotMeta {
  return MATERIAL_SLOT_META[status] ?? { tone: 'neutral', label: status || '未知' }
}

/* ---- 案件就绪度（CaseReadinessOut.mode） ---- */
export const READINESS_MODE_LABEL: Record<string, string> = {
  filing: '起诉条件',
  appeal: '答辩条件',
  other: '阶段未适配',
}

export function readinessModeLabel(mode: string): string {
  return READINESS_MODE_LABEL[mode] ?? mode
}

/** 把后端模型字段路径翻成律师可读的中文数据源名称，避免在界面裸露代码路径 */
const READINESS_FIELD_LABELS: Record<string, string> = {
  'Case.parties[].legal_status': '当事人登记',
  'Case.supervising_authorities[]': '管辖法院',
  'Case.start_date': '收案日期',
  CaseMaterial: '已归案材料',
  'Case.target_amount': '涉案金额',
  'Case.previous_case': '前序案件',
  'Case.case_numbers[]': '案号登记',
  'CaseNumber.document_name': '裁判文书',
  parties: '当事人登记',
  supervising_authorities: '管辖法院',
}

export function readinessFieldLabel(field: string): string {
  const key = field.trim()
  if (!key) return ''
  return READINESS_FIELD_LABELS[key] ?? key
}

export function readinessSummary(passed: number, total: number): string {
  if (total === 0) return '本阶段暂无专项校验'
  if (passed === total) return `全部通过（${passed}/${total}）`
  return `${total - passed} 项未通过（已过 ${passed}/${total}）`
}

/* ---- 案号规范化（与后端一致：去空白、全角括号转半角） ---- */
export function normalizeCaseNumber(raw: string): string {
  return raw.trim().replace(/（/g, '(').replace(/）/g, ')')
}

/** 案号输入是否可提交（非空即可，格式由后端校验） */
export function caseNumberValid(raw: string): boolean {
  return normalizeCaseNumber(raw).length > 0
}
