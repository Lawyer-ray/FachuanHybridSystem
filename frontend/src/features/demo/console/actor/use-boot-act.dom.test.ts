// @vitest-environment jsdom
/**
 * 「从第 N 幕进入」（jsdom）。
 *
 * 这条 hook 只回答一件事：落地时**要不要自动开演、演第几幕**。它的四个边界值都是
 * 现场入口，错一个主持人就懵：
 * - `?demoAct=0` = 回开场封面（倒计时退回未开始）；
 * - `?demoAct=1..6` = 直接开演第 N 幕（排练单幕 / 救场的主要手段）；
 * - `?demoAct=7`（=`ACTS.length + 1`）= 收尾的开源页，**只跳转、不复位**演示库；
 * - 打错数字（99）必须打一条 warn —— 屏幕上什么都没发生时，日志是唯一的线索。
 *
 * 另外两条是「跑一次就消费」：`StrictMode` 双挂载和 `onAct` 引用变化都不能把同一幕演两遍，
 * 否则第 1 幕会再上传一份 45 页扫描件。
 */
import { renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({ returnToOpening: vi.fn() }))

vi.mock('./return-to-opening', () => ({ returnToOpening: h.returnToOpening }))

import { requestActAutostart } from '../demo-mode'
import { ACTS, OUTRO_CHAPTER } from './acts'
import { useBootAct } from './use-boot-act'

/** 把地址栏换成带查询参数的样子（hook 读 `window.location.search`） */
function go(search: string): void {
  window.history.replaceState({}, '', `/${search}`)
}

/** jsdom 的 `window.location` 不可写，只能整对象替换成带 spy 的副本 */
function stubAssign(): { assign: ReturnType<typeof vi.fn>; restore: () => void } {
  const assign = vi.fn()
  const original = window.location
  Object.defineProperty(window, 'location', { value: { ...original, assign }, writable: true, configurable: true })
  return {
    assign,
    restore: () => {
      Object.defineProperty(window, 'location', { value: original, writable: true, configurable: true })
    },
  }
}

/** warn 单独留一个句柄：主持人打错幕号时，屏幕上什么都没发生，日志是唯一线索 */
const warn = vi.fn()

beforeEach(() => {
  go('')
  window.sessionStorage.clear()
  h.returnToOpening.mockResolvedValue(undefined)
  warn.mockClear()
  vi.spyOn(console, 'warn').mockImplementation(warn)
})

afterEach(() => {
  vi.restoreAllMocks()
})

describe('useBootAct', () => {
  it('?demoAct=3 → 落地就开演第 3 幕（下标 2）', () => {
    go('?demoAct=3')
    const onAct = vi.fn()
    renderHook(() => useBootAct(onAct))

    expect(onAct).toHaveBeenCalledTimes(1)
    expect(onAct).toHaveBeenCalledWith(2)
  })

  it('只跑一次：onAct 换了引用重渲染也不会把同一幕演第二遍', () => {
    go('?demoAct=2')
    const first = vi.fn()
    const { rerender } = renderHook(({ onAct }: { onAct: (index: number) => void }) => useBootAct(onAct), {
      initialProps: { onAct: first },
    })
    const second = vi.fn()
    rerender({ onAct: second })

    expect(first).toHaveBeenCalledTimes(1)
    expect(first).toHaveBeenCalledWith(1)
    expect(second).not.toHaveBeenCalled()
  })

  it('什么都没要求（没有 demoAct、也没有 autostart）→ 不开演', () => {
    const onAct = vi.fn()
    renderHook(() => useBootAct(onAct))

    expect(onAct).not.toHaveBeenCalled()
    expect(h.returnToOpening).not.toHaveBeenCalled()
  })

  it('?demoAct=0 → 回开场封面（走 returnToOpening，不演任何一幕）', () => {
    go('?demoAct=0')
    const onAct = vi.fn()
    renderHook(() => useBootAct(onAct))

    expect(h.returnToOpening).toHaveBeenCalledTimes(1)
    expect(onAct).not.toHaveBeenCalled()
  })

  it(`?demoAct=${OUTRO_CHAPTER.no} → 整页跳去开源收尾页，且不复位演示库`, () => {
    go(`?demoAct=${OUTRO_CHAPTER.no}`)
    const { assign, restore } = stubAssign()
    const onAct = vi.fn()
    try {
      renderHook(() => useBootAct(onAct))

      expect(assign).toHaveBeenCalledTimes(1)
      expect(assign).toHaveBeenCalledWith(OUTRO_CHAPTER.path)
      // 收尾页要留着现场刚演出来的那一套，所以不调 returnToOpening
      expect(h.returnToOpening).not.toHaveBeenCalled()
      expect(onAct).not.toHaveBeenCalled()
    } finally {
      restore()
    }
  })

  it(`?demoAct 超过 ${OUTRO_CHAPTER.no}（打错数字）→ 打 warn 点名，别静默什么都不做`, () => {
    go('?demoAct=99')
    const onAct = vi.fn()
    renderHook(() => useBootAct(onAct))

    expect(onAct).not.toHaveBeenCalled()
    const message = String(warn.mock.calls[0]?.[0] ?? '')
    expect(message).toContain('超出范围')
    expect(message).toContain('99')
    expect(message).toContain(String(ACTS.length))
  })

  it('开场页点「进入演示」留下的 autostart=1 → 开演第 1 幕，并把键消费掉（刷新不再重播）', () => {
    requestActAutostart(1)
    const onAct = vi.fn()
    renderHook(() => useBootAct(onAct))

    expect(onAct).toHaveBeenCalledWith(0)
    // 读一次就删：再挂一次不该再演
    const again = vi.fn()
    renderHook(() => useBootAct(again))
    expect(again).not.toHaveBeenCalled()
  })

  it('地址栏优先于 autostart（两个入口打架时以地址栏为准）', () => {
    go('?demoAct=2')
    requestActAutostart(5)
    const onAct = vi.fn()
    renderHook(() => useBootAct(onAct))

    expect(onAct).toHaveBeenCalledWith(1)
  })
})
