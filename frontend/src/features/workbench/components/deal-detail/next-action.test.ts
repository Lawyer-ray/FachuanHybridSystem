import { describe, expect, it } from 'vitest'

import { deriveMilestones, deriveNextAction, milestoneProgress, type MilestoneInput } from './next-action'

/** 默认：诉讼、带案件、无凭证信息（未读回）、清单未读 */
function input(over: Partial<MilestoneInput> = {}): MilestoneInput {
  return {
    litigation: true,
    hasCase: true,
    oaCaseNumber: '',
    caseNumbers: [],
    oaCredentialReady: true,
    courtCredentialReady: true,
    archive: null,
    archived: false,
    ...over,
  }
}

describe('deriveMilestones', () => {
  it('什么都没做：建卷是「建议下一步」，但立案同样可做（顺序不是闸门）', () => {
    const ms = deriveMilestones(input({ archive: { ready: false, done: 0, total: 5, missingRequired: 3 } }))
    expect(ms.map((m) => [m.key, m.state])).toEqual([
      ['oa', 'current'],
      ['filing', 'current'],
      ['archive', 'todo'],
    ])
    // 建议只看第一个 current，但另一个 current 不再被降级（用户可自行选择先做哪件）
    expect(deriveNextAction(ms)?.key).toBe('oa')
    expect(milestoneProgress(ms)).toEqual({ done: 0, total: 3 })
  })

  it('已建卷：下一步变成立案，卷号显示在里程碑上', () => {
    const ms = deriveMilestones(input({ oaCaseNumber: 'OA-2026-0412', archive: { ready: false, done: 0, total: 5, missingRequired: 3 } }))
    expect(ms[0]).toMatchObject({ key: 'oa', state: 'done', fact: '卷号 OA-2026-0412' })
    expect(deriveNextAction(ms)?.key).toBe('filing')
  })

  it('已有案号 = 已立案；两件都做完且清单没齐时没有下一步', () => {
    const ms = deriveMilestones(
      input({
        oaCaseNumber: 'OA-1',
        caseNumbers: ['（20XX）粤01民初某某号'],
        archive: { ready: false, done: 2, total: 5, missingRequired: 3 },
      }),
    )
    expect(ms[1]).toMatchObject({ key: 'filing', state: 'done' })
    expect(ms[1]!.fact).toBe('案号 （20XX）粤01民初某某号')
    expect(deriveNextAction(ms)).toBeNull()
    expect(milestoneProgress(ms)).toEqual({ done: 2, total: 3 })
  })

  it('清单齐备时归档也可做；「建议」仍指向最前面那件没做的', () => {
    const ms = deriveMilestones(input({ archive: { ready: true, done: 5, total: 5, missingRequired: 0 } }))
    expect(ms.map((m) => m.state)).toEqual(['current', 'current', 'current'])
    expect(deriveNextAction(ms)?.key).toBe('oa')
  })

  it('非诉 / 顾问项目没有「到法院立案」这一步', () => {
    const ms = deriveMilestones(input({ litigation: false, archive: { ready: true, done: 3, total: 3, missingRequired: 0 } }))
    expect(ms.map((m) => m.key)).toEqual(['oa', 'archive'])
  })

  it('缺凭证是 blocked（带原因）', () => {
    const ms = deriveMilestones(input({ oaCredentialReady: false, courtCredentialReady: false }))
    expect(ms[0]).toMatchObject({ key: 'oa', state: 'blocked' })
    expect(ms[0]?.fact).toContain('账号凭证')
    // 立案只看**自己的**前置（法院账号），不被「还没建卷」连坐——顺序是建议不是闸门
    expect(ms[1]).toMatchObject({ key: 'filing', state: 'blocked' })

    const ms2 = deriveMilestones(input({ oaCaseNumber: 'OA-1', courtCredentialReady: false }))
    expect(ms2[1]).toMatchObject({ key: 'filing', state: 'blocked' })
  })

  it('凭证还没读回来时不诬告「缺凭证」', () => {
    const ms = deriveMilestones(input({ oaCredentialReady: null }))
    expect(ms[0]).toMatchObject({ key: 'oa', state: 'current' })
    expect(ms[0]!.fact).not.toContain('缺')
  })

  it('已归档：归档是 done，且不再成为下一步', () => {
    const ms = deriveMilestones(
      input({ archived: true, oaCaseNumber: 'OA-1', caseNumbers: ['案号X'], archive: { ready: true, done: 9, total: 9, missingRequired: 0 } }),
    )
    expect(ms[2]).toMatchObject({ key: 'archive', state: 'done' })
    expect(deriveNextAction(ms)).toBeNull()
  })
})
