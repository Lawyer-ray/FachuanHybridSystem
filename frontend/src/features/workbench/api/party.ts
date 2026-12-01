import type { ContractParty } from '../types'
import { clientApi, contractsApi } from './client'
import {
  createClient,
  ENTERPRISE_PROVIDERS,
  prefillCompany,
  searchCompanies,
  type ClientPrefill,
  type CompanyCandidate,
  type CompanyPrefillResult,
  type EnterpriseProvider,
} from './client-enterprise'

export { ENTERPRISE_PROVIDERS }
export type { ClientPrefill, CompanyCandidate, CompanyPrefillResult, EnterpriseProvider }

/**
 * 合同当事人（`/contracts/{id}/parties`）：**独立资源，改一次生效一次**。
 *
 * ═══ 为什么不能随 PUT `/contracts/{id}` 一起改 ═══
 * `ContractUpdate` schema 上确实有一个 `parties` 键，但服务层是把 payload 里的键
 * `setattr` 到 Contract 实例上（`services/contract/mutation/service.py` 的
 * `updatable_fields` 循环），而 `Contract` 没有 `parties` 列 —— 这个键既不落库也不
 * 报错，是**静默丢弃**。真正生效的只有下面这两个端点：
 *
 * - `POST .../parties` 是 **幂等 upsert**（客户已挂过就只改 role），所以「改身份」
 *   也走它，不需要单独的 PATCH；
 * - `DELETE .../parties/{client_id}` 按客户摘除。
 *
 * 两个端点都要合同访问权限（`aensure_access`），失败时后端返回 403/404。
 */

/** 客户库检索命中一条（后端 `PartyListOut`：精简字段，不携带证件档案） */
export interface PartyClientHit {
  id: number
  name: string
  phone?: string | null
  is_our_client?: boolean
}

/**
 * 按关键字检索当事人（`/client/parties/search`）。
 *
 * **不传 `is_our_client`**：添加当事人时我方/对方两侧都要能搜到，先按侧过滤等于
 * 让律师先猜身份。空词直接返回空（服务端同样兜底，不在这里白打一次请求）。
 */
export async function searchPartyClients(keyword: string, signal?: AbortSignal): Promise<PartyClientHit[]> {
  const kw = keyword.trim()
  if (!kw) return []
  return clientApi.get('parties/search', { searchParams: { keyword: kw }, signal }).json<PartyClientHit[]>()
}

/** 挂当事人（已挂过 = 改身份）；`role` 是后端 `PartyRole` 代码，不是中文标签 */
export async function addContractParty(
  contractId: number,
  clientId: number,
  role: string,
): Promise<ContractParty> {
  return contractsApi
    .post(`contracts/${contractId}/parties`, { json: { client_id: clientId, role } })
    .json<ContractParty>()
}

/** 摘当事人（只解除关联，客户档案本身不动） */
export async function removeContractParty(contractId: number, clientId: number): Promise<void> {
  await contractsApi.delete(`contracts/${contractId}/parties/${clientId}`)
}

/**
 * 企业信息查询（`/client/clients/enterprise/search`，后端接天眼查 / 企查查 MCP）。
 *
 * 为什么必须提供这条路：法人客户建档时后端**强制要法定代表人**
 * （`client_mutation_service`：法人客户必须填写法定代表人），光凭名字建不出来。
 * 查企业拿到统一社会信用代码 / 法人 / 地址后再建档，才是一个能用的客户档案。
 * 内部直通 Django admin 那个「企业信息预填」用的同一套服务。
 */
export function searchPartyCompanies(
  keyword: string,
  provider: string,
  signal?: AbortSignal,
): Promise<CompanyCandidate[]> {
  const kw = keyword.trim()
  if (!kw) return Promise.resolve([])
  // 一次只查一个数据源（`provider` 必传）：两家收录范围不同，混着查对不上档案
  return searchCompanies(kw, { provider, signal })
}

/** 选中企业后的预填（含 `existing_client`：同信用代码已在库里就不重复建档） */
export function prefillPartyCompany(
  companyId: string,
  provider: string,
  signal?: AbortSignal,
): Promise<CompanyPrefillResult> {
  return prefillCompany(companyId, { provider, signal })
}

/**
 * 客户库里没有此人时的现场建档（`POST /client/clients`）。
 *
 * 两个必须由调用方守住的规矩：
 * - `is_our_client` 决定后端 `ContractParty.save()` 会不会把「委托人」自动校正成
 *   「对方当事人」，所以只能由身份推出，不能一律传 true；
 * - `clientType: 'legal'` **必须**带 `legalRepresentative`，否则后端直接 400
 *   「法人客户必须填写法定代表人」——所以调用方要么先走查企业预填，要么让人手填。
 */
export function createPartyClient(input: {
  name: string
  clientType: 'natural' | 'legal' | 'non_legal_org'
  isOurClient: boolean
  legalRepresentative?: string
  legalRepresentativeIdNumber?: string
  idNumber?: string | null
  address?: string
  phone?: string
}): Promise<{ id: number; name: string }> {
  return createClient({
    name: input.name.trim(),
    client_type: input.clientType,
    is_our_client: input.isOurClient,
    legal_representative: input.legalRepresentative?.trim() ?? '',
    legal_representative_id_number: input.legalRepresentativeIdNumber?.trim() ?? '',
    ...(input.idNumber ? { id_number: input.idNumber } : {}),
    ...(input.address ? { address: input.address } : {}),
    ...(input.phone ? { phone: input.phone } : {}),
  })
}
