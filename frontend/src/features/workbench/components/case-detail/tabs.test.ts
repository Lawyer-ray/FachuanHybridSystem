import { describe, expect, it } from 'vitest'

import { CASE_DETAIL_TABS, isCaseDetailTab } from './tabs'

describe('案件独立页页签白名单', () => {
  it('四个页签顺序固定（日志与卷宗已并入概览工作台）', () => {
    expect(CASE_DETAIL_TABS.map((t) => t.key)).toEqual([
      'overview',
      'evidence',
      'verify',
      'templates',
    ])
  })

  it('isCaseDetailTab 只认白名单里的值，旧值/脏值/空值一律 false（自动回落概览）', () => {
    expect(isCaseDetailTab('overview')).toBe(true)
    expect(isCaseDetailTab('evidence')).toBe(true)
    expect(isCaseDetailTab('verify')).toBe(true)
    expect(isCaseDetailTab('templates')).toBe(true)
    expect(isCaseDetailTab('logs')).toBe(false)
    expect(isCaseDetailTab('folder')).toBe(false)
    expect(isCaseDetailTab('')).toBe(false)
    expect(isCaseDetailTab(null)).toBe(false)
    expect(isCaseDetailTab(undefined)).toBe(false)
    expect(isCaseDetailTab('bogus')).toBe(false)
    expect(isCaseDetailTab('__proto__')).toBe(false)
  })
})
