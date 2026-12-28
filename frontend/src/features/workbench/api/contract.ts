import type {
  CaseListItem,
  ContractListItem,
  ContractPageResponse,
  ContractUpdatePayload,
  LawyerListItem,
  ReminderOut,
} from '../types'
import { casesApi, contractsApi, organizationApi, remindersApi } from './client'

/** 分页拉取合同（服务端分页 + facets 全库计数；搜索/筛选随行，排序后端固定 id 倒序） */
export async function listContractsPage(opts: {
  page: number
  pageSize?: number
  status?: string
  cat?: string
  /** 诉讼/非诉分组（后端 case_group）：litigation = civil/criminal/administrative/labor/intl，nonlitigation = special/advisor */
  caseGroup?: 'litigation' | 'nonlitigation'
  fee?: string
  q?: string
  /** 是否要 facets 计数（默认 true）。翻页时传 false：facets 是全库口径，
   *  与页码无关，逐页重算是 4 次白扫全表。 */
  includeFacets?: boolean
}): Promise<ContractPageResponse> {
  return contractsApi
    .get('contracts', {
      searchParams: {
        slim: 'true',
        page: String(opts.page),
        page_size: String(opts.pageSize ?? 50),
        ...(opts.status ? { status: opts.status } : {}),
        ...(opts.cat ? { case_type: opts.cat } : {}),
        ...(opts.caseGroup ? { case_group: opts.caseGroup } : {}),
        ...(opts.fee ? { fee_mode: opts.fee } : {}),
        ...(opts.q ? { search: opts.q } : {}),
        ...(opts.includeFacets === false ? { include_facets: 'false' } : {}),
      },
    })
    .json<ContractPageResponse>()
}

export async function listCasesByContract(contractId: number): Promise<CaseListItem[]> {
  return casesApi
    .get('cases', { searchParams: { contract_id: String(contractId) } })
    .json<CaseListItem[]>()
}

/**
 * 单个案件详情：`GET /api/v1/cases/cases/{case_id}`（`CaseOut` 全量，含当事人 /
 * 指派律师 / 日志 / 案号 / 法院 / 联系人）。案件独立页 `/cases/:id` 的唯一数据源。
 */
export async function getCaseDetail(caseId: number): Promise<CaseListItem> {
  return casesApi.get('cases/' + caseId).json<CaseListItem>()
}

/**
 * 单份合同（详情页直达 /projects/:id 时列表缓存不一定在）。端点返回全量 ContractOut，
 * 本页消费口径与列表行一致（representation_stages 运行时为中文标签数组、id 必有），
 * 多出的 finalized_materials 不消费，按 ContractListItem 投影即可复用 buildDeals。
 */
export async function getContract(contractId: number): Promise<ContractListItem> {
  return contractsApi.get('contracts/' + contractId).json<ContractListItem>()
}

/**
 * 更新合同（项目编辑页）。
 *
 * 两个必须知道的口径（都是实测过的）：
 * - 请求体要包一层 `{ payload }`，裸字段直接 422；
 * - 后端 `exclude_unset`：**不传的键不动，传 null 是真的清空**（且若干列 not null，
 *   传 null 会 500）——所以调用方只能发脏字段，别把整份表单原样丢过来。
 * - 财务四字段（fee_mode/fixed_amount/risk_rate/custom_terms）只要出现在 payload
 *   里，就必须带 `confirm_finance=true`，否则 400「关键财务操作需二次确认」；
 *   即便带了，非管理员仍是 403。
 */
export async function updateContract(
  contractId: number,
  payload: ContractUpdatePayload,
  opts: { confirmFinance?: boolean } = {},
): Promise<ContractListItem> {
  return contractsApi
    .put('contracts/' + contractId, {
      searchParams: opts.confirmFinance ? { confirm_finance: 'true' } : {},
      json: { payload },
    })
    .json<ContractListItem>()
}

/**
 * 某案件的直挂提醒（开庭等 hearing 类提醒挂在案件上）。/reminders/list 的
 * contract_id / case_id 都是「直挂」口径且互斥，合同直挂随 ContractOut.reminders、
 * 日志级随 CaseOut.logs[].reminders 下发，案件级只能按案逐个取。
 */
export async function listRemindersByCase(caseId: number): Promise<ReminderOut[]> {
  return remindersApi.get('list', { searchParams: { case_id: String(caseId) } }).json<ReminderOut[]>()
}

export interface LawyerQuery {
  ids?: readonly number[]
  search?: string
  beforeId?: number
  limit?: number
  signal?: AbortSignal
}

/** 重复 ids 参数按人补资料；目录用游标翻页。无参仅兼容旧调用，不作全所名单。 */
export async function listLawyers(opts: LawyerQuery = {}): Promise<LawyerListItem[]> {
  const { ids, search, beforeId, limit, signal } = opts
  if (ids?.length === 0) return []
  if (!ids && !search && !beforeId && !limit && !signal) {
    return organizationApi.get('lawyers', { searchParams: { slim: 'true' } }).json<LawyerListItem[]>()
  }
  const rows: LawyerListItem[] = []
  // 一页指派人数也可能超过 100。串行分批，避免单个大项目瞬间占满浏览器和服务端。
  for (let i = 0; i < (ids?.length ?? 1); i += 100) {
    const params = new URLSearchParams({ slim: 'true' })
    if (search) params.set('search', search)
    if (beforeId != null) params.set('before_id', String(beforeId))
    if (limit != null) params.set('limit', String(limit))
    for (const id of ids?.slice(i, i + 100) ?? []) params.append('ids', String(id))
    const page = await organizationApi.get('lawyers', { searchParams: params, signal }).json<LawyerListItem[]>()
    rows.push(...page)
  }
  return rows
}
