/**
 * 当事人库（features/party）唯一的数据出口。
 *
 * 全站只允许这里拼 `/api/v1/client` 的路径：此前同一件事散在 4 处
 * （`workbench/api/party.ts`、`workbench/api/project-name.ts`、
 * `material-prep/api/client.ts` 两个函数），改成一处才不会再漂。
 */

import { createApiClient } from '@/lib/api'

import type {
  PartyDetail,
  PartyHistoryPage,
  PartyListFilter,
  PartyListPage,
  PartyRelations,
  PartyWriteInput,
} from './types'

/** 前缀是单数 `client`、路径段是复数 `clients` —— 后端 router 就这么挂的，不是笔误 */
export const clientApi = createApiClient({ prefix: '/api/v1/client' })

/** 列表筛选 → 查询参数。空值一律不下发，让后端走默认，避免 `?side=all` 这种噪音 */
export function toQuery(filter: PartyListFilter): Record<string, string> {
  const q: Record<string, string> = {
    page: String(filter.page),
    page_size: '20',
  }
  if (filter.keyword.trim()) q.keyword = filter.keyword.trim()
  if (filter.side !== 'all') q.side = filter.side
  if (filter.clientType !== 'all') q.client_type = filter.clientType
  if (filter.hasCases) q.has_cases = 'true'
  if (filter.onlyDuplicates) q.duplicates = 'true'
  if (filter.includeArchived) q.include_archived = 'true'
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

/** 变更历史（SimpleHistory 字段级 diff） */
export function getPartyHistory(id: number, page = 1, signal?: AbortSignal): Promise<PartyHistoryPage> {
  return clientApi
    .get(`clients/${id}/history`, { searchParams: { page: String(page), page_size: '20' }, signal })
    .json<PartyHistoryPage>()
}

/** 停用（后端字段仍叫 archive）：不参与默认列表与检索；已挂的项目、子项目不受影响 */
export function archiveParty(id: number): Promise<void> {
  return clientApi.post(`clients/${id}/archive`).json<void>()
}

export function unarchiveParty(id: number): Promise<void> {
  return clientApi.delete(`clients/${id}/archive`).json<void>()
}

/** 证件号校验（纯计算，不落库）：身份证 / 统一社会信用代码 */
export function validateIdNumber(idNumber: string): Promise<{ valid: boolean; message: string }> {
  return clientApi
    .post('clients/validate-id-card', { json: { id_number: idNumber } })
    .json<{ valid: boolean; message: string }>()
}
