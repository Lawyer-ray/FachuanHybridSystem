// @vitest-environment jsdom
/**
 * useRailResize 测试（jsdom）。
 *
 * 核心不变量：
 * - 宽度钳制在 [MIN_WIDTH, 面板宽 - CHAT_MIN]；panelWidth 未知（0）时不钳上限
 * - 拖动中直改 rail 的 `--copilot-rail-w` CSS 变量、不触发 React 重渲染；
 *   松手才提交 state 并持久化
 * - 只响应主键（button === 0）
 * - pointercancel 与 pointerup 等价收尾，userSelect 复原值而非清空
 *
 * 「pointercancel」这条是本次修的缺陷：触摸/笔被系统手势打断时浏览器只发
 * pointercancel，漏掉它则 userSelect: none 永久残留、整页选不中文字。
 */
import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'

import { useRailResize } from './use-rail-resize'

const RAIL_WIDTH_KEY = 'copilot:rail-width'
const PANEL_WIDTH = 800

function pointer(type: string, clientX: number, button = 0) {
  const e = new Event(type, { bubbles: true, cancelable: true }) as Event & {
    clientX?: number
    button?: number
  }
  e.clientX = clientX
  e.button = button
  return e
}

beforeEach(() => {
  localStorage.clear()
  document.body.style.userSelect = ''
  document.body.style.cursor = ''
})

afterEach(() => {
  document.body.style.userSelect = ''
  document.body.style.cursor = ''
})

describe('useRailResize：初始宽度', () => {
  it('默认 300，能读清相近的中文会话名', () => {
    const { result } = renderHook(() => useRailResize(PANEL_WIDTH))
    expect(result.current.width).toBe(300)
  })

  it.each([180, 220, 259])('旧窄栏偏好 %i 不能重新挤窄列表，也不擅自重写偏好', (stored) => {
    localStorage.setItem(RAIL_WIDTH_KEY, String(stored))
    const { result } = renderHook(() => useRailResize(PANEL_WIDTH))
    expect(result.current.width).toBe(300)
    expect(localStorage.getItem(RAIL_WIDTH_KEY)).toBe(String(stored))
  })

  it('缩小宿主时保留 320 的正文空间，重新展开恢复偏好', () => {
    localStorage.setItem(RAIL_WIDTH_KEY, '380')
    const { result, rerender } = renderHook((width) => useRailResize(width), { initialProps: PANEL_WIDTH })
    expect(result.current.width).toBe(380)
    rerender(600)
    expect(result.current.width).toBe(280)
    rerender(580)
    expect(result.current.width).toBe(260)
    rerender(PANEL_WIDTH)
    expect(result.current.width).toBe(380)
    expect(localStorage.getItem(RAIL_WIDTH_KEY)).toBe('380')
  })

  it('合法记忆值沿用', () => {
    localStorage.setItem(RAIL_WIDTH_KEY, '300')
    const { result } = renderHook(() => useRailResize(PANEL_WIDTH))
    expect(result.current.width).toBe(300)
  })

  it('低于下限的记忆值回落默认', () => {
    localStorage.setItem(RAIL_WIDTH_KEY, '100')
    const { result } = renderHook(() => useRailResize(PANEL_WIDTH))
    expect(result.current.width).toBe(300)
  })

  it('记忆值非数字回落默认', () => {
    localStorage.setItem(RAIL_WIDTH_KEY, 'abc')
    const { result } = renderHook(() => useRailResize(PANEL_WIDTH))
    expect(result.current.width).toBe(300)
  })

  it('超过「面板宽 - 对话区最小宽」的记忆值被钳制', () => {
    // 上限 = 800 - 320 = 480
    localStorage.setItem(RAIL_WIDTH_KEY, '900')
    const { result } = renderHook(() => useRailResize(PANEL_WIDTH))
    expect(result.current.width).toBe(480)
  })

  it('panelWidth 未知（0）时不钳上限（单测直接渲染侧栏的场景）', () => {
    localStorage.setItem(RAIL_WIDTH_KEY, '900')
    const { result } = renderHook(() => useRailResize(0))
    expect(result.current.width).toBe(900)
  })
})

