/**
 * 当事人库的纯函数层：文案、色、归一化、URL ⇄ 筛选。
 *
 * 与 `api.ts` 分开的理由：这些逻辑要被列表、详情、表单三处共用，且**必须能被
 * 单测直接打**（不渲染组件）。组件里再写一份文案表，三处必然漂。
 */

import type { PartyClientType, PartyListFilter, PartyListItem, PartyListSort, PartySide } from './types'

export const SIDE_LABEL: Record<PartySide, string> = { ours: '我方', theirs: '对方' }

export const CLIENT_TYPE_LABEL: Record<PartyClientType, string> = {
  natural: '自然人',
  legal: '法人',
  non_legal_org: '非法人组织',
}

/** 证件状态 → 文案与色：与后端 `identity_doc_status` 枚举一一对应 */
export const DOC_STATUS: Record<
  PartyListItem['identity_doc_status'],
  { label: string; tone: 'ok' | 'warn' | 'mute' }
> = {
  complete: { label: '齐全', tone: 'ok' },
  expiring: { label: '临期', tone: 'warn' },
  none: { label: '无证件', tone: 'mute' },
}

/** 保留头尾、中段遮成 *：头尾不会覆盖整串，任何长度都至少遮一位 */
function maskKeepEdges(value: string, head: number, tail: number): string {
  const safeTail = Math.min(tail, Math.max(0, value.length - 1))
  const safeHead = Math.min(head, Math.max(0, value.length - safeTail - 1))
  const stars = value.length - safeHead - safeTail
  return `${value.slice(0, safeHead)}${'*'.repeat(stars)}${safeTail ? value.slice(-safeTail) : ''}`
}

/** 手机号/证件号脱敏：列表只露头尾，详情页再给全量。
 * 列表后端已脱敏；前端遮罩保留为展示兜底，对已含 `*` 的值原样返回（幂等）。 */
export function maskPhone(phone: string): string {
  const p = phone.trim()
  if (!p) return '—'
  if (p.includes('*')) return p
  if (p.length >= 11) return `${p.slice(0, 3)}****${p.slice(-4)}`
  return maskKeepEdges(p, 2, 2)
}

export function maskIdNumber(idNumber: string | null): string {
  if (!idNumber) return '—'
  const v = idNumber.trim()
  if (!v) return v
  if (v.includes('*')) return v
  if (v.length >= 12) return `${v.slice(0, 6)}${'*'.repeat(v.length - 10)}${v.slice(-4)}`
  return maskKeepEdges(v, 2, 2)
}

/** 空筛选的默认值：URL 里没参数时用它，避免每处各写一份默认 */
/** 排序白名单：地址栏里的值只能落在这几个里，未知值一律回默认（地址栏是用户可编辑的） */
const SORTS: PartyListSort[] = ['updated_desc', 'updated_asc', 'case_desc', 'name_asc']
/** 每页条数白名单：50 是默认（20 行一页对一个几百人的库等于十几次翻页） */
const PAGE_SIZES = [20, 50, 100]
export const DEFAULT_PAGE_SIZE = 50

export const EMPTY_FILTER: PartyListFilter = {
  keyword: '',
  side: 'all',
  clientType: 'all',
  hasCases: false,
  onlyDuplicates: false,
  sort: 'updated_desc',
  pageSize: DEFAULT_PAGE_SIZE,
  page: 1,
}

/** URLSearchParams → 筛选（非法值一律回落默认，不抛错：地址栏是用户可编辑的） */
export function filterFromSearch(params: URLSearchParams): PartyListFilter {
  const side = params.get('side')
  const type = params.get('client_type')
  const page = Number(params.get('page') ?? '1')
  const sort = params.get('sort')
  const size = Number(params.get('size') ?? DEFAULT_PAGE_SIZE)
  return {
    keyword: params.get('q') ?? '',
    side: side === 'ours' || side === 'theirs' ? side : 'all',
    clientType:
      type === 'natural' || type === 'legal' || type === 'non_legal_org' ? type : 'all',
    hasCases: params.get('has') === 'cases',
    onlyDuplicates: params.get('dup') === '1',
    sort: SORTS.includes(sort as PartyListSort) ? (sort as PartyListSort) : 'updated_desc',
    pageSize: PAGE_SIZES.includes(size) ? size : DEFAULT_PAGE_SIZE,
    page: Number.isFinite(page) && page > 0 ? Math.floor(page) : 1,
  }
}

