import { createApiClient } from '@/lib/api'

/**
 * 机器人汇报（`/api/v1/automation/reports`）：**所有**自动化机器人共用的一份「今日汇报」出口。
 *
 * ═══ 为什么是一条通用端点 ═══
 * 机器人无人值守：跑完了没人看见，挂了更没人看见。后端把每台机器的当天结果收敛成一条
 * AutomationReport（一天一台机器一条，见 `backend/apps/automation/models/automation_report.py`），
 * 首页只认这个形状——**新增机器人不需要改首页**，机器人侧自己写一条汇报即可。
 *
 * ═══ 类型为什么本地定义 ═══
 * 端点落地时 `types/api-schema.d.ts` 还没重生（那是生成物，不由前端手改）；这里按后端
 * 契约写一份最小形状。schema 重生后应改为引用生成类型，删掉这组接口。
 */

export const automationReportApi = createApiClient({ prefix: '/api/v1/automation' })

/** 调门：决定首页圆点配色与「人要不要看」的优先级（正常 / 待处理 / 失败） */
export type AutomationReportLevel = 'info' | 'attention' | 'error'

/**
 * 条目要做哪件事。缺省（以及 `page`）= 站内跳转；`download` = 下载直链；
 * `material` = 纯记录（材料名 + 落位，文件已在卷宗里，不可点）。
 *
 * 为什么需要这个字段而不是让前端猜 href 前缀：下载直链要先换一次性票据（JWT 存在
 * localStorage，裸链接必然 401，见 `lib/download-ticket`），与路由跳转是两条完全
 * 不同的路径。让后端显式声明意图，比嗅探 `/api/` 前缀可靠。
 * 老汇报没有这个键 → 按 `page` 处理，行为与改造前逐字一致。
 */
export type AutomationReportLinkKind = 'page' | 'download' | 'material'

/** 汇报里的可点条目（机器人自己给的标签 + 跳转/下载目标） */
export interface AutomationReportLink {
  label: string
  /** `page` 是站内路由；`download` 是下载直链（纯路径，前端换票后点下载） */
  href?: string
  /** 缺省 = `page`（兼容没有这个键的老汇报） */
  kind?: AutomationReportLinkKind
  /** 补充说明（如这份材料落进了案件目录的哪一层）。纯展示，不参与跳转 */
  hint?: string
  level?: string
}

/** 一台机器人在某一天的一条汇报 */
export interface AutomationReport {
  id: number
  /** 机器人标识（稳定，发布后不改）。前端要按机器特判时用它，别用可改的 source_label */
  kind: string
  /** 机器人显示名（可改，仅用于展示） */
  source_label: string
  level: AutomationReportLevel
  /** 归属日期 `YYYY-MM-DD`（后端按本地时区算，前端按日期串直接比今天/昨天） */
  report_date: string
  /** 一句话结论（后端已是中文，前端不再加工） */
  title: string
  counts: Record<string, number>
  /** 可点条目：有 href 时首页那一行点了才会跳页 */
  items: AutomationReportLink[]
  /** 当天累计运行次数（同一天多次手动触发会累加到同一条上） */
  run_count: number
  is_unread: boolean
  updated_at: string
}

export interface AutomationReportList {
  items: AutomationReport[]
  /** 未读条数。卡头「N 条未读」用它，不要在本地数 items 里的 is_unread（口径在后端） */
  unread: number
}

/** 已读回执的响应（`unread` 是回执之后的**最新**未读数） */
export interface AutomationAckResult {
  ok: boolean
  unread: number
}

/** 首页机器人汇报卡的 query key（点了「全部已读」后按它失效，让卡片自己重取） */
export const AUTOMATION_REPORTS_KEY = ['automation-reports'] as const

/** 读最近 `days` 天的汇报（后端已按 report_date 倒序、同一天内按调门排好，前端不重排） */
export async function fetchAutomationReports(days = 7): Promise<AutomationReportList> {
  return automationReportApi.get('reports', { searchParams: { days } }).json<AutomationReportList>()
}

/**
 * 把一条汇报标为已读。
 *
 * 调用方（点行的首页卡片）**不 await、失败静默**：已读回执只是顺带记一笔，
 * 它挂了不该把用户挡在跳转前面。
 */
export async function ackAutomationReport(id: number): Promise<AutomationAckResult> {
  return automationReportApi.post(`reports/${id}/ack`).json<AutomationAckResult>()
}

/** 删除单条汇报（首页行右键菜单）。删掉后下一次运行会重新写出来，所以不需要回收站 */
export async function deleteAutomationReport(id: number): Promise<AutomationAckResult> {
  return automationReportApi.delete(`reports/${id}`).json<AutomationAckResult>()
}

/** 一键全部已读（卡头的「全部已读」）。返回回执后的未读数，调用方据此重取列表 */
export async function ackAllAutomationReports(): Promise<AutomationAckResult> {
  return automationReportApi.post('reports/ack-all').json<AutomationAckResult>()
}
