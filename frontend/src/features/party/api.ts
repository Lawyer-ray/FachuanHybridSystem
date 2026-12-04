/**
 * 当事人库（features/party）唯一的数据出口。
 *
 * 全站只允许这里拼 `/api/v1/client` 的路径：此前同一件事散在 4 处
 * （`workbench/api/party.ts`、`workbench/api/project-name.ts`、
 * `material-prep/api/client.ts` 两个函数），改成一处才不会再漂。
 */

import { createApiClient } from '@/lib/api'

import type {
  CoParty,
  IdentityUploadResult,
  MergeIdCardResult,
  PartyDetail,
  PartyHistoryPage,
  PartyListFilter,
  PartyListPage,
  PartyRelations,
  PartyWriteInput,
  PropertyClue,
  PropertyClueAttachment,
  PropertyClueInput,
} from './types'

/** 前缀是单数 `client`、路径段是复数 `clients` —— 后端 router 就这么挂的，不是笔误 */
export const clientApi = createApiClient({ prefix: '/api/v1/client' })

/** 列表筛选 → 查询参数。空值一律不下发，让后端走默认，避免 `?side=all` 这种噪音 */
export function toQuery(filter: PartyListFilter): Record<string, string> {
  const q: Record<string, string> = {
    page: String(filter.page),
    page_size: String(filter.pageSize),
  }
  // `updated_desc` 是后端默认序（最近改过的在前），不写进请求，免得地址栏与请求各有一套默认
  if (filter.sort !== 'updated_desc') q.sort = filter.sort
  if (filter.keyword.trim()) q.keyword = filter.keyword.trim()
  if (filter.side !== 'all') q.side = filter.side
  if (filter.clientType !== 'all') q.client_type = filter.clientType
  if (filter.hasCases) q.has_cases = 'true'
  if (filter.onlyDuplicates) q.duplicates = 'true'
  return q
}

/** 库列表：服务端分页 + facets（与合同列表同口径） */
export function listParties(filter: PartyListFilter, signal?: AbortSignal): Promise<PartyListPage> {
  return clientApi.get('clients/paged', { searchParams: toQuery(filter), signal }).json<PartyListPage>()
}

/** 详情：一次拿全（含证件），360 页不再补第二枪 */
export function getParty(id: number, signal?: AbortSignal): Promise<PartyDetail> {
  return clientApi.get(`clients/${id}`, { signal }).json<PartyDetail>()
}

/** 改档：`exclude_unset` 语义在后端，所以只传要改的键 */
export function updateParty(id: number, input: Partial<PartyWriteInput>): Promise<PartyDetail> {
  return clientApi.put(`clients/${id}`, { json: input }).json<PartyDetail>()
}

/** 建档：`POST /clients`（业务页弹窗与库内新建共用） */
export function createParty(input: PartyWriteInput): Promise<PartyDetail> {
  return clientApi.post('clients', { json: input }).json<PartyDetail>()
}

/** 关联影响面：案件 / 合同 / 补充协议 / 企查任务 / 财产线索 5 类 + 可删性 */
export function getPartyRelations(id: number, signal?: AbortSignal): Promise<PartyRelations> {
  return clientApi.get(`clients/${id}/relations`, { signal }).json<PartyRelations>()
}

/**
 * 对手方：这位当事人参与过的项目里，站在对面的人（含同案次数与最近项目）。
 *
 * 单独一把端点而不是塞进 `relations`：对手方是聚合结果，多数访问用不上；
 * 让 360 首屏为它多等一次往返不划算，点开「对手方」tab 才发。
 */
export function listCoParties(
  clientId: number,
  signal?: AbortSignal,
): Promise<{ items: CoParty[] }> {
  return clientApi.get(`clients/${clientId}/co-parties`, { signal }).json<{ items: CoParty[] }>()
}

/** 变更历史（SimpleHistory 字段级 diff） */
export function getPartyHistory(id: number, page = 1, signal?: AbortSignal): Promise<PartyHistoryPage> {
  return clientApi
    .get(`clients/${id}/history`, { searchParams: { page: String(page), page_size: '20' }, signal })
    .json<PartyHistoryPage>()
}

export function validateIdNumber(idNumber: string): Promise<{ valid: boolean; message: string }> {
  return clientApi
    .post('clients/validate-id-card', { json: { id_number: idNumber } })
    .json<{ valid: boolean; message: string }>()
}

/* ═══════════════════════════════════════════════════════════════════
 * 证件档案（`/client/identity-docs/*`）
 *
 * 后端早就全通（上传、删、身份证正反面合一张 PDF、把合成件绑到档案），只是前端一直
 * 只把「识别」当表单预填用、从不上传文件——于是 360 的「证件」tab 永远是空的。
 * ═══════════════════════════════════════════════════════════════════ */

