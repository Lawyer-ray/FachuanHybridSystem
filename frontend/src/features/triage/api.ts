import { createApiClient } from '@/lib/api'
import { withDownloadTicket } from '@/lib/download-ticket'
import type {
  TriageBucket,
  TriageDecidePayload,
  TriageExpressTrackResponse,
  TriageJob,
  TriageJobListResponse,
} from './types'

/** 后端路由挂载在 `/api/v1/inbox`（`triage_api` 挂在 `/triage` 子路由下）。 */
const inboxClient = createApiClient({ prefix: '/api/v1/inbox' })

export const TRIAGE_JOBS_KEY = ['triage-jobs'] as const

export async function listTriageJobs(bucket: TriageBucket = 'all', limit = 30): Promise<TriageJobListResponse> {
  return inboxClient
    .get('triage/jobs', {
      searchParams: { bucket, limit: String(limit) },
    })
    .json<TriageJobListResponse>()
}

export async function decideTriageJob(jobId: number, payload: TriageDecidePayload): Promise<TriageJob> {
  return inboxClient.post(`triage/jobs/${jobId}/decide`, { json: payload }).json<TriageJob>()
}

export async function triggerTriageExpressTrack(
  jobId: number,
  payload: { tracking_no?: string; carrier?: string } = {},
): Promise<TriageExpressTrackResponse> {
  return inboxClient
    .post(`triage/jobs/${jobId}/track-express`, { json: payload })
    .json<TriageExpressTrackResponse>()
}

export async function fetchTriagePageBlob(
  messageId: number,
  partIndex: number,
  page: number,
  width: number,
): Promise<Blob> {
  return inboxClient
    .get(`messages/${messageId}/attachments/${partIndex}/thumbnail`, {
      searchParams: {
        page: String(Math.max(1, page)),
        width: String(width),
      },
    })
    .blob()
}

export async function openTriagePdfPreview(messageId: number, partIndex: number): Promise<void> {
  const url = await withDownloadTicket(`/api/v1/inbox/messages/${messageId}/attachments/${partIndex}/preview`)
  window.open(url, '_blank', 'noopener,noreferrer')
}
