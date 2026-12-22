import { createApiClient, UPLOAD_TIMEOUT_MS } from '@/lib/api'
import type { components } from '@/types/api-schema'

import { PACK_SOURCE_TYPES } from '../constants'
import type {
  AssignInfo,
  DraftState,
  InboxMessage,
  InboxMessageDetail,
  PackStatus,
} from '../types'

/**
 * 材料预处理对接的是后端收件箱（/api/v1/inbox）。
 * 每次上传（可多文件）会生成一条 manual_upload 来源的消息，即一个「材料包」。
 */
export const inboxApi = createApiClient({ prefix: '/api/v1/inbox' })

/** 材料包列表每页条数：与收件箱同口径，满页才继续按游标取下一页。 */
export const PACK_PAGE_SIZE = 50

/** 固定材料包来源（manual_upload + client_upload）的三态角标计数。 */
export interface PackCounts {
  total: number
  todo: number
  done: number
  filed: number
}

export async function listMaterialPacks(
  params: { status: PackStatus; cursor?: string; limit?: number },
  signal?: AbortSignal,
): Promise<InboxMessage[]> {
  const searchParams: Record<string, string> = {
    source_type: PACK_SOURCE_TYPES,
    has_attachments: 'true',
    pack_status: params.status,
    limit: String(params.limit ?? PACK_PAGE_SIZE),
  }
  if (params.cursor) searchParams.cursor = params.cursor
  return inboxApi.get('messages', { searchParams, signal }).json<InboxMessage[]>()
}

/** GET /inbox/pack-counts —— 材料包三态计数（页签角标用，不从分页列表推导）。 */
export async function listPackCounts(signal?: AbortSignal): Promise<PackCounts> {
  return inboxApi.get('pack-counts', { signal }).json<PackCounts>()
}

export async function getPackDetail(id: number): Promise<InboxMessageDetail> {
  return inboxApi.get(`messages/${id}`).json<InboxMessageDetail>()
}

/** 删除材料包（收件箱消息）：后端先清理附件物理文件，再删 DB 记录。
 *  响应为生成物 MessageAckOut（{ok, message_id}） */
export async function deletePack(id: number): Promise<components['schemas']['MessageAckOut']> {
  return inboxApi.delete(`messages/${id}`).json()
}

/** 重命名材料包标题（收件箱消息 subject）。
 *  响应为生成物 MessageRenameOut（{ok, message_id, subject}） */
export async function renamePack(
  id: number,
  subject: string,
): Promise<components['schemas']['MessageRenameOut']> {
  return inboxApi.put(`messages/${id}`, { json: { subject } }).json()
}

function toFormData(files: File[], subject?: string): FormData {
  const fd = new FormData()
  if (subject) fd.append('subject', subject)
  for (const f of files) fd.append('files', f, f.name)
  return fd
}

export async function uploadPack(files: File[], subject?: string): Promise<InboxMessageDetail> {
  return inboxApi
    .post('messages/upload', {
      body: toFormData(files, subject),
      timeout: UPLOAD_TIMEOUT_MS,
    })
    .json<InboxMessageDetail>()
}

/** 阅读器内追加材料：往现有材料包再收一批文件，返回更新后的详情 */
export async function appendPackFiles(id: number, files: File[]): Promise<InboxMessageDetail> {
  return inboxApi
    .post(`messages/${id}/attachments`, {
      body: toFormData(files),
      timeout: UPLOAD_TIMEOUT_MS,
    })
    .json<InboxMessageDetail>()
}

/** 只打标（status / assign）时的最小 PATCH 载荷。 */
export type PackStatusPatch = Pick<DraftState, 'status' | 'assign'>

/** 保存拆分草稿（整份 DraftState） */
export async function saveDraft(id: number, draft: DraftState): Promise<void> {
  // 整份草稿（含 pageQualityByMi）原样回写；pageQualityByMi 要持久化，
  // 否则刷新一次提示就没了（见 types.ts 注释）。
  await inboxApi.put(`messages/${id}/draft`, { json: { draft: draft } }).json()
}

/** 只打标材料包状态（不接归档 / 归案），保留已有 draft_state 的拆分内容。
 *
 * 曾经的实现是「先 GET 详情拿 draft_state、拼接后整份 PUT 回 /draft」的读-改-写：
 *   GET 与 PUT 之间若落了别的草稿（阅读器防抖保存、另一 tab），本次 PUT 会拿旧
 *   快照把新草稿整份覆盖，打标报成功但拆分结果静默丢失。故改由后端在锁内合并
 *   status / assign（PATCH 只改这两个字段），前端不再经手整份草稿。 */
export async function setPackStatusRemote(
  id: number,
  status: PackStatus,
  assign?: AssignInfo,
): Promise<void> {
  const body: PackStatusPatch = assign ? { status, assign } : { status }
  await inboxApi.patch(`messages/${id}/draft`, { json: body }).json()
}
