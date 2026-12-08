import { contractsApi } from './client'

/**
 * 合同 ↔ 律所 OA 案件的对接（admin「查询ID / 从OA同步」的 REST 版）。
 *
 * ═══ 为什么需要 ═══
 * 现实里的顺序不由系统定：律师常常**先在 OA 立好案**（行政在 OA 建卷），再回本系统补数据。
 * 所以「合同上没有 OA 案号」≠「还没立案」，只是没同步。没有这套接口时，界面只能写
 * 「未建卷」，律师在自己系统里反而无路可走。
 *
 * 端点挂在 `/api/v1/contracts/oa/*`（`apps/contracts/api/oa_link_api.py`）。
 * 三个动作：查 GUID（只读）→ 预览回填数据（只读）→ 写回合同（唯一写库）。
 */

/** OA 案件详情整形成的「新建合同回填数据」（字段可能为 null/空，前端据此跳过） */
export interface OaPreviewPayload {
  guid: string
  detail_url: string
  case_number: string
  name: string
  case_type: string | null
  start_date: string | null
  case_stage: string
  representation_stages: string[]
  client_side: string
  responsible_lawyer: string
  fee_mode: string | null
  /**
   * **字符串偏多**（不是数字）：后端 `oa_project_sync_service._normalize_amount` 回的是
   * `"20000.00"`。按 number 声明会让人直接参与算术，线上静默算错，所以这里两种都收。
   */
  fixed_amount: number | string | null
  fee_currency: string
  custom_terms: string
  /** 我方委托人（已解析到本地 Client；`client_id` 为 null 表示本地还没有这个客户） */
  clients: OaParty[]
  /** 对方当事人 */
  opponents: OaParty[]
  co_parties: OaParty[]
  third_parties: OaParty[]
  /** 当前律师有没有 `client.add_client` 权限（决定预览时能不能顺手建客户） */
  auto_create_allowed: boolean
}

export interface OaParty {
  name: string
  client_id: number | null
  client_name: string
  created: boolean
  customer_type?: string
  id_number?: string
  phone?: string
  address?: string
  legal_representative?: string
}

/** 按律所 OA 案号查案件 GUID（0 个 = OA 里没有；多个 = 要人挑） */
export async function lookupOaGuids(caseNo: string): Promise<string[]> {
  const r = await contractsApi
    .post('oa/lookup', { json: { case_no: caseNo } })
    .json<{ guids?: string[] }>()
  return r.guids ?? []
}

/** 按 GUID 拉 OA 案件详情，返回新建合同的回填数据（不写库） */
export async function previewOaProject(guid: string): Promise<OaPreviewPayload> {
  const r = await contractsApi.post('oa/preview', { json: { guid } }).json<{ data?: OaPreviewPayload }>()
  if (!r.data) throw new Error('OA 没有返回案件详情')
  return r.data
}

export interface OaLinkResult {
  matched: number
  guids: string[]
  case_number?: string
  url?: string
  guid?: string
}

/**
 * 把 OA 里已经建好的卷同步到合同上（案号 / 详情链接 / 律所ID）。
 *
 * - `caseNo` 为空 → 后端用合同上已有的案号；
 * - **多命中后端不猜**：`matched > 1` 时只回候选，前端让律师选一个，
 *   再把选中的 `guid` 传回来（走同一条权限路径，不再按案号重新猜一次）。
 */
export async function linkContractToOa(
  contractId: number,
  input: { caseNo?: string; guid?: string } = {},
): Promise<OaLinkResult> {
  return contractsApi
    .post(`${contractId}/oa/link`, { json: { case_no: input.caseNo ?? '', guid: input.guid ?? '' } })
    .json<OaLinkResult>()
}
