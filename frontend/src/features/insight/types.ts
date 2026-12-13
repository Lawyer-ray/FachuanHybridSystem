/** 办案洞察（insight）前端类型定义，与后端 /api/v1/insight/* 契约严格对齐。 */

export type ClientEventKind = 'nav' | 'focus' | 'dwell'

export interface ClientActivityEventInput {
  kind: ClientEventKind
  tab_id: string
  route: string
  action: string
  target_type?: string
  target_id?: number | null
  case_id?: number | null
  contract_id?: number | null
  dwell_ms?: number | null
  is_typing?: boolean
  summary?: Record<string, string | number | boolean>
}

export interface ActivityEventItem {
  seq: number
  source: 'server_api' | 'frontend' | 'extension'
  kind: 'api_read' | 'api_write' | 'api_error' | 'nav' | 'focus' | 'dwell'
  tab_id: string
  route: string
  method: string
  action: string
  target_type: string
  target_id: number | null
  case_id: number | null
  contract_id: number | null
  status_code: number | null
  dwell_ms: number | null
  is_typing: boolean
  summary: Record<string, unknown>
  created_at: string
}

export interface ActivityEventListResponse {
  items: ActivityEventItem[]
  count: number
}

export interface ActivitySummaryResponse {
  window_hours: number
  total: number
  by_source: Record<string, number>
  by_kind: Record<string, number>
  active_case_ids: number[]
}
