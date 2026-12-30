import { createApiClient } from './api'

/**
 * 当事人建档与「查企业」预填（`/api/v1/client/*`）。
 *
 * ═══ 为什么放在 `lib/` 而不是某个 feature ═══
 * 「查企业」现在有两处入口：项目编辑页的当事人检索（`features/workbench`）与当事人库的
 * 建档弹窗（`features/party`）。端点、超时、数据源默认值各抄一份的下场已经领教过——
 * 同一个「新建当事人」在两个入口里做的事会慢慢不一样。这里只放**端点 + 类型 + 常量**，
 * 没有 React、没有 UI，谁都能引；面板 UI 在 `components/shared/CompanyLookupPanel.tsx`。
 *
 * ═══ 为什么单独一层 ═══
 * 前端此前只有 admin 里的 Alpine 脚本调这两个端点（`client/static/client/enterprise_prefill_app.js`），
 * REST 侧没有 TS 封装。前端要能「输入企业名 → 查企业 → 一键建档」，走的就是同一套后端
 * 能力：`/clients/enterprise/search` + `/clients/enterprise/prefill` + `POST /clients`。
 * 三个端点都在 client 域（前缀单数 `client`、路径段复数 `clients`）。
 *
 * ═══ 两个必须由调用方守住的规矩 ═══
 * 1. **候选必须人工点选**：同名不同分公司极常见（「某某公司」vs「…第一分公司」），
 *    自动取第一条等于替律师认错了主体。
 * 2. **`existing_client` 不是错误**：命中同一信用代码说明库里有这条档案，此时应当
 *    「直接关联」而不是再建一条——`id_number` 是唯一键，重复建会 400。
 */

/** 前缀是单数 `client`、路径段是复数 `clients` —— 后端 router 就这么挂的，不是笔误 */
const clientApi = createApiClient({ prefix: '/api/v1/client' })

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
  legal_representative_id_number?: string
}

/**
 * 企业数据源：后端 `enterprise_data` 支持两个 provider，**一次只查一个**
 * （`provider` 省略 = 后端默认的 天眼查）。界面必须让人自己选：两家收录范围不同，
 * 查到的是不同的企业档案。
 */
export const ENTERPRISE_PROVIDERS = [
  { value: 'qichacha', label: '企查查' },
  { value: 'tianyancha', label: '天眼查' },
] as const

export type EnterpriseProvider = (typeof ENTERPRISE_PROVIDERS)[number]['value']

/**
 * 不传 provider 时的默认值（**故意不是后端默认的 tianyancha**）。
 *
 * 历史成因已查清（2026-12-04）：当年记的「天眼查 MCP 端点返回 404、`TIANYANCHA_MCP_BASE_URL`
 * 待修」是**误判**——端点本身是好的（无鉴权直连返回 401），当时的真实故障是
 * `backend/.env` 的出网代理端口没人监听、而 MCP 客户端默认读进程代理（详见
 * `backend/apps/enterprise_data/services/clients/mcp_tool_client.py` 的 `_MCP_TRUST_ENV`
 * 与 `docs/harness/pitfalls.md` PIT-035）。两个 provider 当天均已实测可用。
 *
 * 默认仍留给企查查：换默认是产品口径（两家收录范围不同），不是故障遗留。
 * 真正生效的默认值在 `components/shared/CompanyLookupPanel.tsx` 的 `savedProvider()`，
 * 改默认请改那一处。
 */
export const DEFAULT_ENTERPRISE_PROVIDER: EnterpriseProvider = 'qichacha'

/**
 * 查企业与预填的超时上限（ky 默认 10s，比后端自己的 30s 还短——先放弃的是浏览器）。
 *
 * 后端 provider 单次超时是 30s（`apps/enterprise_data/services/types.py` 的
 * `DEFAULT_TIMEOUT_SECONDS`），这条链路又是 MCP 调企查查/天眼查，慢起来会贴到上限。
 * 前端若沿用 ky 默认 10s，请求会在后端还没开口时先失败，律师只拿到通用的「请求超时」，
 * 看不到后端给出的真实原因（key 无效、上游 502、无查询结果……）。
 * 45s = 后端 30s + 一次网络往返/排队的余量：让后端把话说完，再由前端判失败。
 *
 * 搜索与预填各留一个常量：两者耗时来源不同（搜索只有一次列表查询，预填要多拉详情
 * 再映射），将来只调其中一个时不会连带改另一个。
 */
const ENTERPRISE_SEARCH_TIMEOUT_MS = 45_000
const ENTERPRISE_PREFILL_TIMEOUT_MS = 45_000

