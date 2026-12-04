/**
 * 办案主页的类型：后端投影（openapi 生成物）+ 前端域模型。
 *
 * 后端契约要点（见 backend apps/contracts、apps/cases、apps/organization）：
 * - 合同走分页接口（GET /contracts/contracts?slim=true，生成物 ContractListPageOut），
 *   案件列表按合同 ID 按需拉取（GET /cases/cases?contract_id=，生成物 CaseOut）；
 *   两端点均已声明 response=，投影直接取生成物，仅覆写个别运行时差异字段。
 * - display / code 混用陷阱：
 *   · 合同的 fee_mode、representation_stages 返回的是**中文标签**（"固定收费"/"一审"），非代码值；
 *   · /cases/cases 的 status（"在办"）、current_stage、parties[].legal_status 也是**中文标签**。
 * - /organization/lawyers 内部硬分页 page_size=20，律师多于 20 人时拿不全
 *   （本页仅用它补执业证号/律所，缺失时静默降级，不阻塞主列表）。
 *   生成物 LawyerOut（organization 全量形状）已含 license_no / law_firm_detail，
 *   LawyerListItem 取其消费投影。
 */

import type { components } from '@/types/api-schema'

type Schemas = components['schemas']

/* ============ 后端投影：/api/v1/contracts/contracts ============ */

export type ClientBrief = Schemas['ClientBriefOut']
/**
 * 合同当事人（`ContractOut.contract_parties[]`）。
 *
 * ⚠️ **运行时字段是 `client_id` / `contract_id`**，而 OpenAPI 生成物写的是
 * `client` / `contract`（后端 `ContractPartyOut` 的 ModelSchema 声明的是外键名，
 * 实际下发的是 DTO 里的 `*_id`）。以运行时为准：照生成物取 `party.client` 会拿到
 * `undefined`，症状是「改身份/移除都打不到后端」——`DELETE .../parties/undefined`
 * 直接 422「Input should be a valid integer」。
 *
 * 2026-11-30 用真实响应核对过（`GET /contracts/contracts/457` 与列表 slim 口径
 * 都是 `client_id`）；后端 OpenAPI 与实现不一致的问题待单独修，前端先按运行时定形。
 */
export type ContractParty = Omit<Schemas['ContractPartyOut'], 'client' | 'contract'> & {
  client_id: number
  contract_id: number
}
export type ContractReminder = Schemas['ReminderLiteOut']
export type ContractPayment = Schemas['ContractPaymentOut']
export type ClientPaymentRecord = Schemas['ClientPaymentRecordOut']
export type SupplementaryAgreement = Schemas['SupplementaryAgreementOut']
export type ContractAssignment = Schemas['ContractAssignmentOut']
export type PrimaryLawyer = Schemas['ContractLawyerOut']

/**
 * 合同行（slim 投影）。生成物 ContractOut 的四处运行时差异在此覆写：
 * - finalized_materials：slim=true 时后端剔除该键（Omit 掉）；
 * - representation_stages：模型 JSONField 使生成物标成 Record，运行时实为中文标签数组；
 * - id：生成物按 ModelSchema 默认口径可选可空，列表行运行时必有；
 * - contract_parties：外键字段运行时叫 `client_id` / `contract_id`（见上方 ContractParty 注释）。
 */
export type ContractListItem = Omit<
  Schemas['ContractOut'],
  'finalized_materials' | 'representation_stages' | 'id' | 'contract_parties'
> & {
  representation_stages: string[]
  id: number
  contract_parties: ContractParty[]
}

/**
 * 合同更新请求体（`PUT /contracts/{id}` 的 `payload`）。
 *
 * 只列项目编辑页会发的键：`parties` 与 `assigned_lawyer` 虽然是生成物里的字段，
 * 但后端更新链路把它们 `setattr` 到一个不存在的属性上（实测不落库），所以不收。
 */
export interface ContractUpdatePayload {
  name?: string
  case_type?: string
  status?: string
  specified_date?: string
  start_date?: string | null
  end_date?: string | null
  is_filed?: boolean
  fee_mode?: string
  fixed_amount?: number | null
  risk_rate?: number | null
  custom_terms?: string
  representation_stages?: string[]
}

/* ============ 后端投影：/api/v1/cases/cases ============ */

export type CaseNumberOut = Schemas['CaseNumberOut']
export type SupervisingAuthorityOut = Schemas['SupervisingAuthorityOut']
export type CaseLogActor = Schemas['CaseLogOut']['actor_detail']
export type CaseLogOut = Schemas['CaseLogOut']
export type CaseContactOut = Schemas['CaseContactOut']
export type CasePartyOut = Schemas['CasePartyOut']

/** 案件行：生成物 CaseOut（id 覆写为必有，生成物可选可空） */
export type CaseListItem = Omit<Schemas['CaseOut'], 'id'> & { id: number }