describe('useRailResize：拖拽', () => {
  it('非主键按下不启动拖拽', () => {
    const { result } = renderHook(() => useRailResize(PANEL_WIDTH))
    act(() => {
      result.current.onHandlePointerDown(pointer('pointerdown', 100, 2) as never)
    })
    expect(document.body.style.userSelect).toBe('')
    expect(document.body.style.cursor).toBe('')
  })

  it('拖动中直改 CSS 变量，松手才提交 state 并持久化', () => {
    const { result } = renderHook(() => useRailResize(PANEL_WIDTH))
    const node = document.createElement('div')
    document.body.appendChild(node)
    act(() => {
      result.current.setRailRef(node)
    })

    act(() => {
      result.current.onHandlePointerDown(pointer('pointerdown', 100) as never)
    })
    expect(document.body.style.userSelect).toBe('none')
    expect(document.body.style.cursor).toBe('col-resize')

    // 侧栏在左，向右拖 100px → 300 + 100 = 400
    act(() => {
      window.dispatchEvent(pointer('pointermove', 200))
    })
    expect(node.style.getPropertyValue('--copilot-rail-w')).toBe('400px')
    // 此时 state 尚未提交
    expect(result.current.width).toBe(300)

    act(() => {
      window.dispatchEvent(pointer('pointerup', 200))
    })
    expect(result.current.width).toBe(400)
    expect(localStorage.getItem(RAIL_WIDTH_KEY)).toBe('400')
    expect(document.body.style.userSelect).toBe('')
    expect(document.body.style.cursor).toBe('')
    node.remove()
  })

  it('向左拖变窄，但不低于最小宽度', () => {
    const { result } = renderHook(() => useRailResize(PANEL_WIDTH))
    act(() => {
      result.current.onHandlePointerDown(pointer('pointerdown', 500) as never)
    })
    act(() => {
      window.dispatchEvent(pointer('pointermove', -5000))
    })
    act(() => {
      window.dispatchEvent(pointer('pointerup', -5000))
    })
    expect(result.current.width).toBe(260)
  })

  it('pointercancel 也收尾：提交宽度并复位样式（触摸被系统手势打断）', () => {
    const { result } = renderHook(() => useRailResize(PANEL_WIDTH))
    const node = document.createElement('div')
    document.body.appendChild(node)
    act(() => {
      result.current.setRailRef(node)
    })

    act(() => {
      result.current.onHandlePointerDown(pointer('pointerdown', 100) as never)
    })
    act(() => {
      window.dispatchEvent(pointer('pointermove', 200))
    })

    act(() => {
      window.dispatchEvent(pointer('pointercancel', 200))
    })
    expect(result.current.width).toBe(400)
    expect(document.body.style.userSelect).toBe('')
    expect(document.body.style.cursor).toBe('')
    node.remove()
  })

  it('拖拽结束把 userSelect 还原成原值而不是清空', () => {
    document.body.style.userSelect = 'text'
    const { result } = renderHook(() => useRailResize(PANEL_WIDTH))

    act(() => {
      result.current.onHandlePointerDown(pointer('pointerdown', 100) as never)
    })
    expect(document.body.style.userSelect).toBe('none')

    act(() => {
      window.dispatchEvent(pointer('pointerup', 100))
    })
    expect(document.body.style.userSelect).toBe('text')
  })

  it('卸载时收尾进行中的拖拽：userSelect 不残留', () => {
    const { result, unmount } = renderHook(() => useRailResize(PANEL_WIDTH))
    act(() => {
      result.current.onHandlePointerDown(pointer('pointerdown', 100) as never)
    })
    expect(document.body.style.userSelect).toBe('none')

    unmount()
    expect(document.body.style.userSelect).toBe('')
    expect(document.body.style.cursor).toBe('')
  })

  it('在收窄的宿主上只点击分隔条，不能把临时上限保存成新偏好', () => {
    localStorage.setItem(RAIL_WIDTH_KEY, '380')
    const { result } = renderHook(() => useRailResize(600))
    expect(result.current.width).toBe(280)
    act(() => result.current.onHandlePointerDown(pointer('pointerdown', 100) as never))
    act(() => { window.dispatchEvent(pointer('pointerup', 100)) })
    expect(localStorage.getItem(RAIL_WIDTH_KEY)).toBe('380')
  })

  it('未移动直接松手：不写 localStorage', () => {
    const { result } = renderHook(() => useRailResize(PANEL_WIDTH))
    act(() => {
      result.current.onHandlePointerDown(pointer('pointerdown', 100) as never)
    })
    act(() => {
      window.dispatchEvent(pointer('pointerup', 100))
    })
    expect(localStorage.getItem(RAIL_WIDTH_KEY)).toBeNull()
  })
})
