import { describe, expect, it } from 'vitest'

import type { ContractReminder, DealCase, ReminderOut, WorkbenchDeal } from '../../../types'
import {
  buildDeadlines,
  contactGroups,
  dueDays,
  dueLabel,
  dueTone,
  dueToneLabel,
  feeStats,
  moneyRows,
  nearestDeadline,
  railFacts,
  railParties,
} from './rail-domain'

const TODAY = new Date(2026, 9, 18) // 2026-10-18

function makeCase(over: Partial<DealCase> = {}): DealCase {
  return {
    id: 1,
    name: '案件',
    proc: '一审',
    prev: null,
    groupKey: '',
    groupName: '',
    ref: '',
    numbers: [],
    st: '在办',
    done: false,
    auth: '',
    auths: [],
    cause: '',
    target: null,
    preserv: null,
    from: '',
    partyRows: [],
    parties: [],
    logs: [],
    logReminders: [],
    contacts: [],
    ...over,
  }
}

function makeDeal(over: Partial<WorkbenchDeal> = {}): WorkbenchDeal {
  return {
    id: 7,
    lit: true,
    caseType: 'civil',
    client: '某银行与某公司金融借款合同纠纷诉讼委托合同',
    ctype: '民商事',
    no: '',
    amount: '¥50,000',
    amountNum: 50000,
    fee: '半风险',
    from: '',
    to: '',
    daysLeft: null,
    status: 'active',
    statusLabel: '在办',
    specified: '',
    isFiled: true,
    filingNo: '2025_MS_HT_0031',
    oaUrl: '',
    oaGuid: '',
    customTerms: '',
    parties: { client: '某银行', other: '某公司' },
    partiesAll: [
      { name: '某银行', role: '委托人', idno: '', legalRep: '', phone: '', address: '', ours: true },
      { name: '某公司', role: '对方当事人', idno: '', legalRep: '', phone: '', address: '', ours: false },
      { name: '某五金', role: '对方当事人', idno: '', legalRep: '', phone: '', address: '', ours: false },
    ],
    team: [],
    primaryPhone: '',
    caseCount: 2,
    work: [],
    riskRate: 8,
    stages: [],
    primary: '黄崧',
    lawFirm: '',
    totalReceived: '¥50,000',
    totalInvoiced: null,
    unpaid: null,
    payments: [],
    payRecords: [],
    supps: [],
    ...over,
  }
}

function lite(id: number, due: string, over: Partial<ContractReminder> = {}): ContractReminder {
  return {
    id,
    reminder_type: 'other',
    reminder_type_label: '其他',
    content: '提醒 ' + id,
    due_at: due,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    ...over,
  }
}

function full(id: number, due: string, over: Partial<ReminderOut> = {}): ReminderOut {
  return {
    id,
    reminder_type: 'hearing',
    reminder_type_label: '开庭',
    content: '开庭 ' + id,
    due_at: due,
    is_completed: false,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    ...over,
  }
}

