import { describe, expect, it } from 'vitest'

import { deriveMilestones, deriveNextAction, type MilestoneInput } from './next-action'

/** 默认：未建卷、无凭证信息（未读回）、清单未读、未归档 */
function input(over: Partial<MilestoneInput> = {}): MilestoneInput {
  return {
    oaCaseNumber: '',
    oaCredentialReady: true,
    archive: null,
    archived: false,
    ...over,
  }
}

describe('deriveMilestones', () => {
  it('只有项目级两件：建卷在最前，归档在最后', () => {
    const ms = deriveMilestones(input({ archive: { ready: false, done: 0, total: 5, missingRequired: 3 } }))
    expect(ms.map((m) => [m.key, m.state])).toEqual([
      ['oa', 'current'],
      ['archive', 'todo'],
    ])
    expect(deriveNextAction(ms)?.key).toBe('oa')
  })

  it('已建卷：卷号显示在里程碑上；清单没齐时没有下一步（归档还不能做）', () => {
    const ms = deriveMilestones(input({ oaCaseNumber: 'OA-2026-0412', archive: { ready: false, done: 0, total: 5, missingRequired: 3 } }))
    expect(ms[0]).toMatchObject({ key: 'oa', state: 'done', fact: '卷号 OA-2026-0412' })
    expect(deriveNextAction(ms)).toBeNull()
  })

  it('已建卷 + 清单齐备：下一步变成归档', () => {
    const ms = deriveMilestones(input({ oaCaseNumber: 'OA-1', archive: { ready: true, done: 5, total: 5, missingRequired: 0 } }))
    expect(ms[1]).toMatchObject({ key: 'archive', state: 'current' })
    expect(deriveNextAction(ms)?.key).toBe('archive')
  })

  it('清单还没读回来时归档是 todo，不是 current（不能凭空数据说「可以归档」）', () => {
    const ms = deriveMilestones(input())
    expect(ms[1]).toMatchObject({ key: 'archive', state: 'todo', fact: '归档清单读取中…' })
  })

  it('缺 OA 凭证是 blocked（带原因）', () => {
    const ms = deriveMilestones(input({ oaCredentialReady: false }))
    expect(ms[0]).toMatchObject({ key: 'oa', state: 'blocked' })
    expect(ms[0]?.fact).toContain('账号凭证')
  })

  it('凭证还没读回来时不诬告「缺凭证」', () => {
    const ms = deriveMilestones(input({ oaCredentialReady: null }))
    expect(ms[0]).toMatchObject({ key: 'oa', state: 'current' })
    expect(ms[0]!.fact).not.toContain('缺')
  })

  it('已归档：归档是 done，且不再成为下一步', () => {
    const ms = deriveMilestones(
      input({ archived: true, oaCaseNumber: 'OA-1', archive: { ready: true, done: 9, total: 9, missingRequired: 0 } }),
    )
    expect(ms[1]).toMatchObject({ key: 'archive', state: 'done' })
    expect(deriveNextAction(ms)).toBeNull()
  })

  it('空白卷号（含只有空格）不算已建卷', () => {
    expect(deriveMilestones(input({ oaCaseNumber: '   ' }))[0]).toMatchObject({ state: 'current' })
  })
})
