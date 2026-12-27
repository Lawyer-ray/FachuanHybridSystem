// @vitest-environment jsdom
/**
 * useDelayedLoading（详情骨架 300ms 延迟门）单测。
 *
 * 锁三条：门槛内不显示（快请求不闪骨架）、满 300ms 才显示、加载完成立即隐藏
 * （不延迟隐藏，也不留野定时器）。
 */
import { act, renderHook } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { useDelayedLoading } from './useDelayedLoading'

afterEach(() => {
  vi.useRealTimers()
})

describe('useDelayedLoading', () => {
  it('未加载时恒为 false', () => {
    vi.useFakeTimers()
    const { result } = renderHook(() => useDelayedLoading(false))
    expect(result.current).toBe(false)
    act(() => {
      vi.advanceTimersByTime(1000)
    })
    expect(result.current).toBe(false)
  })

  it('0ms 与 299ms 都不显示，300ms 才返回 true', () => {
    vi.useFakeTimers()
    const { result } = renderHook(() => useDelayedLoading(true))
    expect(result.current).toBe(false)
    act(() => {
      vi.advanceTimersByTime(299)
    })
    expect(result.current).toBe(false)
    act(() => {
      vi.advanceTimersByTime(1)
    })
    expect(result.current).toBe(true)
  })

  it('300ms 内加载完成：始终 false，不闪骨架', () => {
    vi.useFakeTimers()
    const { result, rerender } = renderHook(
      ({ loading }: { loading: boolean }) => useDelayedLoading(loading),
      { initialProps: { loading: true } },
    )
    act(() => {
      vi.advanceTimersByTime(299)
    })
    rerender({ loading: false })
    expect(result.current).toBe(false)
    // 已到点也不该被旧定时器翻回 true
    act(() => {
      vi.advanceTimersByTime(1000)
    })
    expect(result.current).toBe(false)
  })

  it('骨架已显示后加载完成：立即 false（隐藏不延迟）', () => {
    vi.useFakeTimers()
    const { result, rerender } = renderHook(
      ({ loading }: { loading: boolean }) => useDelayedLoading(loading),
      { initialProps: { loading: true } },
    )
    act(() => {
      vi.advanceTimersByTime(300)
    })
    expect(result.current).toBe(true)
    rerender({ loading: false })
    expect(result.current).toBe(false)
  })

  it('delayMs <= 0 立即显示（测试与确定会慢的调用点）', () => {
    vi.useFakeTimers()
    const { result } = renderHook(() => useDelayedLoading(true, 0))
    expect(result.current).toBe(true)
  })

  it('卸载时清理定时器，不对已卸载组件 setState', () => {
    vi.useFakeTimers()
    const clearSpy = vi.spyOn(window, 'clearTimeout')
    const { unmount } = renderHook(() => useDelayedLoading(true))
    unmount()
    expect(clearSpy).toHaveBeenCalled()
    act(() => {
      vi.advanceTimersByTime(1000)
    })
    clearSpy.mockRestore()
  })
})
