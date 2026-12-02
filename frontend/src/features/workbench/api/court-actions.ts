import { createApiClient } from '@/lib/api'

/**
 * 项目页「办理」里**要开浏览器跑**的那三个动作（一张网立案 / 申请担保 / OA 立案）的接口层。
 *
 * 归档不在这里：它是项目级、且是「清单 + 一堆材料增删」的形态，整组落在 `./archive`。
 * 文件末尾的 `syncYizhangwangCase` 是**同一条法院线**上的另一件事：立案提交完，案号与审判
 * 组织成员要等法院分案才产生，这一步从一张网把它们回填回来（同步调用，不是异步会话）。
 * 三条 `*GuaranteeQuote` 是担保前的那一步：向各家保险公司询价 / 复用同金额的历史询价。
 * 它们此前只有后台 Django admin 的「一张网申请担保」页在用。
 *
 * 三条共同形状（照后端实现，不要"优化"）：
 * 1. **先读 `case-info` 再动手**：法院账号有没有、目录齐不齐、OA 凭证配没配，
 *    都在这两个只读端点里。缺凭证时点下去必失败，不如按钮之前就说清。
 * 2. **执行是异步会话**：`execute` 返回 `session_id` + 当前 `status`，之后靠
 *    `session/{id}` 轮询。真实跑一次要开浏览器、填表单、传附件，几十秒到几分钟。
 * 3. **失败必须把后端原话给律师看**：页面改版、验证码、法院退回，只有后端
 *    `message` / `error_message` 说得清，前端不做二次翻译。
 */

const courtFilingApi = createApiClient({ prefix: '/api/v1/court-filing' })
const courtGuaranteeApi = createApiClient({ prefix: '/api/v1/court-guarantee' })
const oaFilingApi = createApiClient({ prefix: '/api/v1/oa-filing' })
const casesApi = createApiClient({ prefix: '/api/v1/cases' })

/** 一张网立案的就绪信息（`GET /court-filing/case-info/{id}`） */
export interface FilingInfo {
  case_id: number
  case_name: string
  court_name: string | null
  cause_of_action: string | null
  target_amount: string | null
  our_party_is_plaintiff_side: boolean
  /** 法院账号（一张网）是否已配置；false 时按钮必须禁用 */
  has_court_credential: boolean
  /** 法院端 HTTP 插件是否可用（可用则走 api 引擎，否则浏览器自动化） */
  has_http_plugin: boolean
  plugin_available: boolean
  suggested_filing_type: string | null
  default_filing_engine: string | null
}

/** 一条担保公司报价（`quote_context.items[]`，只含询价成功的那些） */
export interface GuaranteeQuoteItem {
  id: number
  company_name: string
  premium: string
  min_amount: string
  max_amount: string
  /** 最高可申请保全金额（元，字符串） */
  max_apply_amount: string
  status: string
  error_message: string
  /** 最低报价那家（后端算的，不在前端排序） */
  is_recommended: boolean
}

/**
 * 本案当前的询价上下文（`case-info` 里带回）。
 *
 * `null` = 还没询价 / 没填保全金额。有值时它是「**本案已绑定哪一次询价**」这件事的唯一真源：
 * 报价条目、推荐公司、能不能重试都在这里，前端不再自己推导。
 */
export interface GuaranteeQuoteContext {
  binding_id: number
  quote_id: number
  /** pending / running / success / partial_success / failed…（后端英文枚举） */
  status: string
  error_message: string
  preserve_amount_snapshot: string
  recommended_company: string | null
  can_retry: boolean
  created_at: string | null
  finished_at: string | null
  success_count: number
  failed_count: number
  total_companies: number
  items: GuaranteeQuoteItem[]
}

