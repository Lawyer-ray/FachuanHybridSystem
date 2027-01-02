export type TriageBucket = 'all' | 'waiting_human' | 'outbound' | 'stamped' | 'inbound'

export type TriageAction = 'hybrid' | 'raw' | 'outbound' | 'stamped' | 'filing' | 'ignore'

export interface TriageReason {
  text: string
  warn?: boolean
}

export interface TriageSampledPage {
  page: number
  label: string
  highlight_box?: Record<string, unknown> | null
}

export interface TriageFollowUp {
  id: number
  kind: string
  status: string
  payload: Record<string, unknown>
  next_run_at: string | null
}

export interface TriageJob {
  id: number
  inbox_message_id: number
  part_index: number
  filename: string
  page_count: number
  intent: string
  bucket: string
  status: string
  confidence: number
  is_conflict: boolean
  conflict_flags: string[]
  reason: string
  reasons: TriageReason[]
  target_kind: string
  case_id: number | null
  contract_id: number | null
  target_name: string
  candidates: Array<Record<string, unknown>>
  folder_path: string
  dest_paths: string[]
  files: string[]
  sampled_pages: TriageSampledPage[]
  tracking_no: string
  carrier: string
  follow_ups: TriageFollowUp[]
  received_label: string
  created_at: string
}

export interface TriageCounts {
  all: number
  waiting_human: number
  outbound: number
  stamped: number
  inbound: number
  tracking_active: number
}

export interface TriageJobListResponse {
  items: TriageJob[]
  counts: TriageCounts
}

export interface TriageDecidePayload {
  action: TriageAction
  case_id?: number | null
  contract_id?: number | null
  tracking_no?: string
  carrier?: string
}

export interface TriageExpressTrackResponse {
  ok: boolean
  express_task_id: number
  carrier: string
  tracking_no: string
}
