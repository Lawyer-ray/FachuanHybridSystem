// @vitest-environment jsdom
/**
 * 前端焦点探针（`useActivityProbe`）的上报口径。
 *
 * 1. **路由切换才记 dwell，且短于 800ms 不记**：切来切去产生的碎停留没有分析价值，
 *    还会把队列冲满。
 * 2. **2s 批量节流**：每次路由都同步上报会把探针变成流量放大器。
 * 3. **卸载时必须 flush**：不 flush 的话，用户关标签页前最后一段停留直接丢。
 * 4. **`enabled=false` 一条都不上报**：未登录壳层不许探。
 */
import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

type Event = { kind: string; route: string; dwell_ms?: number; is_typing?: boolean }

const mocks = vi.hoisted(() => ({ reportClientEvents: vi.fn(async (_events: Event[]) => 0) }))

vi.mock('../api', () => ({ reportClientEvents: mocks.reportClientEvents }))

import { useActivityProbe } from './use-activity-probe'

function reported(): Event[] {
  return mocks.reportClientEvents.mock.calls.flatMap((call) => call[0] ?? [])
}

beforeEach(() => {
  mocks.reportClientEvents.mockClear()
  vi.useFakeTimers()
})

afterEach(() => {
  vi.useRealTimers()
})

describe('useActivityProbe', () => {
  it('2s 节流后批量上报 nav 事件', () => {
    renderHook(() => useActivityProbe('/cases'))

    expect(mocks.reportClientEvents).not.toHaveBeenCalled() // 还没到节流窗口

    act(() => {
      vi.advanceTimersByTime(2_000)
    })

    const events = reported()
    expect(events).toHaveLength(1)
    expect(events[0]).toMatchObject({ kind: 'nav', route: '/cases' })
  })

  it('路由切换时补一条上一页的 dwell（停留够长才记）', () => {
    const { rerender } = renderHook(({ path }) => useActivityProbe(path), { initialProps: { path: '/cases' } })
    act(() => {
      vi.advanceTimersByTime(2_000)
    })
    act(() => {
      vi.advanceTimersByTime(900)
    })

    rerender({ path: '/contracts' })
    act(() => {
      vi.advanceTimersByTime(2_000)
    })

    const dwell = reported().filter((event) => event.kind === 'dwell')
    expect(dwell).toHaveLength(1)
    expect(dwell[0]?.route).toBe('/cases')
    expect(dwell[0]?.dwell_ms).toBeGreaterThanOrEqual(800)
  })

  it('停留不足 800ms 的切页不记 dwell', () => {
    const { rerender } = renderHook(({ path }) => useActivityProbe(path), { initialProps: { path: '/cases' } })
    act(() => {
      vi.advanceTimersByTime(100)
    })

    rerender({ path: '/contracts' })
    act(() => {
      vi.advanceTimersByTime(2_000)
    })

    expect(reported().some((event) => event.kind === 'dwell')).toBe(false)
  })

  it('卸载时 flush 未到窗口的事件', () => {
    const { unmount } = renderHook(() => useActivityProbe('/cases'))

    expect(mocks.reportClientEvents).not.toHaveBeenCalled()
    unmount()

    expect(reported().map((event) => event.kind)).toContain('nav')
  })

  it('切到后台时立刻 flush，并把「正在输入」带进 dwell', () => {
    renderHook(() => useActivityProbe('/cases'))
    act(() => {
      vi.advanceTimersByTime(1_000)
    })

    const input = document.createElement('input')
    document.body.appendChild(input)
    act(() => {
      input.dispatchEvent(new KeyboardEvent('keydown', { bubbles: true }))
    })

    act(() => {
      Object.defineProperty(document, 'visibilityState', { value: 'hidden', configurable: true })
      document.dispatchEvent(new Event('visibilitychange'))
    })

    const dwell = reported().filter((event) => event.kind === 'dwell')
    expect(dwell).toHaveLength(1)
    expect(dwell[0]?.is_typing).toBe(true)

    // 回到前台后重新计时，不该多出事件
    const before = reported().length
    act(() => {
      Object.defineProperty(document, 'visibilityState', { value: 'visible', configurable: true })
      document.dispatchEvent(new Event('visibilitychange'))
      vi.advanceTimersByTime(2_000)
    })
    expect(reported().length).toBe(before)

    input.remove()
  })

  it('非输入控件的按键不算输入态', () => {
    renderHook(() => useActivityProbe('/cases'))

    act(() => {
      document.body.dispatchEvent(new KeyboardEvent('keydown', { bubbles: true }))
      vi.advanceTimersByTime(2_000)
    })

    expect(reported()[0]).toMatchObject({ kind: 'nav', is_typing: false })
  })

  it('enabled=false 时一条都不上报', () => {
    renderHook(() => useActivityProbe('/cases', false))
    act(() => {
      vi.advanceTimersByTime(5_000)
    })

    expect(mocks.reportClientEvents).not.toHaveBeenCalled()
  })
})
