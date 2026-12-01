// @vitest-environment jsdom
/**
 * 右栏拖拽宽度的持久化契约。
 *
 * 需求原话：「右边的侧边栏应该支持手动拖拽增加宽度，宽度记在 localStorage 里，
 * 下次保持同样宽度」。这里锁三件事：读写档、夹取上下界、拖拽期间不写盘。
 */
import { act, renderHook } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import {
  META_PROSE_MAX_WIDTH,
  META_PROSE_MIN_WIDTH,
  defaultMetaWidth,
  META_WIDTH_STORAGE_KEY,
  META_MAX_WIDTH,
  META_MIN_WIDTH,
  META_WIDE_DEFAULT,
  readMetaWidth,
  useMetaWidth,
} from './use-meta-width'

// 直接用实现导出的键：写死字符串会在换键（旧存档失效）时静默失配
const KEY = META_WIDTH_STORAGE_KEY

beforeEach(() => {
  localStorage.clear()
  vi.restoreAllMocks()
})

describe('readMetaWidth', () => {
  it('无存档返回 null（调用方用默认值）', () => {
    expect(readMetaWidth()).toBeNull()
  })

  it('存档被夹取到上下界内', () => {
    localStorage.setItem(KEY, '9999')
    expect(readMetaWidth()).toBe(META_MAX_WIDTH)
    localStorage.setItem(KEY, '1')
    expect(readMetaWidth()).toBe(META_MIN_WIDTH)
  })

  it('存档非法时退回 null，不抛', () => {
    localStorage.setItem(KEY, 'abc')
    expect(readMetaWidth()).toBeNull()
  })
})

describe('useMetaWidth', () => {
  it('优先用存档宽度', () => {
    localStorage.setItem(KEY, '420')
    const { result } = renderHook(() => useMetaWidth(false))
    expect(result.current.width).toBe(420)
  })

  it('无存档时宽屏按视口给、窄屏用抽屉默认宽', () => {
    // 默认宽随视口走，所以断言「落在那对上下限之间」，而不是钉死一个数字——
    // 钉死数字的话，换个视口跑这条用例就会假红
    const wide = renderHook(() => useMetaWidth(false)).result.current.width
    expect(wide).toBe(defaultMetaWidth(false))
    expect(wide).toBeGreaterThanOrEqual(META_PROSE_MIN_WIDTH)
    expect(wide).toBeLessThanOrEqual(META_PROSE_MAX_WIDTH)
    expect(renderHook(() => useMetaWidth(true)).result.current.width).toBe(META_WIDE_DEFAULT)
  })

  it('默认宽装得下一整句对账原文（128px 时代这条会红）', () => {
    // 「对账单发您邮箱了，三个结算期一共386,000。」22 个字，12px 字号约 264px；
    // 加上右栏左右内边距，360 是它落在两行内的下限
    expect(defaultMetaWidth(false)).toBeGreaterThanOrEqual(360)
  })

  it('拖拽期间只更新宽度，pointerup 才落盘', () => {
    localStorage.setItem(KEY, '300')
    const spy = vi.spyOn(Storage.prototype, 'setItem')
    const { result } = renderHook(() => useMetaWidth(false))

    const make = (type: string, clientX: number) =>
      ({ type, clientX, preventDefault: () => {}, currentTarget: { setPointerCapture() {}, releasePointerCapture() {} } }) as never

    act(() => result.current.onPointerDown(make('pointerdown', 500)))
    act(() => result.current.onPointerMove(make('pointermove', 400))) // 往左拖 100 → 变宽 100

    expect(result.current.width).toBe(400)
    // 拖拽中不写盘（localStorage 同步阻塞，每帧写会拖慢渲染）
    expect(spy.mock.calls.filter(([k]) => k === KEY)).toHaveLength(0)

    act(() => result.current.endDrag(make('pointerup', 400)))
    expect(spy.mock.calls.filter(([k]) => k === KEY)).toHaveLength(1)
    expect(localStorage.getItem(KEY)).toBe('400')
  })

  it('拖过界时夹在上下界内', () => {
    const { result } = renderHook(() => useMetaWidth(false))
    const make = (clientX: number) =>
      ({ clientX, preventDefault: () => {}, currentTarget: { setPointerCapture() {}, releasePointerCapture() {} } }) as never

    act(() => result.current.onPointerDown(make(0)))
    act(() => result.current.onPointerMove(make(-9999)))
    expect(result.current.width).toBe(META_MAX_WIDTH)

    act(() => result.current.onPointerMove(make(9999)))
    expect(result.current.width).toBe(META_MIN_WIDTH)
  })
})
