/** 续封申请书：与后端 `preservation_renewal/schema.py` 一一对应的数据契约。
 *
 * 这里**手写**而不是取 `api-schema.d.ts` 的生成物：生成物要等后端 openapi.json 重新导出，
 * 一份前端改动去等人跑 codegen 是没必要的耦合；而这份契约的稳定性由后端单元测试守着
 * （`tests/ci/unit/documents/preservation_renewal/test_core.py` 与 `test_api.py`）。
 */

/** 财产类型。顺序即下拉顺序，期限按《民诉法解释》487 条分三档。 */
export type AssetType = 'bank_deposit' | 'online_funds' | 'real_estate' | 'movable' | 'equity' | 'other'

export type PersonKind = 'legal' | 'natural'

/** 到期日是怎么来的：text=文书明写；computed=起始日+期限推算；manual=人工填。 */
export type Derivation = 'text' | 'computed' | 'manual'

export interface Person {
  name: string
  client_type: PersonKind
  /** 自然人=身份证号；法人=统一社会信用代码 */
  id_number: string
  address: string
  credit_code: string
  legal_rep: string
  phone: string
}

export interface Measure {
  debtor: string
  asset_type: AssetType
  institution: string
  account_tail: string
  asset_detail: string
  freeze_start: string | null
  term_months: number
  freeze_end: string | null
  derivation: Derivation
}

export interface RenewalDraft {
  court_name: string
  execution_number: string
  ruling_number: string
  ruling_date: string | null
  applicant: Person
  respondents: Person[]
  measures: Measure[]
  facts_paragraph: string
  missing: string[]
  warnings: string[]
  degraded: boolean
}

// 续封申请书正文到法院名称就结束：**不写收件人 / 电话 / 收件地址**（2026-12-03 用户定）。
// 以前这里有 `court_contacts`（从案件档案 `CaseContact` 同步），现已从契约删除；
// 历史 `draft_json` 里残留的键后端直接忽略，不进文书也不下发。

/** 一次续封申请书调用的留痕。
 *
 * `case_*` / `next_due_date` / `auto_generated_at` 都是**可选**：它们由自动续封扫描链路补齐，
 * 后端还在并行落地中。缺字段时历史列表照常渲染（只是少一行提示），
 * 不要写成必填——那会让先发布的前端在当天就白屏。
 */
export interface RenewalRecord {
  id: number
  original_names: string[]
  status: 'draft' | 'success' | 'failed'
  error_message: string
  created_at: string
  /** 关联案件 id（自动续封扫描写入；手工识别的记录可能没有） */
  case_id?: number | null
  /** 关联案件名。后端随记录带出；历史弹窗暂不渲染，留给后续台账页 */
  case_name?: string | null
  /** 窗口内最近到期日（YYYY-MM-DD），历史列表据此显示「还剩几天」 */
  next_due_date?: string | null
  /** 非空 = 这条是**自动生成**的（人工生成的留空），据此打「自动生成」徽标 */
  auto_generated_at?: string | null
}

export interface RenewalRecordList {
  items: RenewalRecord[]
  total: number
}

export function emptyPerson(kind: PersonKind = 'legal'): Person {
  return { name: '', client_type: kind, id_number: '', address: '', credit_code: '', legal_rep: '', phone: '' }
}

export function emptyMeasure(): Measure {
  return {
    debtor: '',
    asset_type: 'bank_deposit',
    institution: '',
    account_tail: '',
    asset_detail: '',
    freeze_start: null,
    term_months: 12,
    freeze_end: null,
    derivation: 'manual',
  }
}

/** 识别结果与系统当事人档案的一处差异（后端只返回"确实不一致"的字段）。 */
export interface PartyDiffField {
  field: string
  label: string
  current: string
  incoming: string
}

export interface PartyDiff {
  role: 'applicant' | 'respondent'
  /** 被申请人下标；申请人恒为 -1 */
  index: number
  client_id: number
  client_name: string
  matched_by: string
  fields: PartyDiffField[]
}

/** 写回档案的载荷：只送律师点过"写回"的字段。 */
export interface PartySyncItem {
  client_id: number
  fields: Record<string, string>
}
