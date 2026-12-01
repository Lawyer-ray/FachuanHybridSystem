import { parseISO } from 'date-fns'

import { todayKey } from '@/lib/date'
import type { AutomationReportLevel } from './api'

/**
 * 汇报的展示口径（卡片与详情抽屉共用一份）。
 *
 * 为什么单独成文件：调门圆点与「今天/昨天/11月28日」在卡片行与抽屉标题里各出现
 * 一次，两处各写一遍就会出现「行上写今天、抽屉里写 11月30日」这种对不上的怪象。
 */

/** 调门 → 行首圆点配色：info 灰 / attention 琥珀 / error 红 */
const LEVEL_DOT: Record<AutomationReportLevel, string> = {
  info: 'bg-muted-foreground/40',
  attention: 'bg-status-yellow',
  error: 'bg-status-red',
}

/** 后端将来新增档位时别让圆点凭空消失，按 info 画（故入参按 string 收） */
export function levelDot(level: string): string {
  return LEVEL_DOT[level as AutomationReportLevel] ?? LEVEL_DOT.info
}

/**
 * 汇报日期 → 「今天 / 昨天 / 11月28日」。
 *
 * 不用 `@/lib/format` 的 friendlyTime：它的口径是「今天 09:30」，而 report_date 是**日期**
 * （无时刻，parseISO 得本地零点），拼出来是「今天 00:00」，看着像凌晨跑的。
 * 这里只到天；今天/昨天的判定与首页其余部分同源（`@/lib/date` 的 dateKey 口径）。
 */
export function reportDayLabel(reportDate: string, today: Date): string {
  const yesterday = new Date(today)
  yesterday.setDate(today.getDate() - 1)
  if (reportDate === todayKey(today)) return '今天'
  if (reportDate === todayKey(yesterday)) return '昨天'
  const d = parseISO(reportDate)
  return Number.isNaN(d.getTime()) ? reportDate : `${d.getMonth() + 1}月${d.getDate()}日`
}

/** 计数摘要：`6 份材料 · 36 页 · 2 份待核对`（只挑认识的键，别的机器人有别的计数口径） */
export function countsSummary(counts: Record<string, number>): string {
  const parts: string[] = []
  if (counts.materials) parts.push(`${counts.materials} 份材料`)
  if (counts.pages) parts.push(`${counts.pages} 页`)
  if (counts.need_review) parts.push(`${counts.need_review} 份待核对`)
  return parts.join(' · ')
}
