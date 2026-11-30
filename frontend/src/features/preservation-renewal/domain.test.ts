import { describe, expect, it } from 'vitest'

import { addMonths, canSubmit, isMissing, missingLabel, resolveEndDate } from './domain'
import type { RenewalDraft } from './types'
import { emptyMeasure, emptyPerson } from './types'

describe('addMonths', () => {
  it('月末溢出夹到目标月最后一天', () => {
    // 2025-01-31 + 1 月：Date.setMonth 会溢到 3/3，保全期限差三天就是错的
    expect(addMonths('2025-01-31', 1)).toBe('2025-02-28')
    expect(addMonths('2024-01-31', 1)).toBe('2024-02-29')
  })

  it('跨年按 12 个月推进', () => {
    expect(addMonths('2025-01-16', 12)).toBe('2026-01-16')
    expect(addMonths('2025-01-16', 36)).toBe('2028-01-16')
  })

  it('非法输入返回 null 而不是 Invalid Date 字符串', () => {
    expect(addMonths('2025/01/16', 12)).toBeNull()
    expect(addMonths('', 12)).toBeNull()
  })
})

describe('resolveEndDate', () => {
  it('明写的止点优先于推算', () => {
    const measure = { ...emptyMeasure(), freeze_start: '2025-01-16', freeze_end: '2026-03-01', term_months: 12 }
    expect(resolveEndDate(measure)).toBe('2026-03-01')
  })

  it('只有起始日时按期限推算（不动产 36 个月）', () => {
    const measure = { ...emptyMeasure(), asset_type: 'real_estate' as const, freeze_start: '2025-01-16', term_months: 36 }
    expect(resolveEndDate(measure)).toBe('2028-01-16')
  })

  it('两者都没有返回 null', () => {
    expect(resolveEndDate(emptyMeasure())).toBeNull()
  })
})

function draft(overrides: Partial<RenewalDraft> = {}): RenewalDraft {
  return {
    court_name: '佛山市南海区人民法院',
    execution_number: '（20XX）粤01执恢1号',
    ruling_number: '',
    ruling_date: '2025-05-08',
    applicant: { ...emptyPerson(), name: '某某公司' },
    respondents: [],
    measures: [{ ...emptyMeasure(), debtor: '王五', freeze_start: '2025-01-16', freeze_end: '2026-01-15' }],
    facts_paragraph: '',
    missing: [],
    warnings: [],
    degraded: false,
    ...overrides,
  }
}

describe('isMissing / canSubmit', () => {
  it('带下标的 key 能被识别', () => {
    const value = draft({ missing: ['respondents[0].id_number', 'measures[2].freeze_end'] })
    expect(isMissing(value, 'respondents[0].id_number')).toBe(true)
    expect(isMissing(value, 'respondents[1].id_number')).toBe(false)
  })

  it('缺法院或案号就不能提交', () => {
    expect(canSubmit(draft({ court_name: '' }))).toBe(false)
    expect(canSubmit(draft({ execution_number: ' ' }))).toBe(false)
  })

  it('至少要有一条填全被执行人与到期日的措施', () => {
    expect(canSubmit(draft({ measures: [] }))).toBe(false)
    expect(canSubmit(draft({ measures: [{ ...emptyMeasure(), debtor: '王五' }] }))).toBe(false)
    expect(canSubmit(draft())).toBe(true)
  })

  it('缺项 key 有人话标签，未知 key 原样显示（暴露前后端漂移）', () => {
    expect(missingLabel('measures[1].account_tail')).toBe('账号尾号')
    expect(missingLabel('unknown.key')).toBe('unknown.key')
  })
})