describe('右栏', () => {
  it('buildDeadlines：三源合流、过期剔除、已完成剔除、今日标红、按到期升序、scope 归属程序', () => {
    const chain = [
      makeCase({ id: 1, proc: '一审', done: true, logReminders: [lite(11, '2026-10-25T00:00:00+08:00', { content: '续封' })] }),
      makeCase({ id: 2, proc: '二审' }),
    ]
    const out = buildDeadlines(
      [lite(1, '2026-10-20T09:30:00+08:00', { content: '合同直挂' }), lite(2, '2026-10-01T00:00:00+08:00', { content: '已过期' })],
      chain,
      [
        full(21, '2026-10-18T09:30:00+08:00', { case: 2, content: '今天开庭' }),
        full(22, '2026-11-01T00:00:00+08:00', { case: 2, is_completed: true }),
        full(23, '2026-12-01T00:00:00+08:00', { case: 99, content: '孤儿案件' }),
      ],
      TODAY,
    )
    expect(out.map((d) => [d.key, d.due, d.daysLeft, d.today, d.scope, d.content])).toEqual([
      ['r21', '2026-10-18', 0, true, '二审', '今天开庭'],
      ['r1', '2026-10-20', 2, false, '委托', '合同直挂'],
      ['r11', '2026-10-25', 7, false, '一审', '续封'],
      ['r23', '2026-12-01', 44, false, '案件', '孤儿案件'],
    ])
  })

  it('buildDeadlines：同一 id 多源出现只保留首个', () => {
    const r = lite(5, '2026-10-20T00:00:00Z')
    const out = buildDeadlines([r], [makeCase({ logReminders: [r] })], [], TODAY)
    expect(out).toHaveLength(1)
    expect(out[0]!.scope).toBe('委托')
  })

  it('dueLabel：同年月-日、跨年全日期', () => {
    expect(dueLabel('2026-10-20', TODAY)).toBe('10-20')
    expect(dueLabel('2028-01-05', TODAY)).toBe('2028-01-05')
  })

  it('dueTone：今天 / 3 天内 / 7 天内 / 逾期 / 远未来五档，标签说人话', () => {
    expect(dueTone('2026-10-18', TODAY)).toBe('today')
    expect(dueTone('2026-10-18', '2026-10-18')).toBe('today')
    expect(dueToneLabel('today', 0)).toBe('今天到期')

    expect(dueTone('2026-10-19', TODAY)).toBe('soon3')
    expect(dueTone('2026-10-21', TODAY)).toBe('soon3')
    expect(dueTone('2026-10-22', TODAY)).toBe('soon7')
    expect(dueTone('2026-10-25', TODAY)).toBe('soon7')
    expect(dueTone('2026-10-26', TODAY)).toBe('later')
    expect(dueTone('2027-01-05', TODAY)).toBe('later')
    expect(dueToneLabel('soon3', 3)).toBe('3 天后')
    expect(dueToneLabel('soon7', 7)).toBe('7 天后')
    expect(dueToneLabel('later', 44)).toBe('44 天后')

    expect(dueTone('2026-10-15', TODAY)).toBe('overdue')
    expect(dueTone('2026-10-17', TODAY)).toBe('overdue')
    expect(dueToneLabel('overdue', -3)).toBe('已逾期 3 天')
  })

  it('dueTone：坏日期 / 非法 today 回落 later（不抛错、不标红）', () => {
    expect(dueTone('abc-def-ghi', TODAY)).toBe('later')
    expect(dueTone('', TODAY)).toBe('later')
    expect(dueTone('2026-13-40', TODAY)).toBe('later')
    expect(dueTone('2026-10-18', 'not-a-date')).toBe('later')
    expect(dueTone('2026-10-18', new Date('invalid'))).toBe('later')
    expect(dueDays('2026-10-18', '2026-10-18')).toBe(0)
    expect(dueDays('2026-10-18', 'bad')).toBeNull()
  })

  it('nearestDeadline：未完成里最近一条，逾期（负天数）排最前，同级按日期与 id 稳定破平', () => {
    const items = [
      { id: 'r-later', content: '远未来', due: '2026-11-20' },
      { id: 'r-soon7', content: '七天内', due: '2026-10-24' },
      { id: 'r-overdue', content: '已逾期', due: '2026-10-15' },
      { id: 'r-today', content: '今天到期', due: '2026-10-18' },
      { id: 'r-soon3', content: '三天内', due: '2026-10-20' },
    ]
    expect(nearestDeadline(items, TODAY)).toEqual({
      id: 'r-overdue',
      content: '已逾期',
      due: '2026-10-15',
      days: -3,
      tone: 'overdue',
    })
    // 去掉逾期后：今天 → soon3 → soon7 → later 逐级暴露
    const noOverdue = items.filter((x) => x.id !== 'r-overdue')
    expect(nearestDeadline(noOverdue, TODAY)).toMatchObject({ id: 'r-today', days: 0, tone: 'today' })
    expect(nearestDeadline(noOverdue.filter((x) => x.due !== '2026-10-18'), TODAY)).toMatchObject({
      id: 'r-soon3',
      days: 2,
      tone: 'soon3',
    })
    expect(
      nearestDeadline(noOverdue.filter((x) => x.due > '2026-10-22'), TODAY),
    ).toMatchObject({ id: 'r-soon7', days: 6, tone: 'soon7' })
    expect(nearestDeadline([items[0]!], TODAY)).toMatchObject({ id: 'r-later', days: 33, tone: 'later' })
  })

  it('nearestDeadline：过滤已完成（is_completed / completed）、跳过坏日期、空数组返回 null', () => {
    expect(nearestDeadline([], TODAY)).toBeNull()
    const out = nearestDeadline(
      [
        { id: 1, content: '已完成', due: '2026-10-18', is_completed: true },
        { key: 'r2', content: '已完成旧旗帜', due: '2026-10-18', completed: true },
        { key: 'r3', content: '坏日期', due: 'abc-def-ghi' },
        { key: 'r4', content: '真正最近', due: '2026-10-19T09:00:00+08:00' },
      ],
      TODAY,
    )
    expect(out).toEqual({ id: 'r4', content: '真正最近', due: '2026-10-19', days: 1, tone: 'soon3' })
    expect(nearestDeadline([{ id: 'x', content: '全完成', due: '2026-10-18', is_completed: true }], TODAY)).toBeNull()
  })

  it('contactGroups：按机构分组，缺机构回落案件审理机构再回落程序名', () => {
    const row = (name: string, authority: string) => ({ name, role: '书记员', phone: '', note: '', stage: '', authority, address: '' })
    const groups = contactGroups([
      makeCase({ id: 1, proc: '一审', auth: '南海法院', contacts: [row('陈', '南海法院'), row('李', '')] }),
      makeCase({ id: 2, proc: '二审', auth: '', contacts: [row('梁', '佛山中院'), row('何', '')] }),
    ])
    expect(groups.map((g) => [g.group, g.rows.map((r) => r.name)])).toEqual([
      ['南海法院', ['陈', '李']],
      ['佛山中院', ['梁']],
      ['二审', ['何']],
    ])
  })

  it('moneyRows：标的/保全取链上首个有值案件，费用拼收费方式，空值不出行；已收/未收移交给统计条', () => {
    const rows = moneyRows(makeDeal(), [makeCase({ target: null }), makeCase({ id: 2, target: 3200000, preserv: 1600000 })])
    expect(rows).toEqual([
      ['标的额', '¥3,200,000'],
      ['保全金额', '¥1,600,000'],
      ['律师费', '¥50,000 · 半风险'],
      ['风险比例', '8%'],
    ])
    expect(moneyRows(makeDeal({ amount: null, fee: '', riskRate: null, totalReceived: null }), [])).toEqual([])
    // 没填金额只有收费方式：标签改「收费方式」，不把方式冒充成律师费数值
    expect(moneyRows(makeDeal({ amount: null, fee: '固定收费', riskRate: null, totalReceived: null }), [])).toEqual([
      ['收费方式', '固定收费'],
    ])
  })

  it('feeStats：已收/已开票为 0 也显式给 ¥0（0 与没显示对财务含义不同）；未收依赖合同额', () => {
    expect(feeStats(makeDeal())).toEqual({ received: '¥50,000', invoiced: '¥0', unpaid: null })
    expect(feeStats(makeDeal({ unpaid: '¥50,000' }))).toEqual({
      received: '¥50,000',
      invoiced: '¥0',
      unpaid: '¥50,000',
    })
    // 无任何收款：已收也是显式 ¥0
    expect(feeStats(makeDeal({ totalReceived: null }))).toEqual({ received: '¥0', invoiced: '¥0', unpaid: null })
  })

  it('railFacts：抽屉同款要素去掉同卡重复的收费方式 / 风险比例 / 代理阶段，其余保留', () => {
    const facts = railFacts(makeDeal({ specified: '2025-03-01', from: '2025-03-12', stages: ['一审', '二审'], no: 'OA-1' }))
    const keys = facts.map(([k]) => k)
    expect(keys).not.toContain('收费方式')
    expect(keys).not.toContain('风险比例')
    expect(keys).not.toContain('代理阶段')
    expect(keys).toEqual(expect.arrayContaining(['指定日期', '签订日期', '建档编号', 'OA 编号']))
  })

  it('railParties：我方在前，firstOther 指向首个对方（全是我方 / 全是对方时为 -1 或 0）', () => {
    const { rows, firstOther } = railParties(makeDeal())
    expect(rows.map((p) => [p.name, p.ours])).toEqual([
      ['某银行', true],
      ['某公司', false],
      ['某五金', false],
    ])
    expect(firstOther).toBe(1)
    expect(railParties(makeDeal({ partiesAll: [] })).firstOther).toBe(-1)
    expect(
      railParties(makeDeal({ partiesAll: [{ name: '甲', role: '对方', idno: '', legalRep: '', phone: '', address: '', ours: false }] })).firstOther,
    ).toBe(0)
  })
})
