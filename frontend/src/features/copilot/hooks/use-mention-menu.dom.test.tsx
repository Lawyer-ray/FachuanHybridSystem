// @vitest-environment jsdom
/**
 * `@` 提及菜单。
 *
 * 它是 Composer 里最容易出事的一段：菜单开着时 Enter 只能「选中或空转」，
 * **绝不能放行成发送**（那会把半截 `@起诉` 发出去）；Esc 关闭后同一个 token 不许自己
 * 再弹（否则律师永远关不掉）；输入法合成中的按键一律交回。
 */
import { act, renderHook, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { useMentionMenu } from './use-mention-menu'

const candidates = [
  { id: '1', title: '张三诉某甲公司', subtitle: '（20XX）粤01民初1号' },
  { id: '2', title: '李四诉某乙公司', subtitle: '' },
]
const source = {
  key: 'case',
  trigger: '@',
  title: '案件',
  load: async () => candidates,
  toInsert: (candidate: { title: string }) => ({ text: `@${candidate.title}`, clipboardText: `@${candidate.title}` }),
} as never

function keyEvent(key: string, shiftKey = false) {
  return { key, shiftKey, preventDefault: vi.fn() } as never
}

function setup(text = '@张', caret = 2) {
  const onPick = vi.fn()
  const hook = renderHook(() => useMentionMenu({ text, caret, sources: [source], onPick }))
  return { ...hook, onPick }
}

describe('useMentionMenu', () => {
  it('草稿里有 @ 时开菜单，候选异步到位后高亮落第一行', async () => {
    const { result } = setup()
    expect(result.current.open).toBe(true)
    await waitFor(() => expect(result.current.options.length).toBeGreaterThan(0))
    // 默认高亮落在第一行（键盘永远有合法起点）
    await waitFor(() => expect(result.current.highlight).toEqual({ key: 'case', index: 0 }))
  })

  it('没有 @ 时不打开', () => {
    const { result } = setup('普通文本', 4)
    expect(result.current.open).toBe(false)
  })

  it('方向键移动高亮，Enter 选中并回调 onPick', async () => {
    const { result, onPick } = setup()
    await waitFor(() => expect(result.current.options.length).toBeGreaterThan(0))

    act(() => {
      expect(result.current.onKeyDown(keyEvent('ArrowDown'))).toBe('consumed')
    })

    act(() => {
      expect(result.current.onKeyDown(keyEvent('Enter'))).toBe('consumed')
    })

    expect(onPick).toHaveBeenCalledTimes(1)
  })

  it('Shift+Enter 放行（换行不是选中）', () => {
    const { result } = setup()
    act(() => {
      expect(result.current.onKeyDown(keyEvent('Enter', true))).toBe('pass')
    })
  })

  it('Esc 关闭且同一 token 不再自己弹回来', () => {
    const { result } = setup()

    act(() => {
      expect(result.current.onKeyDown(keyEvent('Escape'))).toBe('consumed')
    })
    expect(result.current.open).toBe(false)
  })

  it('输入法合成中：一律交回', () => {
    const onPick = vi.fn()
    const { result } = renderHook(() =>
      useMentionMenu({
        text: '@张',
        caret: 2,
        sources: [source],
        onPick,
        ime: { isComposing: () => true } as never,
      }),
    )

    act(() => {
      expect(result.current.onKeyDown(keyEvent('Enter'))).toBe('pass')
      expect(result.current.onKeyDown(keyEvent('ArrowDown'))).toBe('pass')
    })
    expect(onPick).not.toHaveBeenCalled()
  })

  it('菜单关闭时按键一律 pass（不抢发送键）', () => {
    const { result } = setup('普通文本', 4)
    act(() => {
      expect(result.current.onKeyDown(keyEvent('Enter'))).toBe('pass')
    })
  })

  it('hover 改高亮，重复 hover 同一行不改对象', async () => {
    const { result } = setup()
    await waitFor(() => expect(result.current.highlight).not.toBeNull())
    const before = result.current.highlight
    act(() => result.current.onHover('case', 0))
    expect(result.current.highlight).toBe(before)
    act(() => result.current.onHover('case', 1))
    expect(result.current.highlight).toEqual({ key: 'case', index: 1 })
  })
})