/** 同保全金额的历史询价（可整条绑定过来，省一次真询价） */
export interface GuaranteeReusableQuote {
  quote_id: number
  status: string
  success_count: number
  total_companies: number
  created_at: string | null
  /** 已按东八区格式化的 `YYYY-MM-DD HH:mm` */
  created_at_display: string | null
  preserve_amount: string
  is_bound: boolean
}

/** 被申请人候选（案件当事人里的对方） */
export interface GuaranteeRespondentOption {
  party_id: number
  name: string
  legal_status: string
  legal_status_display: string
  is_our_client: boolean
}

export interface GuaranteeInfo {
  case_id: number
  case_name: string
  court_name: string | null
  cause_of_action: string | null
  preserve_amount: string | null
  preserve_category: string | null
  /** 还没有案号 = 只能做诉前保全 */
  has_case_number: boolean
  has_court_credential: boolean
  our_party_is_plaintiff_side: boolean
  insurance_company_name: string | null
  insurance_company_options: string[]
  /** 咨询员编号（阳光财险要带，后端给默认值，允许改） */
  consultant_code?: string
  /** 本案已绑定的询价；`null` = 还没询价 */
  quote_context?: GuaranteeQuoteContext | null
  /** 同保全金额的历史询价（最多 30 条） */
  reusable_quotes?: GuaranteeReusableQuote[]
  /** 被申请人候选；多于 1 个时前端要让人选 */
  respondent_options?: GuaranteeRespondentOption[]
  plugin_available?: boolean
}

/** 询价操作（发起 / 绑定 / 重试）的回执：`quote_context` 是操作后的最新状态 */
export interface GuaranteeQuoteOperationOut {
  success: boolean
  message: string
  quote_context?: GuaranteeQuoteContext | null
}

/** 异步会话的即时回执（立案 / 担保共用） */
export interface CourtSessionOut {
  success: boolean
  message: string
  session_id: number | null
  status: string | null
  timing?: Record<string, unknown> | null
}

export async function getFilingInfo(caseId: number): Promise<FilingInfo> {
  return courtFilingApi.get(`case-info/${caseId}`).json<FilingInfo>()
}

export async function startFiling(input: {
  caseId: number
  filingType?: string | null
  filingEngine?: string | null
}): Promise<CourtSessionOut> {
  return courtFilingApi
    .post('execute', {
      json: {
        case_id: input.caseId,
        ...(input.filingType ? { filing_type: input.filingType } : {}),
        ...(input.filingEngine ? { filing_engine: input.filingEngine } : {}),
      },
    })
    .json<CourtSessionOut>()
}

export async function getFilingSession(sessionId: number): Promise<CourtSessionOut> {
  return courtFilingApi.get(`session/${sessionId}`).json<CourtSessionOut>()
}

export async function getGuaranteeInfo(caseId: number): Promise<GuaranteeInfo> {
  return courtGuaranteeApi.get(`case-info/${caseId}`).json<GuaranteeInfo>()
}

export async function startGuarantee(input: {
  caseId: number
  insuranceCompanyName?: string | null
  /** 咨询员编号（阳光财险要带；留空由后端取默认） */
  consultantCode?: string | null
  /** 被申请人：不传 = 全选（后端语义「None 即全部」）；只传 >1 个时才需要显式给 */
  selectedRespondentIds?: number[] | null
}): Promise<CourtSessionOut> {
  return courtGuaranteeApi
    .post('execute', {
      json: {
        case_id: input.caseId,
        ...(input.insuranceCompanyName ? { insurance_company_name: input.insuranceCompanyName } : {}),
        ...(input.consultantCode ? { consultant_code: input.consultantCode } : {}),
        ...(input.selectedRespondentIds ? { selected_respondent_ids: input.selectedRespondentIds } : {}),
      },
    })
    .json<CourtSessionOut>()
}

/**
 * 发起财产保全询价（幂等：同保全金额已有可用询价时后端直接复用，不重复外呼）。
 *
 * 这是后台 Django admin「一张网申请担保」页里那个「发起询价」的同一个端点——
 * 以前只有 admin 能用，律师在项目页要报价就得绕去后台。
 */
