import test from 'node:test'
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
const require = createRequire(import.meta.url)
const { parseInterestClaimText } = require('./lpr-parse.js')

test('完整句：LPR 1年期 1.5倍 + 暂计截止日', () => {
  const r = parseInterestClaimText(
    '判令被告支付逾期付款利息（以100,000.00元为基数，自2025年1月1日起至实际清偿之日止，按全国银行间同业拆借中心公布的一年期贷款市场报价利率的1.5倍计算，暂计至2025年12月31日）'
  )
  assert.equal(r.principal, '100000.00')
  assert.equal(r.start_date, '2025-01-01')
  assert.equal(r.end_date, '2025-12-31')
  assert.equal(r.rate_mode, 'lpr')
  assert.equal(r.rate_type, '1y')
  assert.equal(r.multiplier, 1.5)
  assert.equal(r.matched.principal, true)
  assert.equal(r.matched.start_date, true)
  assert.equal(r.matched.end_date, true)
  assert.equal(r.matched.rate, true)
})

test('本金：空格千分位无小数 → 补两位小数', () => {
  const r = parseInterestClaimText('以 50,000 元为基数')
  assert.equal(r.principal, '50000.00')
  assert.equal(r.matched.principal, true)
})

test('本金：无千分位金额', () => {
  const r = parseInterestClaimText('以305998.55元为基数')
  assert.equal(r.principal, '305998.55')
})

test('日期：斜杠格式且带止', () => {
  const r = parseInterestClaimText('自2025/1/5起至2025/3/5止')
  assert.equal(r.start_date, '2025-01-05')
  assert.equal(r.end_date, '2025-03-05')
  assert.equal(r.matched.start_date, true)
  assert.equal(r.matched.end_date, true)
})

test('五年期 LPR 默认倍数 1', () => {
  const r = parseInterestClaimText('按五年期LPR计算')
  assert.equal(r.rate_mode, 'lpr')
  assert.equal(r.rate_type, '5y')
  assert.equal(r.multiplier, 1)
  assert.equal(r.matched.rate, true)
})

test('日万分之五（中文数字）', () => {
  const r = parseInterestClaimText('按日万分之五计算')
  assert.equal(r.rate_mode, 'custom')
  assert.equal(r.custom_rate_unit, 'permyriad')
  assert.equal(r.custom_rate_value, 5)
})

test('按年利率 6%', () => {
  const r = parseInterestClaimText('按年利率6%计算')
  assert.equal(r.rate_mode, 'custom')
  assert.equal(r.custom_rate_unit, 'percent')
  assert.equal(r.custom_rate_value, 6)
})

test('迟延履行加倍部分债务利息', () => {
  const r = parseInterestClaimText('迟延履行期间的加倍部分债务利息')
  assert.equal(r.rate_mode, 'delay')
  assert.equal(r.matched.rate, true)
})

test('只有金额没日期：产生警告且不抛错', () => {
  const r = parseInterestClaimText('以100,000.00元为基数')
  assert.equal(r.principal, '100000.00')
  assert.equal(r.start_date, null)
  assert.equal(r.end_date, null)
  assert.ok(r.warnings.length >= 2)
  assert.ok(r.warnings.some((w) => w.includes('起始日期')))
  assert.ok(r.warnings.some((w) => w.includes('结束日期')))
})

test('空串和乱码：不抛错', () => {
  const empty = parseInterestClaimText('')
  assert.equal(empty.principal, null)
  assert.equal(empty.start_date, null)
  assert.equal(empty.end_date, null)
  assert.equal(empty.rate_mode, null)
  assert.ok(empty.warnings.length > 0)

  const garbage = parseInterestClaimText('asdf')
  assert.equal(garbage.principal, null)
  assert.equal(garbage.start_date, null)
  assert.equal(garbage.end_date, null)
  assert.equal(garbage.rate_mode, null)
  assert.ok(garbage.warnings.length > 0)
})

test('365天 → year_days 365', () => {
  const r = parseInterestClaimText('以100,000.00元为基数，按一年期LPR计算，一年按365天计算')
  assert.equal(r.year_days, 365)
})

test('至实际清偿之日止且无暂计日期：用今天并给警告', () => {
  const r = parseInterestClaimText('以100,000.00元为基数，自2025年1月1日起至实际清偿之日止')
  assert.equal(r.start_date, '2025-01-01')
  assert.match(r.end_date, /^\d{4}-\d{2}-\d{2}$/)
  assert.ok(r.warnings.some((w) => w.includes('未写暂计截止日')))
})
