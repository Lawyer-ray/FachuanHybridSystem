/**
 * 企业信用报告（GSXT）REST API 客户端（小工具页）。
 *
 * 对接后端 `apps/client/api/client_gsxt_api.py`（PR #1135 上线）：
 * - `POST clients/{clientId}/gsxt-report` → `{ task_id, status }`（要求 `client.change_client`，仅 legal 当事人）
 * - `GET  clients/{clientId}/gsxt-reports?limit=20` → `GsxtReportTask[]`（要求 `client.view_client`）
 * - `GET  gsxt-reports/{taskId}` → `GsxtReportTask`
 *
 * 前缀 `/api/v1/client`（单数 client、路径段复数 clients，同 `features/party/api.ts`）。
 */

import { createApiClient } from '@/lib/api'

export const clientGsxtApi = createApiClient({ prefix: '/api/v1/client' })

/** 任务摘要（与后端 `GsxtReportTaskOut` / `api-schema.d.ts` 字段一致） */
export interface GsxtReportTask {
  id: number
  status: string
  status_display: string
  created_at: string
  updated_at: string
  has_report: boolean
  /** 受保护媒体 URL（`/media/...`，由 media_acl 鉴权）；无报告时为 null */
  report_url: string | null
}

/** 提交结果（只回 task_id 与状态代码，不含凭证） */
export interface GsxtReportSubmit {
  task_id: number
  status: string
}

/** 提交企业信用报告获取任务（非阻塞，返回任务 id 与当前状态） */
export function submitGsxtReport(clientId: number): Promise<GsxtReportSubmit> {
  return clientGsxtApi
    .post(`clients/${clientId}/gsxt-report`)
    .json<GsxtReportSubmit>()
}

/** 远程接管启动结果（对应后端 `GsxtTakeoverSubmitOut`） */
export interface GsxtTakeoverSubmit {
  task_id: number
  session_id: string
  status: string
  url: string
}

/** 启动 GSXT 无头远程接管会话（弹窗内手滑验证码/点发送，后端跟着推进） */
export function startGsxtTakeover(clientId: number): Promise<GsxtTakeoverSubmit> {
  return clientGsxtApi
    .post(`clients/${clientId}/gsxt-takeover`, { timeout: 60_000 })
    .json<GsxtTakeoverSubmit>()
}

/** 查询当事人最近的企业信用报告任务（最新在前） */
export function listGsxtReports(clientId: number, limit = 20): Promise<GsxtReportTask[]> {
  return clientGsxtApi
    .get(`clients/${clientId}/gsxt-reports`, { searchParams: { limit: String(limit) } })
    .json<GsxtReportTask[]>()
}

/** 查询单个任务摘要（列表刷新/详情用） */
export function getGsxtReport(taskId: number): Promise<GsxtReportTask> {
  return clientGsxtApi.get(`gsxt-reports/${taskId}`).json<GsxtReportTask>()
}
