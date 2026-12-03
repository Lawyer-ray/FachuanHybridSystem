/**
 * 续封领域函数的**退化输入**补测（与 `domain.test.ts` 的主口径互补）。
 *
 * 为什么这些断言值得存在：续封申请书的期限与缺项是「律师照着盖章」的依据，
 * 出错不会是崩溃而是**静默给错日期 / 漏报缺项**。这里钉三类真机坑：
 * - 后端新增财产类型、前端期限表还没跟上时，期限必须退到 12 个月而不是 `undefined`
 *   （`undefined` 会让 `addMonths` 算出 `NaN-NaN-NaN`，文书出门就是错的）；
 * - 识别层漏抽 `term_months`（老记录 / 纯规则抽取）时，按财产类型现算期限；
 * - 「还差什么」必须逐项报全：申请人证件号、被申请人地址、措施的开户行与到期日
 *   少报一项，律师就会拿着一份寄不出去的稿子去盖章。
 */
import { describe, expect, it } from 'vitest'

import { TERM_MONTHS_BY_ASSET, missingCount, recomputeMissing, resolveEndDate } from './domain'
import type { Measure, RenewalDraft } from './types'
import { emptyMeasure, emptyPerson } from './types'

function measure(overrides: Partial<Measure> = {}): Measure {
  return { ...emptyMeasure(), ...overrides }
}

function draft(overrides: Partial<RenewalDraft> = {}): RenewalDraft {
  return {
    court_name: '佛山市南海区人民法院',
    execution_number: '（20XX）粤01执恢1号',
    ruling_number: '',
    ruling_date: '2025-05-08',
    applicant: { ...emptyPerson(), name: '某某公司', id_number: '91440600MA0000000X', address: '示例市示例路1号' },
    respondents: [],
    measures: [measure({ debtor: '王五', institution: '示例银行', freeze_start: '2025-01-16' })],
    facts_paragraph: '',
    missing: [],
    warnings: [],
    degraded: false,
    ...overrides,
  }
}

describe('resolveEndDate：期限来源的兜底链条', () => {
  it('term_months 缺失（0）时按财产类型现算：不动产 36 个月', () => {
    const value = measure({ asset_type: 'real_estate', term_months: 0, freeze_start: '2025-01-16' })
    expect(resolveEndDate(value)).toBe('2028-01-16')
  })

  it('term_months 缺失且财产类型未知（前后端漂移）时退到 12 个月', () => {
    // 前端期限表是后端 `STATUTORY_TERM_MONTHS` 的手写副本，后端加新类型时这里先不认识
    const value = measure({
      asset_type: 'crypto' as Measure['asset_type'],
      term_months: 0,
      freeze_start: '2025-01-16',
    })
    expect((TERM_MONTHS_BY_ASSET as Record<string, number | undefined>).crypto).toBeUndefined()
    expect(resolveEndDate(value)).toBe('2026-01-16')
  })

  it('明写的期限优先于财产类型表（律师按裁定书填的 6 个月不能被 36 顶掉）', () => {
    const value = measure({ asset_type: 'real_estate', term_months: 6, freeze_start: '2025-01-16' })
    expect(resolveEndDate(value)).toBe('2025-07-16')
  })
})

describe('recomputeMissing：本地重算缺项（与后端 CONTRACT §2.7 同一批 key）', () => {
  it('填全的草稿没有缺项', () => {
    expect([...recomputeMissing(draft())]).toEqual([])
  })

  it('裁定日期、申请人三栏缺失时逐个报出', () => {
    const missing = recomputeMissing(
      draft({
        ruling_date: null,
        applicant: { ...emptyPerson(), name: ' ', id_number: '', address: '  ' },
      }),
    )
    expect(missing.has('ruling_date')).toBe(true)
    expect(missing.has('applicant.name')).toBe(true)
    expect(missing.has('applicant.id_number')).toBe(true)
    expect(missing.has('applicant.address')).toBe(true)
    // 有值的项不许误报（误报会让律师去填已经填好的格子）
    expect(missing.has('court_name')).toBe(false)
    expect(missing.has('execution_number')).toBe(false)
  })

  it('措施缺被执行人 / 开户行 / 到期日都带下标报出', () => {
    const missing = recomputeMissing(
      draft({
        measures: [
          measure({ debtor: '王五', institution: '示例银行', freeze_start: '2025-01-16' }),
          measure({ debtor: '', institution: '', freeze_start: null, freeze_end: null }),
        ],
      }),
    )
    expect([...missing].sort()).toEqual([
      'measures[1].debtor',
      'measures[1].freeze_end',
      'measures[1].institution',
    ])
    // 算得出到期日的第一条不该被报缺
    expect(missing.has('measures[0].freeze_end')).toBe(false)
  })

  it('只填起始日也算有到期日（起始日只是推算中间量，不单独要求）', () => {
    const value = draft({
      measures: [measure({ debtor: '王五', institution: '示例银行', freeze_start: '2025-01-16' })],
    })
    expect(recomputeMissing(value).size).toBe(0)
  })

  it('被申请人的名称 / 证件号 / 地址缺失时带下标报出', () => {
    const missing = recomputeMissing(
      draft({
        respondents: [
          { ...emptyPerson('natural'), name: '李四', id_number: '11010119820202123X', address: '示例路3号' },
          { ...emptyPerson('natural'), name: '', id_number: '', address: '' },
        ],
      }),
    )
    expect(missing.size).toBe(3)
    expect(missingCount({ ...draft(), missing: [...missing] })).toBe(3)
    expect(missing.has('respondents[1].name')).toBe(true)
    expect(missing.has('respondents[1].id_number')).toBe(true)
    expect(missing.has('respondents[1].address')).toBe(true)
    // 第一被申请人填全了，不该被连坐
    expect([...missing].some((key) => key.startsWith('respondents[0]'))).toBe(false)
  })
})
