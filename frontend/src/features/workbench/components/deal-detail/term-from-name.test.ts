import { describe, expect, it } from 'vitest'

import { parseTermFromName } from './term-from-name'

/**
 * 合同名称里的起止日提取。
 *
 * 用例形态取自 `fachuan_dev` 里**真实合同名的写法**（2026-11 盘点：70 份非诉/顾问合同
 * 有 27 份没填 `end_date`，其中一部分在名字里写了区间）。公司名一律替换为虚构名。
 * 最后几条负例最重要：
 * 猜错区间会让「续签窗口」提前/推后两个月，比空态危害大得多。
 */
describe('parseTermFromName', () => {
  it('中文区间（顾问专项）', () => {
    expect(
      parseTermFromName('某某酒店管理有限公司、某某饲料实业有限公司2026-2027顾问专项（2026年4月28日至2027年4月27日）'),
    ).toEqual({ from: '2026-04-28', to: '2027-04-27' })
  })

  it('中文区间带「止」尾缀、月日不补零', () => {
    expect(parseTermFromName('某某电器有限公司常法（2025年8月25日至2026年8月24日止）')).toEqual({
      from: '2025-08-25',
      to: '2026-08-24',
    })
    expect(parseTermFromName('某某不锈钢业有限公司2025-2026年度顾问（2025年5月7日至2026年5月6日）')).toEqual({
      from: '2025-05-07',
      to: '2026-05-06',
    })
  })

  it('点分区间', () => {
    expect(parseTermFromName('某某餐饮有限公司常法（2025.01.01-2025.12.31）')).toEqual({
      from: '2025-01-01',
      to: '2025-12-31',
    })
  })

  it('名称里只有一个日期 → null（单个日期推不出区间）', () => {
    expect(parseTermFromName('某公司专项服务（2026年4月28日签订）')).toBeNull()
  })

  it('只有服务年度标签「2026-2027」→ null（那是标签，不是区间）', () => {
    expect(parseTermFromName('某某餐饮管理有限公司、某某餐饮服务有限公司常法-2026-2027')).toBeNull()
  })

  it('起止颠倒 → null', () => {
    expect(parseTermFromName('某公司常法（2027年1月1日至2026年1月1日）')).toBeNull()
  })

  it('非法日期 → null（2 月 30 日、13 月）', () => {
    expect(parseTermFromName('某公司常法（2026年2月30日至2027年2月28日）')).toBeNull()
    expect(parseTermFromName('某公司常法（2026年13月1日至2027年1月1日）')).toBeNull()
  })

  it('空名称 / 没有日期 → null', () => {
    expect(parseTermFromName('')).toBeNull()
    expect(parseTermFromName(null)).toBeNull()
    expect(parseTermFromName('某某供应链管理有限公司_税务稽查应对非诉咨询')).toBeNull()
    expect(parseTermFromName('某境外厂房租赁 - 合同审查')).toBeNull()
  })
})
