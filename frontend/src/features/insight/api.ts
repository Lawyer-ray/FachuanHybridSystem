/**
 * 办案洞察（insight）API 客户端。
 * 后端挂载前缀：/api/v1/insight（见 backend/apiSystem/apiSystem/api.py）。
 */

import api from '@/lib/api'

import type {
  ActivityEventListResponse,
  ActivitySummaryResponse,
  ClientActivityEventInput,
} from './types'

/**
 * 批量上报前端焦点/路由/停留事件。
 * 上报失败一律静默吞掉（retry: 0），绝不干扰或弹窗打断办案主流程。
 */
export async function reportClientEvents(events: ClientActivityEventInput[]): Promise<number> {
  if (events.length === 0) return 0
  try {
    const res = await api
      .post('insight/events', {
        json: { events },
        retry: 0,
        timeout: 4_000,
      })
      .json<{ accepted: number }>()
    return res.accepted
  } catch {
    return 0
  }
}

export async function fetchInsightEvents(params?: {
  case_id?: number
  contract_id?: number
  source?: string
  limit?: number
  ascending?: boolean
}): Promise<ActivityEventListResponse> {
  const searchParams: Record<string, string | number | boolean> = {}
  if (params?.case_id != null) searchParams.case_id = params.case_id
  if (params?.contract_id != null) searchParams.contract_id = params.contract_id
  if (params?.source) searchParams.source = params.source
  if (params?.limit != null) searchParams.limit = params.limit
  if (params?.ascending != null) searchParams.ascending = params.ascending
  return api.get('insight/events', { searchParams }).json<ActivityEventListResponse>()
}

export async function fetchInsightSummary(hours = 24): Promise<ActivitySummaryResponse> {
  return api.get('insight/summary', { searchParams: { hours } }).json<ActivitySummaryResponse>()
}
