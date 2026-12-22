/**
 * 案件独立页「就绪度 / 利冲 / 模板 / 案号」四块纯展示逻辑的文案与档位映射。
 *
 * 与 `conflict-domain.ts` 同一纪律：把「后端枚举 → 界面档位」收敛在一处，组件只读。
 * 特别是**利冲三档**（red / yellow / neutral）与**材料槽位四档**（ok / stale / miss / na），
 * 文案写错就会诱导律师把「没查成 / 疑似」当成「无冲突」或「不缺件」。
 */

import type { Tone } from '@/lib/tone'

/* ---- 利冲预检（POST /cases/{id}/conflict-check 的 ConflictHitOut.level） ---- */
export interface ConflictLevelMeta {
  tone: Tone
  label: string
  hint: string
}

export const CONFLICT_LEVEL_META: Record<string, ConflictLevelMeta> = {
  red: { tone: 'red', label: '确定冲突', hint: '同名且证件号相同 —— 同一人出现在对方阵营，必须停' },
  yellow: { tone: 'yellow', label: '疑似冲突', hint: '同名但证件号不同 —— 疑似重名，需律师复核' },
  neutral: { tone: 'neutral', label: '无法自动判定', hint: '同名但缺少证件号，提示补全资料，不是冲突' },
}

export function conflictLevelMeta(level: string): ConflictLevelMeta {
  return (
    CONFLICT_LEVEL_META[level] ?? {
      tone: 'neutral',
      label: level || '未知档位',
      hint: '后端返回了未登记的档位，按需人工复核处理',
    }
  )
}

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

/** 一条就绪度校验项：`ok=false` 的才需要显眼，`field` 非空时展示「依据字段」作为回溯源 */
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
