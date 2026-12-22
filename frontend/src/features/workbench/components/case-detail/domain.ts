import { projectDetail } from '@/app/paths'
import { fmtMoney } from '../../domain'
import type { CaseListItem, DealCase } from '../../types'
import { legalStatusGroups } from '../deal-detail/detail-domain'

/**
 * 案件独立页（`/cases/:id`）的派生数据：把后端 `CaseOut` 投影成页面可用的行。
 * 只做纯计算，不碰查询与路由；页面与测试共用这一份口径。
 */

export interface CaseDetailLawyer {
  id: number
  name: string
  phone: string
}

/** 办案律师：`CaseOut.assignments[].lawyer_detail` 的姓名/电话投影（空名跳过） */
export function caseLawyers(raw: CaseListItem): CaseDetailLawyer[] {
  return (raw.assignments ?? []).flatMap((a) => {
    const detail = a.lawyer_detail
    const name = detail?.real_name || detail?.username || ''
    if (!name) return []
    return [{ id: detail?.id ?? a.lawyer ?? 0, name, phone: detail?.phone || '' }]
  })
}

export interface LinkedPartyPerson {
  name: string
  ours: boolean
  clientId: number | null
}

export interface LinkedPartyGroup {
  status: string
  people: LinkedPartyPerson[]
}

/**
 * 当事人按诉讼地位分组并补上 `clientId`（用于 `PartyLink` 打开当事人 360）。
 * 排序与「我方/对方」标记沿用 `legalStatusGroups`，这里只把 CaseListItem 里
 * `client_detail.id` 按「地位+姓名」回填，避免在页面里拆两份分组逻辑。
 */
export function linkedPartyGroups(raw: CaseListItem, dealCase: DealCase): LinkedPartyGroup[] {
  const ids = new Map<string, number | null>()
  for (const p of raw.parties ?? []) {
    const key = `${p.legal_status || '当事人'}|${p.client_detail?.name || ''}`
    ids.set(key, p.client_detail?.id ?? null)
  }
  return legalStatusGroups(dealCase).map((g) => ({
    status: g.status,
    people: g.people.map((p) => ({
      name: p.name,
      ours: p.ours,
      clientId: ids.get(`${g.status}|${p.name}`) ?? null,
    })),
  }))
}

/** 基本事实行（键 → 值）：空值不渲染；金额用 `fmtMoney`，案号全量逗号连接 */
export function caseFacts(raw: CaseListItem): Array<[string, string]> {
  const rows: Array<[string, string]> = []
  const add = (k: string, v: string | null | undefined) => {
    const s = (v ?? '').trim()
    if (s) rows.push([k, s])
  }
  add('当前阶段', raw.current_stage)
  add('案件状态', raw.status)
  add('案号', (raw.case_numbers ?? []).map((n) => n.number).filter(Boolean).join('、'))
  add('受理机构', (raw.supervising_authorities ?? []).map((a) => a.name).filter(Boolean).join('、'))
  add('收案日期', raw.start_date)
  add('生效日期', raw.effective_date)
  add('指定日期', raw.specified_date)
  add('案由', raw.cause_of_action)
  add('标的额', fmtMoney(raw.target_amount))
  add('保全金额', fmtMoney(raw.preservation_amount))
  add('建档编号', raw.filing_number)
  add('案组', [raw.group_name, raw.group_key].filter(Boolean).join(' · '))
  return rows
}

/**
 * 所属项目行的链接：有合同时指向项目详情；历史孤案（contract_id 为空）指向
 * 项目列表。空值兜底与 `projectDetail` / `caseDetail` 保持一致。
 */
export function projectLinkForCase(raw: CaseListItem): string {
  return raw.contract_id != null ? projectDetail(raw.contract_id) : '/projects'
}

/** 当前案件在项目内的其他案件（按收案日期序，排除自己）：用于「同项目其他案件」 */
export function siblingCases(raw: CaseListItem, siblings: DealCase[]): DealCase[] {
  return siblings.filter((c) => c.id !== raw.id)
}
