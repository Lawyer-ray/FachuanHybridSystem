import { describe, expect, it } from 'vitest'

import { addMonths, canSubmit, courtContactRoleLabel, dueHint, isMissing, missingLabel, resolveEndDate } from './domain'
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

describe('dueHint', () => {
  // 固定「今天」= 2026-03-01 09:00（本地）：历史列表的到期提示是纯日期运算，不能依赖真今天
  const today = new Date(2026, 2, 1, 9, 0)

  it('按本地日历算剩余天数，45 天内标为 soon', () => {
    expect(dueHint('2026-03-11', today)).toEqual({ days: 10, label: '剩 10 天', tone: 'soon' })
    expect(dueHint('2026-05-01', today)?.tone).toBe('later')
  })

  it('今天到期与已过期各有说法', () => {
    expect(dueHint('2026-03-01', today)).toEqual({ days: 0, label: '今日到期', tone: 'soon' })
    expect(dueHint('2026-02-26', today)).toEqual({ days: -3, label: '已到期 3 天', tone: 'past' })
  })

  it('超过两个月折算成月，不显示三位数天', () => {
    expect(dueHint('2027-03-01', today)?.label).toBe('剩 12 个月')
  })

  it('空值与脏数据返回 null（不能渲染成「剩 NaN 天」）', () => {
    expect(dueHint(null, today)).toBeNull()
    expect(dueHint(undefined, today)).toBeNull()
    expect(dueHint('', today)).toBeNull()
    expect(dueHint('abc-def-ghi', today)).toBeNull()
    expect(dueHint('0-0-0', today)).toBeNull()
    expect(dueHint('2026-13-01', today)).toBeNull()
  })
})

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

describe('courtContactRoleLabel', () => {
  it('后端 role_label 优先（各院岗位叫法不一，前端不抢着翻）', () => {
    expect(courtContactRoleLabel({ role: 'clerk', role_label: '执行局内勤' })).toBe('执行局内勤')
  })

  it('没有 role_label 时用本地映射（后端给的是枚举值 clerk/judge/execution_officer）', () => {
    expect(courtContactRoleLabel({ role: 'clerk' })).toBe('书记员')
    expect(courtContactRoleLabel({ role: 'judge' })).toBe('法官')
    expect(courtContactRoleLabel({ role: 'execution_officer' })).toBe('执行员')
    expect(courtContactRoleLabel({ role: 'judge', role_label: '  ' })).toBe('法官')
  })

  it('映射没覆盖的值原样透出，不吞成空串', () => {
    expect(courtContactRoleLabel({ role: 'bailiff' })).toBe('bailiff')
  })
})