/** 给某位当事人上传一张证件（`doc_type` 走查询参数，后端签名如此） */
export async function uploadIdentityDoc(
  clientId: number,
  file: File,
  docType: string,
): Promise<IdentityUploadResult> {
  const form = new FormData()
  form.append('file', file, file.name || 'doc.jpg')
  return clientApi
    .post(`clients/${clientId}/identity-docs`, {
      body: form,
      searchParams: { doc_type: docType },
      // OCR 之外只是落盘，但大图 + 后端图像处理仍可能超过 ky 默认 10s
      timeout: 60_000,
      retry: 0,
    })
    .json<IdentityUploadResult>()
}

export async function deleteIdentityDoc(docId: number): Promise<void> {
  await clientApi.delete(`identity-docs/${docId}`)
}

/**
 * 身份证正反面合成一张 PDF。
 *
 * `detect` 为 true 时后端自己找卡片边缘（失败会回两张临时图 URL，让前端走手动四角）；
 * 为 false 走直连（图已裁好）。本项目前端没有裁剪器，先用自动检测。
 */
export async function mergeIdCardPdf(front: File, back: File, detect = true): Promise<MergeIdCardResult> {
  const form = new FormData()
  form.append('front_image', front, front.name || 'front.jpg')
  form.append('back_image', back, back.name || 'back.jpg')
  return clientApi
    .post(`identity-docs/${detect ? 'merge-id-card' : 'merge-id-card-direct'}`, {
      body: form,
      timeout: 120_000,
      retry: 0,
    })
    .json<MergeIdCardResult>()
}

/** 把合成好的 PDF 绑成这位当事人的证件记录（`pdf_path` 用合并接口回的相对路径） */
export async function bindMergedIdentityDoc(input: {
  client_id: number
  pdf_path: string
  doc_type?: string
}): Promise<IdentityUploadResult> {
  return clientApi
    .post('identity-docs/bind-merged', { json: { doc_type: 'id_card', ...input } })
    .json<IdentityUploadResult>()
}

/* ═══════════════════════════════════════════════════════════════════
 * 财产线索（`/client/clients/{id}/property-clues` + `/client/property-clues/*`）
 *
 * 后端 8 个端点全通（含附件与「内容模板」），前端此前只有一个只读 tab。
 * ═══════════════════════════════════════════════════════════════════ */

export function listPropertyClues(clientId: number, signal?: AbortSignal): Promise<PropertyClue[]> {
  return clientApi.get(`clients/${clientId}/property-clues`, { signal }).json<PropertyClue[]>()
}

export function createPropertyClue(clientId: number, input: PropertyClueInput): Promise<PropertyClue> {
  return clientApi.post(`clients/${clientId}/property-clues`, { json: input }).json<PropertyClue>()
}

export function updatePropertyClue(clueId: number, input: Partial<PropertyClueInput>): Promise<PropertyClue> {
  return clientApi.put(`property-clues/${clueId}`, { json: input }).json<PropertyClue>()
}

export async function deletePropertyClue(clueId: number): Promise<void> {
  await clientApi.delete(`property-clues/${clueId}`)
}

/** 该线索类型的「内容模板」：新建时先给个骨架，律师按格式填 */
export function getPropertyClueTemplate(clueType: string): Promise<{ template: string }> {
  return clientApi
    .get('property-clues/content-template', { searchParams: { clue_type: clueType } })
    .json<{ template: string }>()
}

export function uploadClueAttachment(clueId: number, file: File): Promise<PropertyClueAttachment> {
  const form = new FormData()
  form.append('file', file, file.name || 'attachment')
  return clientApi
    .post(`property-clues/${clueId}/attachments`, { body: form, timeout: 60_000, retry: 0 })
    .json<PropertyClueAttachment>()
}

export async function deleteClueAttachment(attachmentId: number): Promise<void> {
  await clientApi.delete(`property-clue-attachments/${attachmentId}`)
}

/* ═══════════════════════════════════════════════════════════════════
 * 给当事人发「补料上传链接」（`/inbox/upload-links`）
 *
 * 上传链接属于收件箱域（`UploadLink` 只存自由文本 `client_name`，还没有 client_id），
 * 所以这里另建一个 inbox 前缀的客户端：跨域深引 material-prep 的内部实现是仓库红线，
 * 而这条链路只有一个 POST。
 * ═══════════════════════════════════════════════════════════════════ */

const inboxApi = createApiClient({ prefix: '/api/v1/inbox' })

export interface CreatedUploadLink {
  id: number
  token: string
  title: string
  url?: string
  expires_at?: string | null
}

export async function createPartyUploadLink(input: {
  title: string
  client_name: string
  note?: string
  contract_id?: number | null
  expires_days?: number
}): Promise<CreatedUploadLink> {
  return inboxApi.post('upload-links', { json: input }).json<CreatedUploadLink>()
}
