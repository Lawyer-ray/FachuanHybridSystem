/**
 * 智能粘贴解析器单测（从 backend/apps/finance/static/finance/js/lpr-parse.test.mjs
 * 的 12 个用例原样移植，数字全部为虚构示例）。
 */
import { describe, expect, it } from 'vitest'

import { parseInterestClaimText } from './lpr-parse'

describe('parseInterestClaimText', () => {
  it('完整句：LPR 1年期 1.5倍 + 暂计截止日', () => {
    const r = parseInterestClaimText(
      '判令被告支付逾期付款利息（以100,000.00元为基数，自2025年1月1日起至实际清偿之日止，按全国银行间同业拆借中心公布的一年期贷款市场报价利率的1.5倍计算，暂计至2025年12月31日）',
    )
    expect(r.principal).toBe('100000.00')
    expect(r.start_date).toBe('2025-01-01')
    expect(r.end_date).toBe('2025-12-31')
    expect(r.rate_mode).toBe('lpr')
    expect(r.rate_type).toBe('1y')
    expect(r.multiplier).toBe(1.5)
    expect(r.matched.principal).toBe(true)
    expect(r.matched.start_date).toBe(true)
    expect(r.matched.end_date).toBe(true)
    expect(r.matched.rate).toBe(true)
  })

  it('本金：空格千分位无小数 → 补两位小数', () => {
    const r = parseInterestClaimText('以 50,000 元为基数')
    expect(r.principal).toBe('50000.00')
    expect(r.matched.principal).toBe(true)
  })

  it('本金：无千分位金额', () => {
    const r = parseInterestClaimText('以305998.55元为基数')
    expect(r.principal).toBe('305998.55')
  })

  it('日期：斜杠格式且带止', () => {
    const r = parseInterestClaimText('自2025/1/5起至2025/3/5止')
    expect(r.start_date).toBe('2025-01-05')
    expect(r.end_date).toBe('2025-03-05')
    expect(r.matched.start_date).toBe(true)
    expect(r.matched.end_date).toBe(true)
  })

  it('五年期 LPR 默认倍数 1', () => {
    const r = parseInterestClaimText('按五年期LPR计算')
    expect(r.rate_mode).toBe('lpr')
    expect(r.rate_type).toBe('5y')
    expect(r.multiplier).toBe(1)
    expect(r.matched.rate).toBe(true)
  })

  it('日万分之五（中文数字）', () => {
    const r = parseInterestClaimText('按日万分之五计算')
    expect(r.rate_mode).toBe('custom')
    expect(r.custom_rate_unit).toBe('permyriad')
    expect(r.custom_rate_value).toBe(5)
  })

  it('按年利率 6%', () => {
    const r = parseInterestClaimText('按年利率6%计算')
    expect(r.rate_mode).toBe('custom')
    expect(r.custom_rate_unit).toBe('percent')
    expect(r.custom_rate_value).toBe(6)
  })

  it('迟延履行加倍部分债务利息', () => {
    const r = parseInterestClaimText('迟延履行期间的加倍部分债务利息')
    expect(r.rate_mode).toBe('delay')
    expect(r.matched.rate).toBe(true)
  })

  it('只有金额没日期：产生警告且不抛错', () => {
    const r = parseInterestClaimText('以100,000.00元为基数')
    expect(r.principal).toBe('100000.00')
    expect(r.start_date).toBeNull()
    expect(r.end_date).toBeNull()
    expect(r.warnings.length).toBeGreaterThanOrEqual(2)
    expect(r.warnings.some((w) => w.includes('起始日期'))).toBe(true)
    expect(r.warnings.some((w) => w.includes('结束日期'))).toBe(true)
  })

  it('空串和乱码：不抛错', () => {
    const empty = parseInterestClaimText('')
    expect(empty.principal).toBeNull()
    expect(empty.start_date).toBeNull()
    expect(empty.end_date).toBeNull()
    expect(empty.rate_mode).toBeNull()
    expect(empty.warnings.length).toBeGreaterThan(0)

    const garbage = parseInterestClaimText('asdf')
    expect(garbage.principal).toBeNull()
    expect(garbage.start_date).toBeNull()
    expect(garbage.end_date).toBeNull()
    expect(garbage.rate_mode).toBeNull()
    expect(garbage.warnings.length).toBeGreaterThan(0)
  })

  it('365天 → year_days 365', () => {
    const r = parseInterestClaimText('以100,000.00元为基数，按一年期LPR计算，一年按365天计算')
    expect(r.year_days).toBe(365)
  })

  it('至实际清偿之日止且无暂计日期：用今天并给警告', () => {
    const r = parseInterestClaimText('以100,000.00元为基数，自2025年1月1日起至实际清偿之日止')
    expect(r.start_date).toBe('2025-01-01')
    expect(r.end_date).toMatch(/^\d{4}-\d{2}-\d{2}$/)
    expect(r.warnings.some((w) => w.includes('未写暂计截止日'))).toBe(true)
  })
})
