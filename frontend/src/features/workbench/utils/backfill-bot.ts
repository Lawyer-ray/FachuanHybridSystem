import { parseISO } from 'date-fns'

import { dateKey } from '@/lib/date'
import type { OaBackfillBotSession, OaBackfillBotSummary } from '../api/oa-backfill-bot'

/**
 * 「OA 案号回填机器人」卡片的纯口径：频率预设、后端时间串 → 日期输入框的值、
 * 摘要文案、下拉选项、进度百分比、草稿是否有改动。
 *
 * 从面板里抽出来是为了能直接单测（见 `backfill-bot.test.ts`）：这些地方算错了，
 * 卡片就会对律师说错话，而放在组件里只能靠渲染断言间接覆盖。
 */

/** 频率下拉的一项：后端只认分钟数，律师只认「每天 / 每周」 */
export interface IntervalPreset {
  minutes: number
  label: string
}

export const INTERVAL_PRESETS: IntervalPreset[] = [
  { minutes: 360, label: '每 6 小时' },
  { minutes: 720, label: '每 12 小时' },
  { minutes: 1440, label: '每天' },
  { minutes: 10080, label: '每周' },
]

/** 后端没给 interval 时下拉的兜底选中项（真实默认值由后端定，前端不另立一份） */
export const DEFAULT_INTERVAL_MINUTES = 1440

/** 连续失败到这个次数，后端会自己停用；面板只负责把这件事说清楚 */
export const FAILURE_STOP_THRESHOLD = 3

/** 表单的两个受控值（时间起点 / 频率），草稿与服务器状态都用这个形状比较 */
export interface ScheduleDraft {
  watchSince: string
  intervalMinutes: number
}

/** 后端的时间串（ISO / naive / date 混着来）→ `<input type="date">` 要的本地 `YYYY-MM-DD` */
export function toDateInputValue(iso: string | null | undefined): string {
  if (!iso) return ''
  const d = parseISO(iso)
  return Number.isNaN(d.getTime()) ? '' : dateKey(d)
}

/** 摘要里律师关心的四个数（其余计数是排障口径，不占卡片） */
export function summaryText(s: OaBackfillBotSummary | undefined): string {
  const n = (v: number | undefined) => v ?? 0
  return `已回填 ${n(s?.filled_count)} · 待确认 ${n(s?.multiple_count)} · 未找到 ${n(s?.not_found_count)} · 失败 ${n(s?.error_count)}`
}

/** 下拉选项：后端可能给出预设之外的分钟数（历史记录 / 后台改过），照原值补一行，不悄悄换成最近预设 */
export function intervalOptionsFor(intervalMinutes: number): IntervalPreset[] {
  return INTERVAL_PRESETS.some((p) => p.minutes === intervalMinutes)
    ? INTERVAL_PRESETS
    : [...INTERVAL_PRESETS, { minutes: intervalMinutes, label: `每 ${intervalMinutes} 分钟` }]
}

/** 进度百分比：没拿到总数时按 0 显示（不猜分母）；四舍五入后封顶 100 */
export function progressPercent(active: Pick<OaBackfillBotSession, 'processed_count' | 'total_count'> | null): number {
  if (!active || active.total_count <= 0) return 0
  return Math.min(100, Math.round((active.processed_count / active.total_count) * 100))
}

/** 时间起点为空串 = 沿用后端口径（从现在起算），不算改动；频率与服务器值不同才算 */
export function isScheduleDirty(draft: ScheduleDraft, saved: ScheduleDraft): boolean {
  return (
    (draft.watchSince !== '' && draft.watchSince !== toDateInputValue(saved.watchSince)) ||
    draft.intervalMinutes !== saved.intervalMinutes
  )
}
