import { describe, expect, it } from 'vitest'

import type { CaseListItem, DealCase } from '../../types'
import { caseFacts, caseLawyers, linkedPartyGroups, projectLinkForCase, siblingCases } from './domain'

function makeRaw(over: Partial<CaseListItem> = {}): CaseListItem {
  return {
    id: 11,
    name: '某银行诉某公司借款合同纠纷',
    status: '在办',
    is_filed: true,
    filing_number: '2025_MS_HT_0031',
    case_type: 'civil',
    start_date: '2025-03-17',
    effective_date: null,
    specified_date: null,
    target_amount: '3200000',
    preservation_amount: '1600000',
    cause_of_action: '金融借款合同纠纷',
    current_stage: '一审',
    contract_id: 7,
    previous_case_id: null,
    group_key: '',
    group_name: '',
    parties: [
      {
        id: 1,
        case: 11,
        client: 1,
        legal_status: '原告',
        client_detail: { id: 1, name: '某银行', is_our_client: true, phone: null, address: null, id_number: null, legal_representative: null },
      },
      {
        id: 2,
        case: 11,
        client: 2,
        legal_status: '被告',
        client_detail: { id: 2, name: '某公司', is_our_client: false, phone: null, address: null, id_number: null, legal_representative: null },
      },
    ],
    assignments: [
      { id: 1, case: 11, lawyer: 9, lawyer_detail: { id: 9, username: 'hs', real_name: '黄某', phone: '138' } },
    ],
    logs: [],
    case_numbers: [{ id: 1, number: '（2025）粤0605民初1234号', remarks: '', created_at: '2025-04-02T00:00:00Z' }], // privacy-allow 虚构案号
    supervising_authorities: [
      { id: 1, name: '佛山市南海区人民法院', authority_type: 'trial', authority_type_display: '法院', created_at: '2025-03-17T00:00:00Z' },
    ],
    chats: [],
    contacts: [],
    ...over,
  }
}

function makeDealCase(over: Partial<DealCase> = {}): DealCase {
  return {
    id: 11, name: '某银行诉某公司借款合同纠纷', proc: '一审', prev: null, groupKey: '', groupName: '', ref: '',
    numbers: [], st: '', done: false, auth: '', auths: [], cause: '', target: null, preserv: null,
    from: '', partyRows: [], parties: [], logs: [], logReminders: [], contacts: [],
    ...over,
  }
}

describe('caseLawyers', () => {
  it('从 assignments.lawyer_detail 取姓名与电话，空名跳过', () => {
    const raw = makeRaw({
      assignments: [
        { id: 1, case: 11, lawyer: 9, lawyer_detail: { id: 9, username: 'hs', real_name: '黄某', phone: '138' } },
        { id: 2, case: 11, lawyer: 10, lawyer_detail: { id: 10, username: '', real_name: null, phone: null } },
        { id: 3, case: 11, lawyer: 11, lawyer_detail: { id: 11, username: 'zhao', real_name: null, phone: null } },
      ],
    })
    expect(caseLawyers(raw)).toEqual([
      { id: 9, name: '黄某', phone: '138' },
      { id: 11, name: 'zhao', phone: '' },
    ])
  })

  it('assignments 缺失或不合法时返回空数组', () => {
    expect(caseLawyers(makeRaw({ assignments: [] }))).toEqual([])
    expect(caseLawyers(makeRaw({ assignments: undefined as never }))).toEqual([])
  })
})

describe('linkedPartyGroups', () => {
  it('沿用 legalStatusGroups 排序，并按「地位|姓名」回填 clientId', () => {
    const dealCase = makeDealCase({
      parties: [
        { status: '被告', name: '某公司', ours: false },
        { status: '原告', name: '某银行', ours: true },
      ],
    })
    expect(linkedPartyGroups(makeRaw(), dealCase)).toEqual([
      { status: '原告', people: [{ name: '某银行', ours: true, clientId: 1 }] },
      { status: '被告', people: [{ name: '某公司', ours: false, clientId: 2 }] },
    ])
  })

  it('当事人缺 client_detail.id 时 clientId 为 null（PartyLink 退化成纯文本）', () => {
    const raw = makeRaw({
      parties: [{ id: 1, case: 11, client: 1, legal_status: '原告', client_detail: { name: '某银行', is_our_client: true } as never }],
    })
    const dealCase = makeDealCase({ parties: [{ status: '原告', name: '某银行', ours: true }] })
    expect(linkedPartyGroups(raw, dealCase)[0]!.people[0]!.clientId).toBeNull()
  })
})

describe('caseFacts', () => {
  it('按固定顺序列出非空事实，金额走 fmtMoney', () => {
    expect(caseFacts(makeRaw())).toEqual([
      ['当前阶段', '一审'],
      ['案件状态', '在办'],
      ['案号', '（2025）粤0605民初1234号'], // privacy-allow 虚构案号
      ['受理机构', '佛山市南海区人民法院'],
      ['收案日期', '2025-03-17'],
      ['案由', '金融借款合同纠纷'],
      ['标的额', '¥3,200,000'],
      ['保全金额', '¥1,600,000'],
      ['建档编号', '2025_MS_HT_0031'],
    ])
  })

  it('空值字段不渲染（不出现空标签）', () => {
    const rows = caseFacts(
      makeRaw({
        case_numbers: [],
        supervising_authorities: [],
        start_date: '',
        cause_of_action: '',
        target_amount: null,
        preservation_amount: null,
        filing_number: null,
        current_stage: null,
        status: '',
      }),
    )
    expect(rows).toEqual([])
  })

  it('案组名与案组 key 以 · 拼接', () => {
    const rows = caseFacts(makeRaw({ group_name: '某系列案', group_key: 'G-1' }))
    expect(rows).toContainEqual(['案组', '某系列案 · G-1'])
  })
})

describe('projectLinkForCase / siblingCases', () => {
  it('有合同 → 项目详情；孤案 → 项目列表', () => {
    expect(projectLinkForCase(makeRaw({ contract_id: 7 }))).toBe('/projects/7')
    expect(projectLinkForCase(makeRaw({ contract_id: null }))).toBe('/projects')
  })

  it('同项目其他案件排除自己', () => {
    const siblings = [makeDealCase({ id: 11 }), makeDealCase({ id: 12 }), makeDealCase({ id: 13 })]
    expect(siblingCases(makeRaw({ id: 11 }), siblings).map((c) => c.id)).toEqual([12, 13])
  })
})
