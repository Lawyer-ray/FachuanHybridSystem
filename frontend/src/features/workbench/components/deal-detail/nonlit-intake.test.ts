/**
 * nonlit-intake.ts 纯模型单测（默认 node 环境）：
 * 排序、确认幂等（防双击）、两区拆分、nextFocus 边界、localStorage 读写与坏数据回落。
 */
import { afterEach, describe, expect, it, vi } from 'vitest'

import {
  INTAKE_STORAGE_KEY,
  NONLIT_INTAKE_SCHEMA_VERSION,
  PROPOSAL_STORAGE_KEY,
  collapseDismissed,
  confirmIntake,
  confirmProposal,
  dismissIntake,
  dismissProposal,
  loadIntakes,
  loadProposals,
  nextFocusAfterRemove,
  orderIntakes,
  saveIntakes,
  saveProposals,
  type PendingIntake,
  type ProgressProposal,
} from './nonlit-intake'

function intake(over: Partial<PendingIntake> = {}): PendingIntake {
  return {
    id: 'i1',
    title: '示例甲公司 来函',
    source: '客户邮件',
    receivedAt: '2026-03-01',
    summary: '回复合同条款修改意见',
    status: 'pending',
    ...over,
  }
}

function proposal(over: Partial<ProgressProposal> = {}): ProgressProposal {
  return {
    id: 'p1',
    title: '补充尽调阶段',
    steps: [{ label: '新增阶段', detail: '税务清算' }],
    status: 'pending',
    ...over,
  }
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('orderIntakes', () => {
  it('pending 在前，已收起在后；同区按 receivedAt 降序', () => {
    const list = [
      intake({ id: 'old', receivedAt: '2026-01-01' }),
      intake({ id: 'confirmed', status: 'confirmed', receivedAt: '2026-05-01' }),
      intake({ id: 'new', receivedAt: '2026-03-15' }),
      intake({ id: 'dismissed', status: 'dismissed', receivedAt: '2026-04-01' }),
    ]
    expect(orderIntakes(list).map((i) => i.id)).toEqual(['new', 'old', 'confirmed', 'dismissed'])
  })

  it('不改原数组', () => {
    const list = [intake({ id: 'a', receivedAt: '2026-01-01' }), intake({ id: 'b', receivedAt: '2026-02-01' })]
    const before = list.map((i) => i.id)
    orderIntakes(list)
    expect(list.map((i) => i.id)).toEqual(before)
  })
})

describe('confirmIntake / dismissIntake', () => {
  it('确认：置 confirmed + confirmedTarget', () => {
    const next = confirmIntake([intake()], 'i1', '台账 #12')
    expect(next[0]).toMatchObject({ status: 'confirmed', confirmedTarget: '台账 #12' })
  })

  it('确认幂等（防双击）：已 confirmed 再点一次完全不变（target 也不被覆盖）', () => {
    const once = confirmIntake([intake()], 'i1', '台账 #12')
    const twice = confirmIntake(once, 'i1', '台账 #99')
    expect(twice[0]).toEqual(once[0])
  })

  it('已 dismissed 的不能被确认改写', () => {
    const dismissed = dismissIntake([intake()], 'i1')
    expect(confirmIntake(dismissed, 'i1').at(0)?.status).toBe('dismissed')
  })

  it('忽略：置 dismissed 且幂等；非 pending 不改', () => {
    const once = dismissIntake([intake()], 'i1')
    expect(once[0]?.status).toBe('dismissed')
    expect(dismissIntake(once, 'i1')).toEqual(once)
  })

  it('未知 id 原样返回（内容相等）', () => {
    const list = [intake()]
    expect(confirmIntake(list, 'missing')).toEqual(list)
  })
})

describe('confirmProposal / dismissProposal', () => {
  it('应用：pending → applied；再点一次不变', () => {
    const once = confirmProposal([proposal()], 'p1')
    expect(once[0]?.status).toBe('applied')
    expect(confirmProposal(once, 'p1')).toEqual(once)
  })

  it('忽略：pending → dismissed', () => {
    expect(dismissProposal([proposal()], 'p1')[0]?.status).toBe('dismissed')
  })
})

describe('collapseDismissed', () => {
  it('拆成 active（pending）与 collapsed（confirmed/dismissed/applied）两区，保持原顺序', () => {
    const list = [
      intake({ id: 'a' }),
      intake({ id: 'b', status: 'confirmed' }),
      intake({ id: 'c', status: 'dismissed' }),
      intake({ id: 'd' }),
    ]
    const { active, collapsed } = collapseDismissed(list)
    expect(active.map((i) => i.id)).toEqual(['a', 'd'])
    expect(collapsed.map((i) => i.id)).toEqual(['b', 'c'])
  })

  it('泛型兼容 ProgressProposal：pending 留 active，applied/dismissed 进 collapsed', () => {
    const { active, collapsed } = collapseDismissed([
      proposal({ id: 'p1' }),
      proposal({ id: 'p2', status: 'applied' }),
      proposal({ id: 'p3', status: 'dismissed' }),
    ])
    expect(active.map((p) => p.id)).toEqual(['p1'])
    expect(collapsed.map((p) => p.id)).toEqual(['p2', 'p3'])
  })
})

describe('nextFocusAfterRemove', () => {
  const list = [{ id: 'a' }, { id: 'b' }, { id: 'c' }]

  it('删第一个 → 指向后一个', () => {
    expect(nextFocusAfterRemove(list, 'a')).toBe('b')
  })

  it('删中间 → 指向后一个', () => {
    expect(nextFocusAfterRemove(list, 'b')).toBe('c')
  })

  it('删最后一个 → 指向前一个', () => {
    expect(nextFocusAfterRemove(list, 'c')).toBe('b')
  })

  it('删唯一一个 → null（列表空了）', () => {
    expect(nextFocusAfterRemove([{ id: 'only' }], 'only')).toBeNull()
  })

  it('空列表 / 未知 id：空列表返回 null，未知 id 回落到第一项', () => {
    expect(nextFocusAfterRemove([], 'x')).toBeNull()
    expect(nextFocusAfterRemove(list, 'missing')).toBe('a')
  })
})

describe('localStorage 读写', () => {
  function memoryStorage() {
    const store = new Map<string, string>()
    return {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => void store.set(k, v),
      removeItem: (k: string) => void store.delete(k),
      clear: () => store.clear(),
      key: () => null,
      get length() {
        return store.size
      },
    } satisfies Storage
  }

  it('存/取往返保留 schemaVersion 1，并写到各自的键', () => {
    const s = memoryStorage()
    vi.stubGlobal('localStorage', s)
    const intakes = [intake()]
    saveIntakes(intakes)
    expect(JSON.parse(s.getItem(INTAKE_STORAGE_KEY) ?? '')).toEqual({
      schemaVersion: NONLIT_INTAKE_SCHEMA_VERSION,
      items: intakes,
    })
    expect(loadIntakes()).toEqual(intakes)

    const proposals = [proposal()]
    saveProposals(proposals)
    expect(JSON.parse(s.getItem(PROPOSAL_STORAGE_KEY) ?? '')).toMatchObject({ schemaVersion: 1 })
    expect(loadProposals()).toEqual(proposals)
  })

  it('缺键 / JSON 损坏 / schemaVersion 不匹配 → 回落空数组', () => {
    const s = memoryStorage()
    vi.stubGlobal('localStorage', s)
    expect(loadIntakes()).toEqual([])
    s.setItem(INTAKE_STORAGE_KEY, '{broken')
    expect(loadIntakes()).toEqual([])
    s.setItem(INTAKE_STORAGE_KEY, JSON.stringify({ schemaVersion: 0, items: [intake()] }))
    expect(loadIntakes()).toEqual([])
    s.setItem(PROPOSAL_STORAGE_KEY, JSON.stringify({ schemaVersion: 99, items: [proposal()] }))
    expect(loadProposals()).toEqual([])
  })

  it('形状不合法的条目被丢弃，合法条目保留', () => {
    const s = memoryStorage()
    vi.stubGlobal('localStorage', s)
    s.setItem(
      INTAKE_STORAGE_KEY,
      JSON.stringify({ schemaVersion: 1, items: [intake(), { id: 'bad', status: 'nope' }] }),
    )
    expect(loadIntakes().map((i) => i.id)).toEqual(['i1'])
    s.setItem(
      PROPOSAL_STORAGE_KEY,
      JSON.stringify({ schemaVersion: 1, items: [proposal(), { id: 'bad', steps: 'not-array', status: 'pending' }] }),
    )
    expect(loadProposals().map((p) => p.id)).toEqual(['p1'])
  })

  it('没有 localStorage（node 默认环境）时存/取都静默回落空数组', () => {
    vi.stubGlobal('localStorage', undefined)
    expect(() => saveIntakes([intake()])).not.toThrow()
    expect(loadIntakes()).toEqual([])
    expect(loadProposals()).toEqual([])
  })

  it('setItem 抛错（配额满）时 save 不抛', () => {
    const s = memoryStorage()
    s.setItem = () => {
      throw new Error('QuotaExceededError')
    }
    vi.stubGlobal('localStorage', s)
    expect(() => saveIntakes([intake()])).not.toThrow()
    expect(() => saveProposals([proposal()])).not.toThrow()
  })
})
