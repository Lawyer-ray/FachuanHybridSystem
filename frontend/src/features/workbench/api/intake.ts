import { UPLOAD_TIMEOUT_MS, createApiClient } from '@/lib/api'

/**
 * AI 智能导入合同：拖一份合同文件 → LLM 解析 → 回填新建表单。
 *
 * 对齐 admin 新建页的拖拽区（`auto-intake/options|analyze`）。**不写业务表**：
 * 文件只落 `MEDIA_ROOT/tmp/contract_intake/`（定时任务清理），返回的是草稿；
 * 用户复核后仍走正常的 `POST /contracts/full` 建项目。所以解析错了最多是表单里有几个
 * 字段不对，不会凭空产生脏合同。
 *
 * LLM 调用慢（几十秒），所以上传超时用 `UPLOAD_TIMEOUT_MS`（300s），不要用默认 10s。
 */
const contractsApi = createApiClient({ prefix: '/api/v1/contracts' })

export interface IntakeOptions {
  models: { id: string; name?: string }[]
  default_model: string
  /** 支持的扩展名，逗号分隔（如 `.docx,.pdf,.txt`） */
  accept: string
  max_upload_mb: number
  /** 有没有可用的 LLM；false 时前端不该展示入口 */
  llm_ready: boolean
}

/** 解析出的当事人（`client_id` 非空表示已在本地客户库里匹配到） */
export interface IntakeParty {
  name: string
  role_in_contract: string
  entity_type: string
  id_number: string
  legal_representative: string
  address: string
  suggested_role: string
  match_kind: string
  client_id: number | null
  client_label: string
}

export interface IntakeLawyer {
  name: string
  law_firm: string
  is_primary: boolean
  lawyer_id: number | null
  lawyer_label: string
  matched: boolean
}

/** 可回填新建表单的草稿 */
export interface IntakeDraft {
  fields: {
    name?: string
    case_type?: string
    client_name?: string
    fee_mode?: string
    /**
     * **字符串**（不是数字）：后端归一后写的就是 `str(amount)`——
     * `backend/apps/contracts/services/contract/intake/normalize.py` 的
     * `draft.fields["fixed_amount"] = str(amount)`。按 number 声明会让人直接 `+` 或比较，
     * 线上拿到的是 `"20000"`，静默算出错误结果。
     */
    fixed_amount?: number | string | null
    custom_terms?: string
    /** 服务期起止 / 签约日期（ISO，YYYY-MM-DD）；后端解析不出时不出现 */
    start_date?: string
    end_date?: string
    specified_date?: string
    representation_stages?: string[]
    [k: string]: unknown
  }
  parties: IntakeParty[]
  lawyers: IntakeLawyer[]
  /** 需要人工复核的字段名（模型没把握） */
  needs_review: string[]
  warnings: string[]
  confidence: Record<string, number>
  source_quotes: Record<string, string>
  notes: string
  raw_title: string
  document_kind: string
}

export interface IntakeAnalyzeResult {
  draft: IntakeDraft
  document: {
    filename: string
    paragraph_count: number
    table_count: number
    char_count: number
    truncated: boolean
    analyzed_at: string
  }
  warnings: string[]
  model: string
}

export type IntakePartyKind = 'natural' | 'legal' | 'non_legal_org' | 'unknown'
export type IntakeSuggestedSide = 'principal' | 'opposing' | 'unknown'
export type IntakeDocumentKind = 'judgment' | 'ruling' | 'mediation' | 'complaint' | 'contract' | 'arbitration' | 'other'

export interface IntakeDocumentPartyAgent {
  name: string
  role: string
  firm: string
  is_lawyer: boolean
}

/** 多当事人文书解析出的单个当事人（后端 `IntakePartyOut`，只读不落库） */
export interface IntakeDocumentParty {
  name: string
  raw_status: string
  legal_status: string
  orig_legal_status: string
  kind: IntakePartyKind
  credit_code: string
  address: string
  legal_representative: string
  agents: IntakeDocumentPartyAgent[]
  suggested_side: IntakeSuggestedSide
  source_quote: string
  confidence: number
  match_kind: 'exact_id' | 'exact_name' | 'none'
  client_id: number | null
  client_label: string
}

export interface IntakePartyExtraction {
  document_kind: IntakeDocumentKind
  court_name: string
  case_number: string
  case_type_hint: string
  trial_level_hint: string
  parties: IntakeDocumentParty[]
  warnings: string[]
}

export interface IntakePartyDocument {
  filename: string
  extraction_method: string
  char_count: number
  review_flags: string[]
  analyzed_at: string
}

export interface IntakePartyAnalyzeResult {
  verdict: IntakePartyExtraction
  document: IntakePartyDocument
  warnings: string[]
  model: string
}

export async function intakeOptions(): Promise<IntakeOptions> {
  return contractsApi.get('intake/options').json<IntakeOptions>()
}

/**
 * 多当事人文书（判决书图片 / 扫描 PDF / 合同）→ 当事人结构化抽取。
 *
 * 与 `analyzeContractIntake` 不同，这里只抽当事人（不抽项目名/收费/日期），
 * 结果进可编辑的多方预览面板由律师手选我方/对方。只解析不落库。
 */
export async function analyzePartiesIntake(file: File, modelId = ''): Promise<IntakePartyAnalyzeResult> {
  const form = new FormData()
  form.append('file', file)
  if (modelId) form.append('model', modelId)
  return contractsApi
    .post('intake/analyze-parties', { body: form, timeout: UPLOAD_TIMEOUT_MS })
    .json<IntakePartyAnalyzeResult>()
}

/** 上传一份合同并解析（multipart：`file` + 可选 `model`） */
export async function analyzeContractIntake(file: File, modelId = ''): Promise<IntakeAnalyzeResult> {
  const form = new FormData()
  form.append('file', file)
  if (modelId) form.append('model', modelId)
  return contractsApi
    .post('intake/analyze', { body: form, timeout: UPLOAD_TIMEOUT_MS })
    .json<IntakeAnalyzeResult>()
}
