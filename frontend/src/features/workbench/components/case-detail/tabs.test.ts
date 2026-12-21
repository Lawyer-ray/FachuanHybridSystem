import { describe, expect, it } from 'vitest'

import { CASE_DETAIL_TABS, isCaseDetailTab } from './tabs'

describe('案件独立页页签白名单', () => {
  it('六个页签顺序固定', () => {
    expect(CASE_DETAIL_TABS.map((t) => t.key)).toEqual([
      'overview',
      'logs',
      'folder',
      'evidence',
      'verify',
      'templates',
    ])
  })

  it('isCaseDetailTab 只认白名单里的值，脏值/空值一律 false', () => {
    expect(isCaseDetailTab('overview')).toBe(true)
    expect(isCaseDetailTab('logs')).toBe(true)
    expect(isCaseDetailTab('templates')).toBe(true)
    expect(isCaseDetailTab('')).toBe(false)
    expect(isCaseDetailTab(null)).toBe(false)
    expect(isCaseDetailTab(undefined)).toBe(false)
    expect(isCaseDetailTab('bogus')).toBe(false)
    expect(isCaseDetailTab('__proto__')).toBe(false)
  })
})
