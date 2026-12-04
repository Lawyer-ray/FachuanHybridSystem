/**
 * 当事人库的纯函数层：文案、色、归一化、URL ⇄ 筛选。
 *
 * 与 `api.ts` 分开的理由：这些逻辑要被列表、详情、表单三处共用，且**必须能被
 * 单测直接打**（不渲染组件）。组件里再写一份文案表，三处必然漂。
 */

import type { PartyClientType, PartyListFilter, PartyListItem, PartySide } from './types'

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

/** 手机号/证件号脱敏：列表只露头尾，详情页再给全量（后端出参本身不脱敏，前端遮） */
export function maskPhone(phone: string): string {
  const p = phone.trim()
  if (p.length < 7) return p || '—'
  return `${p.slice(0, 3)}****${p.slice(-4)}`
}

export function maskIdNumber(idNumber: string | null): string {
  if (!idNumber) return '—'
  const v = idNumber.trim()
  if (v.length < 8) return v
  return `${v.slice(0, 6)}${'*'.repeat(Math.max(0, v.length - 10))}${v.slice(-4)}`
}

/** 空筛选的默认值：URL 里没参数时用它，避免每处各写一份默认 */
export const EMPTY_FILTER: PartyListFilter = {
  keyword: '',
  side: 'all',
  clientType: 'all',
  hasCases: false,
  onlyDuplicates: false,
  includeArchived: false,
  page: 1,
}

/** URLSearchParams → 筛选（非法值一律回落默认，不抛错：地址栏是用户可编辑的） */
export function filterFromSearch(params: URLSearchParams): PartyListFilter {
  const side = params.get('side')
  const type = params.get('client_type')
  const page = Number(params.get('page') ?? '1')
  return {
    keyword: params.get('q') ?? '',
    side: side === 'ours' || side === 'theirs' ? side : 'all',
    clientType:
      type === 'natural' || type === 'legal' || type === 'non_legal_org' ? type : 'all',
    hasCases: params.get('has') === 'cases',
    onlyDuplicates: params.get('dup') === '1',
    includeArchived: params.get('archived') === '1',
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
  if (filter.includeArchived) p.set('archived', '1')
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
  archived_at: '归档状态',
}
