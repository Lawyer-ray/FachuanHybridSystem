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
  /** 可直接打开的媒体地址（后端 `media_url`）：file_path 是库内相对路径，拼 URL 会 404 */
  media_url?: string | null
  expiry_date: string | null
  uploaded_at: string
}

/** 证件上传/合成结果（后端返回 `success` 或 `{success:false,error,message}`，都是 200） */
export interface IdentityUploadResult {
  success: boolean
  doc_id?: number
  message?: string
  error?: string
}

/** 身份证正反面合并结果：成功给 pdf 路径/URL，自动检测失败时会给两张临时图供手动选角 */
export interface MergeIdCardResult {
  success: boolean
  pdf_path?: string
  pdf_url?: string
  error?: string
  message?: string
  front_image_url?: string
  back_image_url?: string
}

export interface PropertyClueAttachment {
  id: number
  file_path: string | null
  file_name: string
  uploaded_at: string
  media_url: string | null
}

/** 财产线索（后端 `PropertyClueOut`）：类型是后端枚举代码，中文名的 `clue_type_label` 一并回 */
export interface PropertyClue {
  id: number
  client_id: number
  clue_type: string
  clue_type_label: string
  content: string
  attachments: PropertyClueAttachment[]
  created_at: string
  updated_at: string
}

export interface PropertyClueInput {
  clue_type: string
  content: string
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
  /** 主办律师姓名（后端合同 `manager_name`）；老接口 / 未填时为空，界面据此隐藏「主办」 */
  manager_name?: string | null
}

/**
 * 对手方（`GET /clients/{id}/co-parties`）：与这位当事人在同一个项目里站在对面的人。
 *
 * 后端已按「同案次数降序、最近时间降序」排好，前端原序渲染。
 * `last_contract_*` / `last_at` 允许为 null：聚合里某个对方当事人没有可用项目时不至于让整行炸掉。
 */
export interface CoParty {
  /** 对方当事人的 client id（点开新窗口 360 用） */
  id: number
  name: string
  client_type: PartyClientType
  client_type_label: string
  /** 阵营：true = 这个对手方**也是我方客户**（接案前要过的利冲信号） */
  is_our_client: boolean
  /** 同案次数：共有的项目数 */
  shared_contract_count: number
  last_contract_id: number | null
  last_contract_name: string | null
  last_at: string | null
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
  action: 'created' | 'updated' | 'merged'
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

/** 排序档位（后端 `sort` 参数白名单）：最近改过 / 在办最多 / 姓名 */
export type PartyListSort = 'updated_desc' | 'updated_asc' | 'case_desc' | 'name_asc'

/** 列表筛选（全部进 URL；`sort` / `pageSize` 也一样，链接贴给同事看到的是同一屏） */
export interface PartyListFilter {
  keyword: string
  side: PartySide | 'all'
  clientType: PartyClientType | 'all'
  hasCases: boolean
  onlyDuplicates: boolean
  sort: PartyListSort
  pageSize: number
  page: number
}