/* ============ 后端投影：/api/v1/reminders/list ============ */

/** 提醒全量形状（含完成态与所属合同/案件/日志 id）；详情页按案件逐个拉取案件直挂提醒用 */
export type ReminderOut = Schemas['ReminderOut']

/* ============ 后端投影：/api/v1/organization/lawyers ============ */

/**
 * 律师行（GET /organization/lawyers?slim=true 的消费投影）。
 *
 * 本域只做「lawyer_id → 人名/电话/执业证/律所名」映射，所以列表页拉的是
 * 后端瘦身版：只回这四个字段，律所名平铺成 law_firm_name（不再是嵌套的
 * law_firm_detail 全对象），也不含 avatar_url / license_pdf_url 两个文件
 * 签 URL——全量 500 人时省掉 1000 次存储签名。
 *
 * 生成物里还没有 LawyerSlimOut（openapi 是快照），这里显式声明形状。
 */
export interface LawyerListItem {
  id: number
  real_name: string | null
  phone: string | null
  license_no: string | null
  law_firm_name: string | null
}

/* ============ 前端域模型（buildDeals 合并产物） ============ */

/** 日志附件（点开经 download-ticket 换票后新标签预览） */
export interface DealLogAtt {
  id: number
  name: string
  /** 相对站点的 /media/... 路径，预览前需拼一次性 ticket */
  mediaUrl: string
}

/** 案件日志（时间倒序、提醒语义已归一） */
export interface DealLog {
  id: number
  when: string
  who: string
  text: string
  attN: number
  atts: DealLogAtt[]
  rem: string
  remToday: boolean
}

/** 案件文件夹绑定（GET /cases/{id}/folder-binding；null = 未绑定） */
/** 合同（项目）文件夹绑定：与案件侧同形，只是挂在合同上 */
export type ContractFolderBindingInfo = CaseFolderBindingInfo

export interface CaseFolderBindingInfo {
  id: number
  case_id: number
  folder_path: string
  folder_path_display: string
  storage_type: string
  is_accessible: boolean
}

/**
 * 「AI 整理」的一条建议（POST `/contracts/{id}/folder-organize/plan`）。
 *
 * 后端只出建议、不动磁盘：`new_name`/`move_to` 由模型给，但这只是待律师复核的
 * 草稿（`target_subpath` 是后端算好的落点，`has_text=false` 表示没取到正文、
 * 只按文件名判断，前端应把可信度降一级看）。
 */
export type FolderOrganizeItem = {
  subpath: string
  name: string
  new_name: string
  renamed: boolean
  move_to: string
  target_subpath: string
  summary: string
  confidence: number
  has_text: boolean
}

export type FolderOrganizePlanOut = {
  folder: string
  items: FolderOrganizeItem[]
  /** 可选的归档目录（后端只给磁盘上真实存在的那些） */
  candidates: string[]
  skipped: number
  /** 图片 / 压缩包等「没有做内容分析」的份数：空了不是目录没文件，只是类型不支持 */
  unsupported: number
}

export type FolderOrganizeApplyOut = {
  done: Array<{ subpath: string; name: string }>
  failed: Array<{ subpath: string; reason: string }>
}

/** 绑定文件夹某一层子项（GET folder-entries；手写轻量契约，案件/合同两端点同形） */
export type FolderEntries = {
  browsable: boolean
  message: string | null
  path_display: string
  subpath: string
  parent_subpath: string
  folders: Array<{ name: string; subpath: string; file_count?: number }>
  files: Array<{ name: string; subpath: string; size: number; modified_at: string }>
}

/**
 * 服务器目录浏览的一层（GET /contracts/folder-browse）。
 *
 * 只列**子目录**（后端 `list_subdirs`，不返回文件、默认不含隐藏目录），专供「改绑」
 * 的 Finder 式选择器逐层展开——和 `FolderEntries` 是两件事：那个列的是**已绑定项目**
 * 的相对树，这个列的是任意一层**绝对路径**（绑定还没建立或已经绑错时只有它能用）。
 */
export type FolderBrowseLevel = {
  browsable: boolean
  message: string | null
  /** 服务端解析后的绝对路径（不传 path 时是默认起点，macOS 为 ~/Downloads） */
  path: string | null
  /** 上一级；已在允许浏览根之外时为 null（选择器的「上一级」据此显隐） */
  parent_path: string | null
  entries: Array<{ name: string; path: string }>
  storage_type: string
}

export interface DealContact {
  name: string
  role: string
  phone: string
  note: string
  stage: string
  /** 所属机构名（法院/仲裁委），详情页右栏按它分组 */
  authority: string
  address: string
}

