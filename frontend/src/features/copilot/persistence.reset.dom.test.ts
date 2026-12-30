// @vitest-environment jsdom
/**
 * 登出 / 401 的 Copilot 草稿清理回归（安全审计 225-fe-copilot-1，jsdom + 真 localStorage）。
 *
 * 攻击路径：同一浏览器上 A 在 Copilot 输入框留有一段未发送的案情草稿（`copilot:draft:new`
 * 或某个会话键）→ A 主动登出 / 会话过期被踢 → B 登录并打开 Copilot，输入框直接从
 * localStorage 回填出 A 的原文；最多 20 个历史会话草稿也长期留在本地。
 *
 * 修复前失败点：
 * - `useCopilot.getState().reset()` 只清 `copilot:agents:new` / `copilot:models:new`，
 *   不碰 `copilot:draft:*`；
 * - 已挂载的输入框卸载 / 去抖到点时还会 `flush()` 把内存里的上一账号文本写回。
 */
import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { useDraft } from './hooks/use-draft'
import { clearAllDrafts, readDraft } from './persistence'
import { useCopilot } from './store'

const DRAFT_NEW = 'copilot:draft:new'
const DRAFT_S1 = 'copilot:draft:s-1'
const DRAFT_S2 = 'copilot:draft:s-2'

beforeEach(() => {
  localStorage.clear()
  useCopilot.getState().reset()
  localStorage.clear()
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

describe('copilot 草稿登出清理', () => {
  it('clearAllDrafts 删除全部 copilot:draft:* 键，不误伤其他键', () => {
    localStorage.setItem(DRAFT_NEW, '占位：新建会话草稿')
    localStorage.setItem(DRAFT_S1, '占位：会话一草稿')
    localStorage.setItem(DRAFT_S2, '占位：会话二草稿')
    localStorage.setItem('copilot:session', 's-1')
    // 前缀相似但不同族的键必须保留（只删 copilot:draft: 前缀）
    localStorage.setItem('copilot:draftx:keep', 'keep')
    localStorage.setItem('other-feature:key', 'keep')

    clearAllDrafts()

    expect(localStorage.getItem(DRAFT_NEW)).toBeNull()
    expect(localStorage.getItem(DRAFT_S1)).toBeNull()
    expect(localStorage.getItem(DRAFT_S2)).toBeNull()
    expect(localStorage.getItem('copilot:draftx:keep')).toBe('keep')
    expect(localStorage.getItem('other-feature:key')).toBe('keep')
    // 会话键由 reset() 的 storeSession(null) 负责，clearAllDrafts 自己不越界
    expect(localStorage.getItem('copilot:session')).toBe('s-1')
  })

  it('reset()（登出 / 401 共用链路）清空全部草稿并保留无关键', () => {
    localStorage.setItem(DRAFT_NEW, '占位：上一账号未发送的案情文本')
    localStorage.setItem(DRAFT_S1, '占位：上一账号历史会话草稿一')
    localStorage.setItem(DRAFT_S2, '占位：上一账号历史会话草稿二')
    localStorage.setItem('copilot:session', 's-1')
    localStorage.setItem('copilot:agents:new', JSON.stringify(['pi']))
    localStorage.setItem('copilot:models:new', JSON.stringify({ pi: 'placeholder-model' }))
    localStorage.setItem('copilot:draftx:keep', 'keep')
    localStorage.setItem('material-prep:view-mode', 'card')

    useCopilot.getState().reset()

    expect(localStorage.getItem(DRAFT_NEW)).toBeNull()
    expect(localStorage.getItem(DRAFT_S1)).toBeNull()
    expect(localStorage.getItem(DRAFT_S2)).toBeNull()
    expect(localStorage.getItem('copilot:session')).toBeNull()
    expect(localStorage.getItem('copilot:agents:new')).toBeNull()
    expect(localStorage.getItem('copilot:models:new')).toBeNull()
    expect(localStorage.getItem('copilot:draftx:keep')).toBe('keep')
    expect(localStorage.getItem('material-prep:view-mode')).toBe('card')
    // 残留扫描：localStorage 里不应再有任何 copilot:draft: 前缀键
    expect(Object.keys(localStorage).filter((k) => k.startsWith('copilot:draft:'))).toEqual([])
  })

  it('换账号路径：reset() 后新挂载的输入框读到空串，不会回填上一账号草稿', () => {
    localStorage.setItem(DRAFT_NEW, '占位：上一账号未发送的案情文本')
    localStorage.setItem(DRAFT_S1, '占位：上一账号历史会话草稿')
    // 会话过期被踢时 store 里 sessionId 已被置 null，新账号打开输入框读的是 new 键
    expect(readDraft(null)).toBe('占位：上一账号未发送的案情文本')

    useCopilot.getState().reset()

    const { result } = renderHook(() => useDraft(null))
    expect(result.current[0]).toBe('')
    expect(readDraft(null)).toBe('')
    expect(readDraft('s-1')).toBe('')
  })

  it('已挂载的输入框在 reset() 后卸载：flush 不会把上一账号草稿写回', () => {
    const { result, unmount } = renderHook(() => useDraft(null))
    act(() => result.current[1]('占位：上一账号输入到一半的文本'))

    // 登出 / 401 清理发生在去抖到点之前（输入框还没来得及卸载）
    act(() => {
      useCopilot.getState().reset()
    })
    unmount()

    expect(localStorage.getItem(DRAFT_NEW)).toBeNull()
    expect(Object.keys(localStorage).filter((k) => k.startsWith('copilot:draft:'))).toEqual([])
  })

  it('已挂载的输入框在 reset() 后去抖到点：定时器不会把上一账号草稿写回', () => {
    vi.useFakeTimers()
    const { result } = renderHook(() => useDraft('s-1'))
    act(() => result.current[1]('占位：上一账号输入到一半的文本'))

    act(() => {
      useCopilot.getState().reset()
    })
    act(() => vi.advanceTimersByTime(500))

    expect(localStorage.getItem(DRAFT_S1)).toBeNull()
  })

  it('reset() 后在同一个已挂载输入框继续输入：只写新输入，不拼接上一账号文本', () => {
    vi.useFakeTimers()
    const { result } = renderHook(() => useDraft(null))
    act(() => result.current[1]('占位：上一账号草稿'))
    act(() => {
      useCopilot.getState().reset()
    })
    // 触发一次 sessionId 变化让 effect 走 flush/重读，再输入新账号的内容
    act(() => result.current[1]((prev) => `${prev}占位：新账号输入`))

    expect(localStorage.getItem(DRAFT_NEW)).toBeNull()
    act(() => vi.advanceTimersByTime(500))
    expect(localStorage.getItem(DRAFT_NEW)).not.toBeNull()
    expect(localStorage.getItem(DRAFT_NEW)).not.toContain('上一账号')
  })

  it('localStorage 不可用 / 抛错时 reset() 不抛错', () => {
    const throwingStorage = new Proxy(
      {},
      {
        get() {
          throw new Error('SecurityError: localStorage disabled')
        },
        ownKeys() {
          throw new Error('SecurityError: localStorage disabled')
        },
      },
    )
    vi.stubGlobal('localStorage', throwingStorage)

    expect(() => useCopilot.getState().reset()).not.toThrow()
  })
})