/** 筛选 → URLSearchParams：默认值不写进地址栏，保持链接干净可读 */
export function searchFromFilter(filter: PartyListFilter): URLSearchParams {
  const p = new URLSearchParams()
  if (filter.keyword.trim()) p.set('q', filter.keyword.trim())
  if (filter.side !== 'all') p.set('side', filter.side)
  if (filter.clientType !== 'all') p.set('client_type', filter.clientType)
  if (filter.hasCases) p.set('has', 'cases')
  if (filter.onlyDuplicates) p.set('dup', '1')
  if (filter.sort !== 'updated_desc') p.set('sort', filter.sort)
  if (filter.pageSize !== DEFAULT_PAGE_SIZE) p.set('size', String(filter.pageSize))
  if (filter.page > 1) p.set('page', String(filter.page))
  return p
}

/** 档案字段 → 中文名：历史 tab 与「影响面」提示共用 */
export const FIELD_LABEL: Record<string, string> = {
  name: '姓名',
  phone: '电话',
  address: '住址',
  client_type: '主体类型',
  id_number: '证件号',
  legal_representative: '法定代表人',
  legal_representative_id_number: '法定代表人证件号',
  is_our_client: '阵营',
}

/**
 * 关联面里后端只回代码值（`role` / `case_type` / `status` / `legal_status`），
 * 中文表在这里补。**与 `workbench/contract-enums.ts` 同源**——那份不能直接 import
 * （仓库红线：禁止 feature 之间互相 import），所以这里只复制关联面用到的最小集合。
 * 后端枚举变了，两处都要动；页面上一旦出现裸代码，就是这里漏了一行。
 */
export const PARTY_ROLE_LABEL: Record<string, string> = {
  PRINCIPAL: '委托人',
  BENEFICIARY: '受益人',
  OPPOSING: '对方当事人',
}

/** 项目类型（后端 `CaseType`） */
export const CASE_TYPE_LABEL: Record<string, string> = {
  civil: '民商事',
  criminal: '刑事',
  administrative: '行政',
  labor: '劳动仲裁',
  intl: '商事仲裁',
  special: '专项服务',
  advisor: '常法顾问',
}

/** 项目状态（后端 `ContractStatus`） */
export const CONTRACT_STATUS_LABEL: Record<string, string> = {
  unsigned: '未盖章',
  active: '在办',
  archived: '已归档',
}

/** 子项目状态（后端 `CaseStatus`） */
export const CASE_STATUS_LABEL: Record<string, string> = {
  active: '在办',
  closed: '已结案',
}

/** 诉讼地位（后端 `LegalStatus`） */
export const LEGAL_STATUS_LABEL: Record<string, string> = {
  plaintiff: '原告',
  defendant: '被告',
  third: '第三人',
  applicant: '申请人',
  respondent: '被申请人',
  criminal_defendant: '被告人',
  victim: '被害人',
  appellant: '上诉人',
  appellee: '被上诉人',
  orig_plaintiff: '原审原告',
  orig_defendant: '原审被告',
  orig_third: '原审第三人',
}

/**
 * 删除阻断项的中文名。**不用后端给的 `label`**：后端说的是数据表口径
 * （合同 / 案件），而界面已经统一成项目 / 子项目，两套词同时出现会让人以为是两件事。
 */
export const BLOCKER_LABEL: Record<string, string> = {
  contract: '项目',
  case: '子项目',
  supplementary: '补充协议',
  gsxt: '企查报告任务',
  clue: '财产线索',
}

/** 代码值 → 中文；查不到时原样返回代码，宁可露出英文也不静默吞掉 */
export function labelOf(map: Record<string, string>, code: string | null | undefined): string {
  if (!code) return ''
  return map[code] ?? code
}
