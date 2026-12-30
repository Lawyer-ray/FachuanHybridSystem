import { createApiClient } from '@/lib/api'

/** 归档 / 用印远程接管端点（`/api/v1/oa-archive`；从 archive.ts 拆出保住 450 行红线） */
const oaArchiveApi = createApiClient({ prefix: '/api/v1/oa-archive' })

/** 与 archive.ts 的 ARCHIVE_LONG_ACTION_TIMEOUT_MS 同口径（无头启动 + 预填是几十秒级） */
const TAKEOVER_TIMEOUT_MS = 180_000
const DEFAULT_SITE = '金诚同达OA' // privacy-allow OA 对接名

/** 归档页（远程接管版）：后端无头填小结（不保存）→ 返回 session_id 给 BrowserTakeoverDialog 接管。 */
export async function startArchiveTakeover(
  contractId: number,
  input: { description?: string; siteName?: string } = {},
): Promise<{ session_id: string; status: string; url: string; contract_id?: number | null }> {
  return oaArchiveApi
    .post('archive-takeover', {
      json: {
        contract_id: contractId,
        description: input.description ?? '详见卷宗',
        site_name: input.siteName ?? DEFAULT_SITE,
      },
      timeout: TAKEOVER_TIMEOUT_MS,
    })
    .json<{ session_id: string; status: string; url: string; contract_id?: number | null }>()
}

/** 用印页（远程接管版）：后端无头搜案并预填所函表单（不保存）→ 返回 session_id 给 BrowserTakeoverDialog 接管。 */
export async function startStampTakeover(
  caseId: number,
  input: { siteName?: string } = {},
): Promise<{ session_id: string; status: string; url: string; case_id?: number | null }> {
  return oaArchiveApi
    .post('stamp-takeover', {
      json: { case_id: caseId, site_name: input.siteName ?? DEFAULT_SITE },
      timeout: TAKEOVER_TIMEOUT_MS,
    })
    .json<{ session_id: string; status: string; url: string; case_id?: number | null }>()
}
