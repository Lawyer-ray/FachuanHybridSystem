/** 当事人库（features/party）的类型契约 —— 与后端 `apps/client/schemas` 一一对应。 */

/** 阵营：后端 `Client.is_our_client` */
export type PartySide = 'ours' | 'theirs'
/** 主体类型：后端 `ClientType` */
export type PartyClientType = 'natural' | 'legal' | 'non_legal_org'

/** 列表行（`ClientListItemOut`）：刻意不含证件档案，避免 N+1 */
export interface PartyListItem {
  id: number
  name: string
  phone: string
  client_type: PartyClientType
  is_our_client: boolean
  id_number: string | null
  case_count: number
  contract_count: number
  identity_doc_status: 'complete' | 'expiring' | 'none'
  duplicate_group: string | null
  archived_at: string | null
  updated_at: string
}

/** 列表信封：与合同列表同口径（items/total/page/page_size + facets） */
export interface PartyFacets {
  total: number
  ours: number
  theirs: number
  with_cases: number
  duplicates: number
}
export interface PartyListPage {
  items: PartyListItem[]
  total: number
  page: number
  page_size: number
  facets: PartyFacets
}

export interface PartyIdentityDoc {
  id: number
  doc_type: string
  doc_type_label: string
  file_path: string
  expiry_date: string | null
  uploaded_at: string
}

/** 详情（`ClientOut` 的超集：保留后端已有字段，避免二次请求） */
export interface PartyDetail {
  id: number
  name: string
  phone: string
  address: string
  client_type: PartyClientType
  client_type_label: string
  id_number: string | null
  legal_representative: string
  legal_representative_id_number: string
  is_our_client: boolean
  identity_docs: PartyIdentityDoc[]
  identity_doc_status: 'complete' | 'expiring' | 'none'
  case_count: number
  contract_count: number
  archived_at: string | null
  created_at: string
  updated_at: string
}

/** 关联影响面：5 类（与后端删除守卫同源） */
export interface PartyRelationCase {
  id: number
  name: string
  /** 归属项目（委托合同）id：界面据此把子项目嵌在项目下面 */
  contract_id: number | null
  case_type: string | null
  status: string | null
  legal_status: string | null
}
export interface PartyRelationContract {
  id: number
  name: string
  case_type: string | null
  status: string | null
  role: string | null
}
export interface PartyRelationSimple {
  id: number
  name: string
}
export interface PartyBlocker {
  kind: 'case' | 'contract' | 'supplementary' | 'gsxt' | 'clue'
  label: string
  count: number
}
export interface PartyRelations {
  cases: PartyRelationCase[]
  contracts: PartyRelationContract[]
  supplementary_agreements: PartyRelationSimple[]
  gsxt_tasks: PartyRelationSimple[]
  property_clues: PartyRelationSimple[]
  deletable: boolean
  blockers: PartyBlocker[]
}

/** 变更历史（SimpleHistory → 字段级 diff） */
export interface PartyHistoryItem {
  at: string
  user: string | null
  action: 'created' | 'updated' | 'archived' | 'unarchived' | 'merged'
  field: string | null
  field_label: string | null
  old_value: string | null
  new_value: string | null
}
export interface PartyHistoryPage {
  items: PartyHistoryItem[]
  total: number
}

/** 建档 / 改档入参（`ClientIn` / `ClientUpdateIn` 的并集） */
export interface PartyWriteInput {
  name: string
  client_type: PartyClientType
  is_our_client?: boolean
  phone?: string
  address?: string
  id_number?: string | null
  legal_representative?: string
  legal_representative_id_number?: string
}

/** 列表筛选（全部进 URL） */
export interface PartyListFilter {
  keyword: string
  side: PartySide | 'all'
  clientType: PartyClientType | 'all'
  hasCases: boolean
  onlyDuplicates: boolean
  includeArchived: boolean
  page: number
}