/**
 * 按关键词搜企业（后端返回 `items`，这里只取数组，调用方自己截断）。
 *
 * `retry: 0`：ky 默认对 5xx 重试 2 次，而这条链路背后是 MCP 调企查查/天眼查
 * （单次超时 30s），一次失败重试三次就是 90 秒。服务不可用时应当**立刻**把原因
 * 告诉律师（界面上有「重试」或换数据源），再由人决定要不要再试。
 *
 * `timeout: ENTERPRISE_SEARCH_TIMEOUT_MS`：不设就退回 ky 默认 10s，比后端 30s
 * 还短，等于替后端提前放弃、把真实原因换成通用超时提示（见常量处注释）。
 */
export async function searchCompanies(
  keyword: string,
  opts: { provider?: string; signal?: AbortSignal } = {},
): Promise<CompanyCandidate[]> {
  const kw = keyword.trim()
  if (!kw) return []
  const provider = opts.provider ?? DEFAULT_ENTERPRISE_PROVIDER
  const res = await clientApi
    .get('clients/enterprise/search', {
      searchParams: { keyword: kw, limit: '8', provider },
      signal: opts.signal,
      retry: 0,
      timeout: ENTERPRISE_SEARCH_TIMEOUT_MS,
    })
    .json<{ items?: CompanyCandidate[] }>()
  return res.items ?? []
}

/**
 * 按 company_id 拉企业详情并映射成 Client 预填字段。
 *
 * `retry: 0` 与 `timeout: ENTERPRISE_PREFILL_TIMEOUT_MS` 的理由同 `searchCompanies`：
 * 不重试（不给 90 秒的静默等待）、不短于后端的 30s provider 超时（否则真实原因传不回来）。
 */
export function prefillCompany(
  companyId: string,
  opts: { provider?: string; signal?: AbortSignal } = {},
): Promise<CompanyPrefillResult> {
  return clientApi
    .get('clients/enterprise/prefill', {
      searchParams: { company_id: companyId, provider: opts.provider ?? DEFAULT_ENTERPRISE_PROVIDER },
      signal: opts.signal,
      retry: 0,
      timeout: ENTERPRISE_PREFILL_TIMEOUT_MS,
    })
    .json<CompanyPrefillResult>()
}

/** 批量补全请求里的单个当事人（后端 `EnterprisePartyEnrichPartyIn`） */
export interface EnrichPartyInput {
  name: string
  entity_type?: string
  client_type?: string
  credit_code?: string
}

/** 后端 `EnterprisePartyEnrichItemOut`：四条 outcome 路 */
export interface EnrichPartyItem {
  name: string
  entity_type: string
  outcome: string
  matched: boolean
  reason: string
  matched_existing: boolean
  match_kind: string
  client_id: number | null
  client_label: string
  existing: {
    client_type: string
    name: string
    id_number: string
    legal_representative: string
    address: string
    phone: string
  } | null
  provider: string
  company_id: string
  company_name: string
  credit_code: string
  address: string
  legal_representative: string
  enterprise_type: string
  status: string
  prefill: {
    client_type: string
    name: string
    id_number: string
    legal_representative: string
    address: string
    phone: string
  } | null
  candidates: { company_id: string; company_name: string; legal_person: string; status: string }[]
  source_indexes: number[]
}

export interface EnrichPartiesResult {
  provider: string
  items: EnrichPartyItem[]
  total: number
}

const ENRICH_PARTIES_TIMEOUT_MS = 60_000

/**
 * 多当事人预览阶段的一次性企业信息补全（只读不写库）。
 *
 * 库里已有 Client 命中直接 `matched_existing`（不调 provider）；未命中机构才查企业信息，
 * 仅精确名匹配 `enriched`；自然人 `natural_skipped`；provider 异常降级 `not_found`。
 * 后端单次最多 10 项，同名自动去重后用 `source_indexes` 回指原下标。
 * 超时 60s、`retry: 0`：一次失败不能让律师等三个 60 秒，也不阻塞预览。
 */
export function enrichParties(
  parties: EnrichPartyInput[],
  opts: { provider?: string; signal?: AbortSignal } = {},
): Promise<EnrichPartiesResult> {
  return clientApi
    .post('clients/enterprise/enrich-parties', {
      json: { parties, ...(opts.provider ? { provider: opts.provider } : {}) },
      signal: opts.signal,
      retry: 0,
      timeout: ENRICH_PARTIES_TIMEOUT_MS,
    })
    .json<EnrichPartiesResult>()
}

/** 建客户档案（成功返回 id，用于随后挂到项目当事人上） */
export function createClient(input: CreateClientInput): Promise<{ id: number; name: string }> {
  return clientApi.post('clients', { json: input }).json<{ id: number; name: string }>()
}
