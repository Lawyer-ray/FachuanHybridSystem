import { describe, expect, it } from 'vitest'

import type { ServiceItem } from '../../ServiceItemStream'
import {
  buildRenewSuggestion,
  itemTally,
  monthCounts,
  serviceTerm,
  termMonths,
  type ItemTally,
  type TermProgress,
} from './advisor-domain'

/**
 * 常年顾问口径单测。
 *
 * 每个用例都刻意用**真实合同会出现的数据**（跨年常法、没填到期日的框架协议、
 * 已过期未归档的旧合同），因为这一屏的全部价值就是「数字别骗人」：
 * 合同缺一个字段时必须出空态，而不是退回到某个默认值继续算。
 */

const TODAY = '2026-11-28'

/** 造一条事项：只关心日期与状态，其余字段按扫描结果的真实形状填 */
function item(date: string, status: ServiceItem['status'] = 'done', title = '事项'): ServiceItem {
  return {
    date,
    kind: '咨询',
    title,
    status,
    subpath: `2-办案/${date}-${title}`,
    fileCount: status === 'done' ? 2 : 0,
  }
}

describe('serviceTerm', () => {
  it('跨年常法：按起止日算总天数与剩余天数', () => {
    const t = serviceTerm('2026-01-01', '2026-12-31', TODAY)!
    expect(t.contractDays).toBe(364)
    expect(t.usedDays).toBe(331)
    expect(t.remainDays).toBe(33)
    expect(t.expired).toBe(false)
    expect(t.notStarted).toBe(false)
    expect(t.pct).toBe(91)
  })

  it('起始日早于今天、到期日已过 → expired 且剩余 0（不给负数）', () => {
    const t = serviceTerm('2025-01-01', '2025-12-31', TODAY)!
    expect(t.expired).toBe(true)
    expect(t.remainDays).toBe(0)
    expect(t.usedDays).toBe(t.contractDays)
    expect(t.pct).toBe(100)
  })

  it('起止日在未来 → notStarted 且已用 0', () => {
    const t = serviceTerm('2027-01-01', '2027-12-31', TODAY)!
    expect(t.notStarted).toBe(true)
    expect(t.usedDays).toBe(0)
    expect(t.pct).toBe(0)
  })

  it('今天正好是到期日 → 用满但不标已过期', () => {
    const t = serviceTerm('2026-11-01', '2026-11-28', TODAY)!
    expect(t.contractDays).toBe(27)
    expect(t.usedDays).toBe(27)
    expect(t.expired).toBe(false)
  })

  it('缺到期日 / 缺起始日 / 起止颠倒 → null（不编一个默认值顶上）', () => {
    expect(serviceTerm('2026-05-06', '', TODAY)).toBeNull()
    expect(serviceTerm('', '2027-05-05', TODAY)).toBeNull()
    expect(serviceTerm('2027-01-01', '2026-01-01', TODAY)).toBeNull()
    expect(serviceTerm('不是日期', '2027-01-01', TODAY)).toBeNull()
  })
})

describe('termMonths / monthCounts', () => {
  it('首尾不足整月也算：04-28 起、次年 04-27 止 = 13 个月键', () => {
    const months = termMonths('2026-04-28', '2027-04-27')
    expect(months[0]).toBe('2026-04')
    expect(months.at(-1)).toBe('2027-04')
    expect(months).toHaveLength(13)
  })

  it('合同没填日期 → 退化成「事项里出现过的月份」，按时间升序', () => {
    const bars = monthCounts([item('2026-11-12'), item('2026-10-02'), item('2026-11-20')], [])
    expect(bars.map((b) => b.month)).toEqual(['2026-10', '2026-11'])
    expect(bars.map((b) => b.count)).toEqual([1, 2])
  })

  it('按峰值归一：峰值月 ratio=1，空月 ratio=0（不是 0.02，避免看不出「这个月啥也没做」）', () => {
    const bars = monthCounts(
      [item('2026-11-12'), item('2026-11-20'), item('2026-12-01')],
      ['2026-11', '2026-12', '2027-01'],
    )
    expect(bars.map((b) => b.count)).toEqual([2, 1, 0])
    expect(bars[0]!.ratio).toBe(1)
    expect(bars[1]!.ratio).toBe(0.5)
    expect(bars[2]!.ratio).toBe(0)
  })

  it('没有事项也没有月份 → 空数组（组件出空态）', () => {
    expect(monthCounts([], [])).toEqual([])
  })

  it('异常长的服务期被截到 120 个月，不把柱子画成一根针', () => {
    expect(termMonths('1990-01-01', '2099-12-31')).toHaveLength(120)
  })
})