/** 个案当事人：诉讼地位 + 名称（详情页按地位分组成「原告 A · 被告 B、C」一行） */
export interface DealCaseParty {
  status: string
  name: string
  /**
   * 是不是我方当事人（后端 `client_detail.is_our_client`）。
   *
   * 律师扫一案第一眼要分清「谁替谁说话」，而这个区别**在文案里是读不出来的**：
   * 「原告/被告」只说明诉讼地位，不说明我们站在哪边（同一案里我方既可能是原告也可能是被告）。
   * 拿它渲染成实心点 / 空心圈，不新增任何颜色档位。
   */
  ours: boolean
}

/** 合同名下的个案（程序链节点） */
export interface DealCase {
  id: number
  name: string
  proc: string
  /**
   * 前序案件 id（后端 `previous_case_id`）；null = 没串过或就是根。
   *
   * 详情页靠它把「二审接哪条一审、执行接哪条二审」分出一条条程序线
   * （`caseBranches`）。库里大面积为空，所以消费方必须把 null 当常态：
   * 没串过的案件各自成线，不许替律师猜关系。
   */
  prev: number | null
  /**
   * 后端「案组」标识（`Case.group_key`）：同 key 视为同一桩事——一案多审级、系列案。
   *
   * 实测库里基本为空（只有归档/复制路径会拷），所以前端只把它当**优先信号**：
   * 有就按它归线（同 key 一律算一条线），没有就回落 `prev` 的连通分量。
   */
  groupKey: string
  /** 案组内的子案名（系列案用，`Case.group_name`）；空 = 没有 */
  groupName: string
  ref: string
  numbers: string[]
  st: string
  done: boolean
  auth: string
  auths: string[]
  cause: string
  target: number | null
  preserv: number | null
  from: string
  partyRows: string[]
  parties: DealCaseParty[]
  logs: DealLog[]
  /** 日志级提醒（随 CaseOut.logs[].reminders 下发），详情页期限栏三源之一 */
  logReminders: ContractReminder[]
  contacts: DealContact[]
}

/** 抽屉里的当事人行（含复制用全字段）。法人/自然人不入模型——名字本身已表达，不再展示 */
export interface DealParty {
  /** 当事人 360 的跳转目标（`client_detail.id`）：业务页 PartyLink 用它，缺 id 时退化为纯文本 */
  clientId?: number | null
  name: string
  role: string
  idno: string
  legalRep: string
  phone: string
  address: string
  ours: boolean
}

/** 抽屉里的承办律师行 */
export interface DealTeamMember {
  name: string
  primary: boolean
  phone: string
  license: string
  firm: string
}

export interface DealReminder {
  t: string
  dueFull: string
  type: string
}

/** 办案主页一行 = 一份委托合同（含关联案件/当事人/团队/款项聚合） */
export interface WorkbenchDeal {
  id: number
  /** 是否诉讼类（civil/criminal/administrative/labor/intl） */
  lit: boolean
  /** case_type 代码值（civil/criminal/advisor…）；lit 是它的派生，详情页判「执行」虚节点要看原值 */
  caseType: string
  client: string
  ctype: string
  no: string
  amount: string | null
  amountNum: number | null
  fee: string
  from: string
  to: string
  daysLeft: number | null
  status: string
  statusLabel: string
  specified: string
  isFiled: boolean
  filingNo: string
  oaUrl: string
  /** 律所ID（OA 案件 GUID）：开票 / 归档页 / 用印本机直开的入参，见 api/oa-links.ts */
  oaGuid: string
  customTerms: string
  /** 列表副行：我方 / 对方 各取第一位 */
  parties: { client: string; other: string }
  /** 抽屉全量当事人（我方在前） */
  partiesAll: DealParty[]
  team: DealTeamMember[]
  primaryPhone: string
  /** 案件计数（明细按需加载，见 use-contract-cases） */
  caseCount: number
  work: DealReminder[]
  riskRate: number | string | null
  stages: string[]
  primary: string
  lawFirm: string
  totalReceived: string | null
  totalInvoiced: string | null
  unpaid: string | null
  payments: ContractPayment[]
  payRecords: ClientPaymentRecord[]
  supps: SupplementaryAgreement[]
}

/** 列表筛选状态（默认：在办 + 全部类目 + 全部收费）。cat/fee 存后端代码值，展示用 facets 的 label */
export interface WorkbenchFilter {
  status: '' | 'active' | 'archived' | 'unsigned'
  /** case_type 代码（civil/advisor/…），'' = 全部 */
  cat: string
  /** fee_mode 代码（FIXED/SEMI_RISK/…），'' = 全部 */
  fee: string
  q: string
}

/** facets 单项（生成物 ContractFacetCountOut）：value 供过滤参数、label 供展示 */
export type ContractFacetItem = Schemas['ContractFacetCountOut']

/** 分页列表响应（GET /contracts/contracts?page=N）：一页合同 + 总数 + 全库筛选计数。
 *  本页恒走 slim=true，items 用剔除归档材料的 slim 投影 ContractListItem */
export type ContractPageResponse = Omit<Schemas['ContractListPageOut'], 'items'> & {
  items: ContractListItem[]
}
