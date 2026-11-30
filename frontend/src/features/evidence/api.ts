/**
 * 证据域后端对接（挂载前缀 `/api/v1/evidence`，见 backend/apps/evidence/README.md）。
 *
 * 客户端用 `createApiClient()` 的**默认 prefix**（`API_BASE_URL` = `/api/v1`，仍尊重
 * localStorage / Native 壳写入的 host 覆盖），所以下面所有路径都以 `evidence/` 开头；
 * 别改成 `prefix: '/evidence'`——那会把 `/api/v1` 整段覆盖掉（`createApiClient` 的
 * prefix 是覆盖语义，不是拼接）。
 *
 * 错误一律往外抛，由调用方 `mutateAsync(...).catch` 取 `errMessage` 后 toast——api 层
 * 吞异常会让「点了没反应」重新变成排查黑洞。
 */

import { createApiClient, UPLOAD_TIMEOUT_MS } from '@/lib/api'

import type {
  EvidenceAudit,
  EvidenceCaseLists,
  EvidenceItem,
  EvidenceItemDraft,
  EvidenceItemPatch,
  EvidenceListDetail,
} from './types'

const evidenceApi = createApiClient()

/** 某案件的全部证据清单（含每张清单的审计计数）。signal 供 react-query 取消 */
export async function listCaseEvidenceLists(caseId: number, signal?: AbortSignal): Promise<EvidenceCaseLists> {
  return evidenceApi.get(`evidence/cases/${caseId}/lists`, { signal }).json<EvidenceCaseLists>()
}

/** 单张清单 + 明细（明细按 order 升序）。signal 供 react-query 取消 */
export async function getEvidenceList(listId: number, signal?: AbortSignal): Promise<EvidenceListDetail> {
  return evidenceApi.get(`evidence/lists/${listId}`, { signal }).json<EvidenceListDetail>()
}

/** 现算一次该清单的审计（每次请求都重算，不读缓存） */
export async function auditEvidenceList(listId: number, signal?: AbortSignal): Promise<EvidenceAudit> {
  return evidenceApi.get(`evidence/lists/${listId}/audit`, { signal }).json<EvidenceAudit>()
}

/** 在清单末尾新建一条明细；后端回传落库后的整行（含分配的 order 与页码） */
export async function createEvidenceItem(listId: number, body: EvidenceItemDraft): Promise<EvidenceItem> {
  return evidenceApi.post(`evidence/lists/${listId}/items`, { json: body }).json<EvidenceItem>()
}

/** 局部更新一条明细；后端回传更新后的整行 */
export async function updateEvidenceItem(itemId: number, body: EvidenceItemPatch): Promise<EvidenceItem> {
  return evidenceApi.patch(`evidence/items/${itemId}`, { json: body }).json<EvidenceItem>()
}

/** 删除一条明细（后端同时重算后续页码，故调用方要失效整张清单） */
export async function deleteEvidenceItem(itemId: number): Promise<void> {
  await evidenceApi.delete(`evidence/items/${itemId}`)
}

/** 上传/替换一条明细的证据文件；后端回算页数与哈希，回传更新后的整行 */
export async function uploadEvidenceItemFile(itemId: number, file: File): Promise<EvidenceItem> {
  const body = new FormData()
  body.append('file', file)
  // ⚠️ FormData 走 `body:`，不是 `json:`——写成 json 会被 ky 序列化（结果是空 body
  // 或直接抛错）。超时用上传档：证据文件上限 50MB，默认 10s 会误杀。
  return evidenceApi
    .post(`evidence/items/${itemId}/file`, { body, timeout: UPLOAD_TIMEOUT_MS })
    .json<EvidenceItem>()
}