describe('itemTally', () => {
  it('按 status 分交付/待交付，交付率四舍五入', () => {
    const t = itemTally([item('2026-11-01'), item('2026-11-02'), item('2026-11-03', 'doing')])
    expect(t.total).toBe(3)
    expect(t.delivered).toBe(2)
    expect(t.doing).toBe(1)
    expect(t.deliveredPct).toBe(67)
  })

  it('无事项 → 全 0，不除零', () => {
    const t = itemTally([])
    expect(t).toEqual({ total: 0, delivered: 0, doing: 0, deliveredPct: 0, latest: null })
  })

  it('latest 取第一条带日期的（调用方已按日期倒序传入）', () => {
    const t = itemTally([item('2026-11-12', 'done', '起草律师函'), item('2026-10-01')])
    expect(t.latest?.title).toBe('起草律师函')
  })
})

describe('buildRenewSuggestion', () => {
  const term = (remainDays: number, expired = false): TermProgress => ({
    contractDays: 365,
    usedDays: 365 - remainDays,
    remainDays,
    pct: Math.round(((365 - remainDays) / 365) * 100),
    expired,
    notStarted: false,
  })
  const tally = (total: number, delivered: number): ItemTally => ({
    total,
    delivered,
    doing: total - delivered,
    deliveredPct: total > 0 ? Math.round((delivered / total) * 100) : 0,
    latest: total > 0 ? item('2026-11-12') : null,
  })

  it('合同没有到期日 → null（剩余天数算不出来，续签就是猜）', () => {
    expect(buildRenewSuggestion({ term: null, tally: tally(3, 3), baseFee: 60000, endDate: '' })).toBeNull()
  })

  it('窗口外 + 交付率高 → 原价续签，系数 1.1', () => {
    const s = buildRenewSuggestion({ term: term(200), tally: tally(10, 9), baseFee: 60000, endDate: '2027-06-16' })!
    expect(s.verdict).toBe('renew')
    expect(s.factor).toBe(1.1)
    expect(s.suggestedFee).toBe(66000)
    expect(s.signals.find((x) => x.key === 'term')!.tone).toBe('green')
  })

  it('进入 90 天窗口 + 交付率 ≥ 80% → 调价续签', () => {
    const s = buildRenewSuggestion({ term: term(60), tally: tally(10, 9), baseFee: 60000, endDate: '2027-01-27' })!
    expect(s.verdict).toBe('renegotiate')
    expect(s.factor).toBe(1.2)
    expect(s.suggestedFee).toBe(72000)
    expect(s.signals.find((x) => x.key === 'term')!.tone).toBe('yellow')
  })

  it('30 天内 → 该信号变红，但仍按调价续签', () => {
    const s = buildRenewSuggestion({ term: term(12), tally: tally(10, 10), baseFee: 60000, endDate: '2026-12-10' })!
    expect(s.signals.find((x) => x.key === 'term')!.tone).toBe('red')
    expect(s.verdict).toBe('renegotiate')
  })

  it('交付率 < 60% → 暂缓续签且不涨价', () => {
    const s = buildRenewSuggestion({ term: term(200), tally: tally(10, 3), baseFee: 60000, endDate: '2027-06-16' })!
    expect(s.verdict).toBe('hold')
    expect(s.factor).toBe(1)
    expect(s.suggestedFee).toBe(60000)
  })

  it('一项事项都没有 → 暂缓续签（服务没跑起来，不能按原价续）', () => {
    const s = buildRenewSuggestion({ term: term(200), tally: tally(0, 0), baseFee: 60000, endDate: '2027-06-16' })!
    expect(s.verdict).toBe('hold')
    expect(s.signals.find((x) => x.key === 'delivery')!.value).toBe('0%')
  })

  it('已过期 → 调价续签，信号读数写「已到期」而不是负数天数', () => {
    const s = buildRenewSuggestion({ term: term(0, true), tally: tally(6, 5), baseFee: 60000, endDate: '2026-11-01' })!
    expect(s.verdict).toBe('renegotiate')
    expect(s.signals.find((x) => x.key === 'term')!.value).toBe('已到期')
  })

  it('合同没填金额 → 不给报价金额（null），系数照给', () => {
    const s = buildRenewSuggestion({ term: term(200), tally: tally(10, 9), baseFee: null, endDate: '2027-06-16' })!
    expect(s.suggestedFee).toBeNull()
    expect(s.factor).toBe(1.1)
  })
})
