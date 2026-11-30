import { clientApi } from './client'

/**
 * 当事人建档与「查企业」预填（`/api/v1/client/*`）。
 *
 * ═══ 为什么单独一层 ═══
 * 前端此前只有 admin 里的 Alpine 脚本调这两个端点（`client/static/client/enterprise_prefill_app.js`），
 * REST 侧没有 TS 封装。新建项目的当事人 chip 要能「输入单位名 → 查企业 → 一键建档」，
 * 走的就是同一套后端能力：`/clients/enterprise/search` + `/clients/enterprise/prefill`
 * + `POST /clients`。三个端点都在 client 域（前缀单数 `client`、路径段复数 `clients`，
 * 与 `api/client.ts` 的既有实例一致）。
 *
 * ═══ 两个必须由调用方守住的规矩 ═══
 * 1. **候选必须人工点选**：同名不同分公司极常见（「某某公司」vs「…第一分公司」），
 *    自动取第一条等于替律师认错了主体。
 * 2. **`existing_client` 不是错误**：命中同一信用代码说明库里有这条档案，此时应当
 *    「直接关联」而不是再建一条——`id_number` 是唯一键，重复建会 400。
 */

/** 企业搜索候选（后端 `EnterpriseCompanyCandidateOut`） */
export interface CompanyCandidate {
  company_id: string
  company_name: string
  legal_person: string
  status: string
  establish_date: string
  registered_capital: string
  phone: string
}

/** 预填到 Client 的字段（后端 `EnterpriseClientPrefillDataOut`） */
export interface ClientPrefill {
  client_type: string
  name: string
  id_number: string
  legal_representative: string
  address: string
  phone: string
}

export interface CompanyPrefillResult {
  provider: string
  prefill: ClientPrefill
  existing_client: { id: number; name: string } | null
}

/** 建客户的最小载荷（后端 `ClientIn`；`client_type` 必填，`id_number` 可为 null） */
export interface CreateClientInput {
  name: string
  client_type: 'natural' | 'legal' | 'non_legal_org'
  is_our_client: boolean
  phone?: string
  address?: string
  id_number?: string | null
  legal_representative?: string
}

/** 按关键词搜企业（后端返回 `items`，这里只取数组，调用方自己截断） */
export async function searchCompanies(keyword: string, signal?: AbortSignal): Promise<CompanyCandidate[]> {
  const kw = keyword.trim()
  if (!kw) return []
  const res = await clientApi
    .get('clients/enterprise/search', { searchParams: { keyword: kw, limit: '8' }, signal })
    .json<{ items?: CompanyCandidate[] }>()
  return res.items ?? []
}

/** 按 company_id 拉企业详情并映射成 Client 预填字段 */
export function prefillCompany(companyId: string, signal?: AbortSignal): Promise<CompanyPrefillResult> {
  return clientApi
    .get('clients/enterprise/prefill', { searchParams: { company_id: companyId }, signal })
    .json<CompanyPrefillResult>()
}

/** 建客户档案（成功返回 id，用于随后挂到项目当事人上） */
export function createClient(input: CreateClientInput): Promise<{ id: number; name: string }> {
  return clientApi.post('clients', { json: input }).json<{ id: number; name: string }>()
}
