/**
 * 首页 · 今日工作台的后端对接出口。
 *
 * 全部路径已按 frontend/CLAUDE.md「对接后端接口纪律」核对过后端 OpenAPI
 * （http://127.0.0.1:8002/api/v1/openapi.json）与真实返回：
 *   - 日历视图        = GET  /reminders/calendar     （合并/统计都在后端算好）
 *   - 快速记一笔解析 = POST /reminders/parse       （仅能识别"绝对日期"文本）
 *   - 新建安排       = POST /reminders/create
 *   - 删除安排       = POST /reminders/delete     （批量；仅创建人 / 管理员，按事件 can_delete 显隐）
 *   - 待处理流入     = GET  /inbox/messages        （收件箱，按收到时间倒序）
 *
 * 按资源拆为 reminders / inbox / pending-sync 子模块，本文件只做 barrel re-export，
 * 消费方继续 `from '../api'` / `from '../../api'` 不变。
 *
 * 工具卡端点（法院短信 / 要素式转换 / DOC 转 DOCX / 文档解析）已迁到
 * `features/tools/api`（工具卡与首页解耦，不能再钉进首页 chunk）。
 */

export { remindersApi, fetchCalendarMonth, setRemindersCompleted, deleteReminders, calendarKeys, REMINDER_TYPES_KEY, searchTargetOptions, listReminderTypes, parseReminder, createReminder, updateReminder } from './reminders'
export type { CalendarEvent, CalendarStats, CalendarMonth, TargetType, TargetOption, ReminderTypeOption, ParsedReminder, CreateReminderIn, UpdateReminderIn } from './reminders'

export { inboxApi, listInbox, HOME_INBOX_KEY } from './inbox'
export type { InboxMessageOut } from './inbox'

export { pendingSyncApi, syncPendingIntakes } from './pending-sync'
export type { PendingSyncResult } from './pending-sync'
