// @vitest-environment jsdom
/**
 * `@` 引用 slice：只做去重加 / 移除 / 清空。
 *
 * 去重键是 `(kind, refId, label)` **三元组**而不是 `refId`：文件夹没有业务 id
 * （靠 ownerId + subpath 定位），同一 id 的文书还可能挂在不同的案件下。
 * 另外「没有变化时返回原 state」也要钉住——zustand 靠引用判等跳过 re-render，
 * 每次都新建数组会让输入框在打字时白重绘。
 */
import { describe, expect, it } from 'vitest'

import type { MentionInsert } from '../domain'
import { createMentionSlice, sameMention } from './mentions'

interface State {
  pendingMentions: MentionInsert[]
}

/** 把 slice 产出的 updater 应用到给定 state（等价于 zustand 的 set 语义） */
function apply(updater: unknown, state: State): State {
  if (typeof updater === 'function') {
    const patch = (updater as (s: State) => State | Partial<State>)(state)
    return patch === state ? state : { ...state, ...(patch as Partial<State>) }
  }
  return { ...state, ...(updater as Partial<State>) }
}

function setup() {
  const calls: unknown[] = []
  const set = (u: unknown) => {
    calls.push(u)
  }
  const slice = createMentionSlice(set as never, (() => ({ pendingMentions: [] })) as never)
  const api = slice as unknown as {
    addMention: (m: MentionInsert) => void
    removeMention: (kind: string, refId: number, label: string) => void
    clearMentions: () => void
  }
  const lastUpdater = () => calls[calls.length - 1]
  return { api, calls, lastUpdater }
}

const mention = (patch: Partial<MentionInsert> = {}): MentionInsert =>
  ({ kind: 'case', refId: 488, label: '甲案', clipboardText: '甲案', ...patch }) as MentionInsert

describe('sameMention：三元组判等', () => {
  it('kind / refId / label 全同才算同一条', () => {
    expect(sameMention(mention(), mention())).toBe(true)
    expect(sameMention(mention(), mention({ kind: 'contract' }))).toBe(false)
    expect(sameMention(mention(), mention({ refId: 448 }))).toBe(false)
    expect(sameMention(mention(), mention({ label: '乙案' }))).toBe(false)
  })

  it('clipboardText 不参与判等（同一对象可以有不同的剪贴板文本）', () => {
    expect(sameMention(mention(), mention({ clipboardText: '别的' }))).toBe(true)
  })
})

describe('addMention：去重加', () => {
  it('首次加入写进列表', () => {
    const { api, lastUpdater } = setup()
    api.addMention(mention())
    const next = apply(lastUpdater(), { pendingMentions: [] })
    expect(next.pendingMentions).toHaveLength(1)
  })

  it('重复添加返回原 state（引用不变，不触发多余 re-render）', () => {
    const { api, lastUpdater } = setup()
    const existing: State = { pendingMentions: [mention()] }
    api.addMention(mention())
    expect(apply(lastUpdater(), existing)).toBe(existing)
  })

  it('同 id 不同 kind 视作两条', () => {
    const { api, lastUpdater } = setup()
    const existing: State = { pendingMentions: [mention()] }
    api.addMention(mention({ kind: 'contract' }))
    expect(apply(lastUpdater(), existing).pendingMentions).toHaveLength(2)
  })
})

describe('removeMention / clearMentions', () => {
  it('按三元组移除', () => {
    const { api, lastUpdater } = setup()
    const existing: State = { pendingMentions: [mention(), mention({ refId: 1, label: '乙案' })] }
    api.removeMention('case', 488, '甲案')
    expect(apply(lastUpdater(), existing).pendingMentions.map((m) => m.label)).toEqual(['乙案'])
  })

  it('移除不存在的项返回原 state', () => {
    const { api, lastUpdater } = setup()
    const existing: State = { pendingMentions: [mention()] }
    api.removeMention('case', 999, '不存在')
    expect(apply(lastUpdater(), existing)).toBe(existing)
  })

  it('清空：空列表时返回原 state，非空时清成空数组', () => {
    const { api, lastUpdater } = setup()

    const empty: State = { pendingMentions: [] }
    api.clearMentions()
    expect(apply(lastUpdater(), empty)).toBe(empty)

    const filled: State = { pendingMentions: [mention(), mention({ refId: 2, label: '丙案' })] }
    api.clearMentions()
    expect(apply(lastUpdater(), filled).pendingMentions).toEqual([])
  })
})