export async function ensureGuaranteeQuote(caseId: number): Promise<GuaranteeQuoteOperationOut> {
  return courtGuaranteeApi.post('quote/ensure', { json: { case_id: caseId } }).json<GuaranteeQuoteOperationOut>()
}

/** 把一条**同保全金额的历史询价**绑到本案（不重新外呼，几十秒省下来） */
export async function bindGuaranteeQuote(caseId: number, quoteId: number): Promise<GuaranteeQuoteOperationOut> {
  return courtGuaranteeApi
    .post(`quote/${quoteId}/bind`, { json: { case_id: caseId } })
    .json<GuaranteeQuoteOperationOut>()
}

/** 重试失败/部分成功的询价（后端只允许这两种状态重试，其余会 400） */
export async function retryGuaranteeQuote(caseId: number, quoteId: number): Promise<GuaranteeQuoteOperationOut> {
  return courtGuaranteeApi
    .post(`quote/${quoteId}/retry`, { json: { case_id: caseId } })
    .json<GuaranteeQuoteOperationOut>()
}

export async function getGuaranteeSession(sessionId: number): Promise<CourtSessionOut> {
  return courtGuaranteeApi.get(`session/${sessionId}`).json<CourtSessionOut>()
}

/** OA 配置（`GET /oa-filing/configs`）：每个 OA 系统一条，含凭证是否配好 */
export interface OaFilingConfig {
  id: string
  oa_system_name: string
  has_credential: boolean
}

export interface OaFilingSessionOut {
  id: number
  status: string
  error_message: string
  created_at: string
}

export async function listOaFilingConfigs(): Promise<OaFilingConfig[]> {
  return oaFilingApi.get('configs').json<OaFilingConfig[]>()
}

/**
 * 提交 OA 立案。
 *
 * 注意它是**合同级**的（`contract_id` 必填，`case_id` 可选）：律所 OA 那边的案件
 * 是按委托立的，不按审级——所以这一项在「办理」里也标成项目级，别让人以为是只立一审。
 */
export async function startOaFiling(input: {
  siteName: string
  contractId: number
  caseId?: number | null
}): Promise<OaFilingSessionOut> {
  return oaFilingApi
    .post('execute', {
      json: {
        site_name: input.siteName,
        contract_id: input.contractId,
        ...(input.caseId != null ? { case_id: input.caseId } : {}),
      },
    })
    .json<OaFilingSessionOut>()
}

export async function getOaFilingSession(sessionId: number): Promise<OaFilingSessionOut> {
  return oaFilingApi.get(`session/${sessionId}`).json<OaFilingSessionOut>()
}

/**
 * 一张网同步的回执（`POST /cases/cases/{id}/sync-yizhangwang`）。
 *
 * 它与上面三个**不同形**：不是异步会话，而是秒级返回的同步调用 —— 一张网只需查一次
 * 案件详情，回填完就结束。`case_number` / `members` / `fields` 是这次真正写进库的东西，
 * `message` 是后端整理好的一句人话（失败时也走这里，直接上屏，前端不做二次翻译）。
 */
export interface SyncYizhangwangOut {
  success: boolean
  message: string
  case_number: string
  members: string[]
  fields: string[]
}

/**
 * 把一张网的案号 / 审判组织成员回填到本案（幂等，可重复点）。
 *
 * 三个前置条件由后端判定、原话返回：案件上填了「一张网ID」、当前登录人自己配了一张网账号、
 * 部署里装了 `plugins/court_automation`（插件缺失时后端给 503 + 缺哪个目录的文案，不是 500）。
 */
export async function syncYizhangwangCase(caseId: number): Promise<SyncYizhangwangOut> {
  return casesApi.post(`cases/${caseId}/sync-yizhangwang`).json<SyncYizhangwangOut>()
}
