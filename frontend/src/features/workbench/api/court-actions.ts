import { toast } from 'sonner'

import { createApiClient } from '@/lib/api'
import { errMessage } from '@/lib/errors'

/**
 * 项目页「办理」里**要开浏览器跑**的那三个动作（一张网立案 / 申请担保 / OA 立案）的接口层。
 *
 * 归档不在这里：它是项目级、且是「清单 + 一堆材料增删」的形态，整组落在 `./archive`。
 * 文件末尾的 `syncYizhangwangCase` 是**同一条法院线**上的另一件事：立案提交完，案号与审判
 * 组织成员要等法院分案才产生，这一步从一张网把它们回填回来（同步调用，不是异步会话）。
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
}): Promise<CourtSessionOut> {
  return courtGuaranteeApi
    .post('execute', {
      json: {
        case_id: input.caseId,
        ...(input.insuranceCompanyName ? { insurance_company_name: input.insuranceCompanyName } : {}),
      },
    })
    .json<CourtSessionOut>()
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

/** 路由未注册（插件缺失）时 Django 回的是 HTML 错误页，别把 `<!doctype …>` 贴给律师 */
function readableError(e: unknown, fallback: string): string {
  const text = errMessage(e, fallback)
  return text.trimStart().startsWith('<') ? fallback : text
}

/**
 * 法院两步（立案 / 同步案号）**点下去之后统一做什么**：回执上屏 + 通知页面重取。
 *
 * 为什么回执口径不写在按钮里：案件卡上的这两个入口与本文件其它动作同一套纪律 ——「后端原话
 * 就是给律师看的那句话」（文件头第 3 条），而两步的回包**不同形**：
 * 1. **立案的失败也是 HTTP 200**：缺一张网凭证 / 未设管辖法院时后端把原话放在
 *    `success:false` 的 `message` 里（`court-filing/execute` 的既有契约），判据是 `success`；
 * 2. **同步的失败是抛出来的**：503 插件缺失 / 400 一张网侧失败，经 `errMessage` 取原话；
 * 3. 成功后必须 `onDone()`（重取合同 + 案件）：案号与审判组织成员是后端回填的，不重取界面不变。
 */
export function runCourtStep(
  step: () => Promise<{ success?: boolean; message?: string | null }>,
  fallback: string,
  onDone?: () => void,
): void {
  void step()
    .then((r) => {
      const text = r.message || fallback
      if (r.success === false) return toast.error(text)
      toast.success(text)
      onDone?.()
    })
    .catch((e) => toast.error(readableError(e, fallback)))
}
