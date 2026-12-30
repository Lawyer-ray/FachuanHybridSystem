/**
 * 快递查询（EMS / 顺丰）REST API 客户端（小工具页）。
 *
 * 对接后端 `apps/express_query/api.py`（前缀 `/api/v1/express-query`）：
 * - `GET  tasks` → `ExpressTask[]`（管理员全量，其余仅本人）
 * - `GET  sessions` → `ExpressSessionStatus[]`（当前用户顺丰/EMS 登录态）
 * - `POST login-takeover` `{ carrier_type }` → `{ session_id, url, carrier_type }`
 *   （启动无头扫码登录接管，前端用它打开 BrowserTakeoverDialog）
 * - `POST tasks` `{ carrier_type, tracking_number, title? }` → `ExpressTask`
 *   （未登录时后端 400 `EXPRESS_LOGIN_REQUIRED`，可读文案「请先扫码登录顺丰/EMS」）
 */

import { createApiClient } from '@/lib/api'

export const expressQueryApi = createApiClient({ prefix: '/api/v1/express-query' })

export type ExpressCarrier = 'sf' | 'ems'

/** 快递查询任务摘要（与后端 `ExpressQueryTaskOut` 字段一致） */
export interface ExpressTask {
  id: number
  task_id: number | null
  title: string
  status: string
  carrier_type: string
  tracking_number: string
  result_pdf: string | null
  /** 受保护媒体 URL（`/media/...`，由 media_acl 鉴权）；无结果时为 null */
  result_url: string | null
  error_message: string
  created_at: string | null
  updated_at: string | null
}

/** 承运商登录态摘要（与后端 `ExpressSessionOut` 字段一致） */
export interface ExpressSessionStatus {
  carrier_type: string
  status: string
  status_display: string
  has_storage_state: boolean
  last_login_at: string | null
}

/** 远程接管启动结果（对应后端 `ExpressLoginTakeoverOut`） */
export interface ExpressLoginTakeover {
  session_id: string
  url: string
  carrier_type: string
}

/** 当前用户全部可见快递查询任务（最新在前） */
export function listExpressTasks(): Promise<ExpressTask[]> {
  return expressQueryApi.get('tasks').json<ExpressTask[]>()
}

/** 当前用户在顺丰/EMS 的登录态摘要（固定两项） */
export function listExpressSessions(): Promise<ExpressSessionStatus[]> {
  return expressQueryApi.get('sessions').json<ExpressSessionStatus[]>()
}

/** 启动无头扫码登录接管（前端打开 BrowserTakeoverDialog 接该 sessionId） */
export function startExpressLoginTakeover(carrier: ExpressCarrier): Promise<ExpressLoginTakeover> {
  return expressQueryApi
    .post('login-takeover', { json: { carrier_type: carrier }, timeout: 60_000 })
    .json<ExpressLoginTakeover>()
}

/** 手动输入运单号建查询任务（要求该承运商已扫码登录） */
export function createExpressTask(carrier: ExpressCarrier, trackingNumber: string, title = ''): Promise<ExpressTask> {
  return expressQueryApi
    .post('tasks', { json: { carrier_type: carrier, tracking_number: trackingNumber, title } })
    .json<ExpressTask>()
}
