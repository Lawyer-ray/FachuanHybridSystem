/**
 * 首页纯领域逻辑：日期与月历网格的纯函数。
 *
 * 事件归一化 / 同一庭审合并 / 统计口径已移到后端
 * （GET /reminders/calendar，与 Django admin 日历共用同一个 service），
 * 前端不再自己合并或计数——否则两边口径会漂移。
 * 这里只保留与后端无关的日期计算，便于单测。
 */

import { dateKey } from '@/lib/date'

/* ------------------------------------------------------------------ 日期工具
 *（pad2 / dateKey / todayKey 已上提 @/lib/date，workbench / document-recognition 共用） */

/** YYYY-MM-DD → 本地 Date（缺段时得 Invalid Date，与旧运行时行为一致） */
export function parseKey(key: string): Date {
  const [y, m, d] = key.split('-').map(Number)
  return new Date(y ?? NaN, (m ?? NaN) - 1, d ?? NaN)
}

/** 星期标题用：周一起点的月历网格里，日期 d 是第几列（0=周一） */
export function weekdayColumn(d: Date): number {
  return (d.getDay() + 6) % 7
}

/** 中文日期：'9 月 17 日' */
export function formatCN(d: Date): string {
  return `${d.getMonth() + 1} 月 ${d.getDate()} 日`
}

/** 中文星期：'周四'（getDay() 恒在 0-6，?? 兜底仅满足类型检查） */
export function formatWeekdayCN(d: Date): string {
  return ['周日', '周一', '周二', '周三', '周四', '周五', '周六'][d.getDay()] ?? ''
}

/* ------------------------------------------------------------------ 完成态 */

/**
 * 勾选完成时要写的 reminder id 集合。
 *
 * 后端会把同一庭审的多条同步记录合并成一条日历事件（member_ids 记全部成员），
 * 勾选必须**全量**下发——只改首条 id 的话，下次合并口径（全部成员都完成才算
 * 完成）会把事件又显示回未完成。
 */
export function eventReminderIds(e: { id: number; member_ids?: number[] }): number[] {
  const ids = e.member_ids ?? []
  return ids.length > 0 ? ids : [e.id]
}

/* ------------------------------------------------------------------ 日历网格 */

export interface DayCell {
  /** dateKey；null 表示占位格（上/下月补白） */
  key: string | null
  day: number | null
  /** 是否当月 */
  inMonth: boolean
}

/**
 * 生成某月的周一起点日历网格。
 *
 * 行数按实际需要算（首行补白 + 当月天数，向上取整到整周），不固定 6 行：
 * 2026 年 12 个月里有 9 个月只需 5 行，固定 6 行等于大多数时间都多渲染
 * 一整行下月空白格。
 */
export function buildMonthGrid(year: number, month: number): DayCell[] {
  const first = new Date(year, month, 1)
  const lead = weekdayColumn(first)
  const daysInMonth = new Date(year, month + 1, 0).getDate()
  const rows = Math.ceil((lead + daysInMonth) / 7)
  const cells: DayCell[] = []
  // 上月补白
  const prevDays = new Date(year, month, 0).getDate()
  for (let i = lead - 1; i >= 0; i--) {
    cells.push({ key: dateKey(new Date(year, month - 1, prevDays - i)), day: prevDays - i, inMonth: false })
  }
  for (let d = 1; d <= daysInMonth; d++) {
    cells.push({ key: dateKey(new Date(year, month, d)), day: d, inMonth: true })
  }
  // 下月补白到整周（只补到最后一行结束，不再多补一行）
  let next = 1
  while (cells.length < rows * 7) {
    cells.push({ key: dateKey(new Date(year, month + 1, next)), day: next, inMonth: false })
    next += 1
  }
  return cells
}

/**
 * 日历「缩略模式」（月度议程）要展示的日子：**只保留当月有安排的那几天**，按日期升序。
 *
 * 为什么不在网格上做：宽屏下每格 min-h[clamp(132px,12vw,208px)]，2026-11 要 6 行
 * ≈1250px，而那个月 9 天有安排 / 42 个格子——79% 的像素在说「这天空着」。
 * 空日不出行，把「一行 = 一天」而不是「一行 = 一周」，高度才真正塌下来。
 *
 * 只认当月：网格首尾那几格是上/下月补白（`inMonth: false`），拿进本月议程会把
 * 别的月份的安排说成本月的。
 */
export function monthAgendaDays(
  year: number,
  month: number,
  eventsByDay: Record<string, readonly unknown[] | undefined>,
): string[] {
  const daysInMonth = new Date(year, month + 1, 0).getDate()
  const days: string[] = []
  for (let d = 1; d <= daysInMonth; d++) {
    const key = dateKey(new Date(year, month, d))
    if ((eventsByDay[key]?.length ?? 0) > 0) days.push(key)
  }
  return days
}
