// @vitest-environment jsdom
/**
 * 「页号 → 段 → 页卡 → 滚动」这一套跳转。
 *
 * 这套代码是从四处几乎相同的实现合并来的，所以它的价值全在**边界**上——合并前
 * 每个副本各错一处，且都表现为「点了没反应」（没有报错）：
 * ① 找不到页卡 / 找不到段时**不能抛**，也不能把用户的焦点拽到别处；
 * ② `onLocateBlock(null)` 只清高亮、不滚动（「取消定位」不该把视线又拽走）；
 * ③ 引擎分歧必须按**唯一键**定位，不能按页号 `find`——一页多条分歧时按页号永远命中第一条。
 */
import { act, renderHook } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { EngineDisagreement, Segment } from '../../types'

const scrollToEngineRects = vi.hoisted(() => vi.fn())
vi.mock('./scroll-to-rect', () => ({ scrollToEngineRects }))

import { scrollToPage, useGotoPage } from './use-goto-page'

const pageKey = (mi: number, p: number) => ({ mi, p }) as Segment['refs'][number]
const seg = (id: string, refs: Segment['refs']): Segment =>
  ({ id, t: '正文', fn: id, refs, manual: false }) as Segment

// 三段：A 有第 1、3 页（跳号，模拟切页后），B 也有第 1 页，C 有第 7 页
const SEGS = [seg('A', [pageKey(0, 1), pageKey(0, 3)]), seg('B', [pageKey(1, 1)]), seg('C', [pageKey(2, 7)])]

let scrolled: Element[] = []

beforeEach(() => {
  scrolled = []
  scrollToEngineRects.mockClear()
  document.body.innerHTML = [
    '<div data-mi="0" data-p="1"></div>',
    '<div data-mi="0" data-p="3"></div>',
    '<div data-mi="1" data-p="1"></div>',
    // 故意不放 data-mi=2 / data-p=7：模拟「页已随段被切掉」
  ].join('')
  Element.prototype.scrollIntoView = vi.fn(function (this: Element) {
    scrolled.push(this)
  }) as unknown as Element['scrollIntoView']
})

function setup(overrides: Partial<Parameters<typeof useGotoPage>[0]> = {}) {
  const onFocusSeg = vi.fn()
  const onHighlightBlock = vi.fn()
  const onHighlightEngine = vi.fn()
  const engineKeys = ['A:1:0', 'A:1:1', 'C:7:0']
  const engineDisagreements = [
    { page_no: 1, blocks: [{ x: 1, y: 2, w: 3, h: 4 }] },
    { page_no: 1, blocks: [] },
    { page_no: 7 },
  ] as unknown as EngineDisagreement[]
  const { result } = renderHook(() =>
    useGotoPage({
      segs: SEGS,
      onFocusSeg,
      onHighlightBlock,
      onHighlightEngine,
      engineKeys,
      engineDisagreements,
      ...overrides,
    }),
  )
  return { api: result.current, onFocusSeg, onHighlightBlock, onHighlightEngine }
}

describe('scrollToPage', () => {
  it('页卡在就居中平滑滚过去', () => {
    scrollToPage(0, 3)
    expect(scrolled).toHaveLength(1)
    expect(Element.prototype.scrollIntoView).toHaveBeenCalledWith({ behavior: 'smooth', block: 'center' })
  })

  it('页卡不在就什么都不做（不抛错、不误滚）', () => {
    expect(() => scrollToPage(2, 7)).not.toThrow()
    expect(scrolled).toHaveLength(0)
  })
})

describe('onGotoSegmentPage：按段定位', () => {
  it('段里有这一页 → 聚焦该段并滚到对应页卡', () => {
    const { api, onFocusSeg } = setup()
    act(() => api.onGotoSegmentPage(0, 3))
    expect(onFocusSeg).toHaveBeenCalledWith(0)
    expect(scrolled).toHaveLength(1)
  })

  it('段里没有这一页 → 既不聚焦也不滚动', () => {
    const { api, onFocusSeg } = setup()
    act(() => api.onGotoSegmentPage(1, 3))
    expect(onFocusSeg).not.toHaveBeenCalled()
    expect(scrolled).toHaveLength(0)
  })

  it('段下标越界也不抛', () => {
    const { api, onFocusSeg } = setup()
    expect(() => act(() => api.onGotoSegmentPage(99, 1))).not.toThrow()
    expect(onFocusSeg).not.toHaveBeenCalled()
  })
})

describe('onGotoAnyPage：全本视角只给页号', () => {
  it('同一页码出现多次时取第一个能定位到的段', () => {
    const { api, onFocusSeg } = setup()
    act(() => api.onGotoAnyPage(1))
    expect(onFocusSeg).toHaveBeenCalledWith(0)
  })

  it('整本都没有这个页码就不动', () => {
    const { api, onFocusSeg } = setup()
    act(() => api.onGotoAnyPage(42))
    expect(onFocusSeg).not.toHaveBeenCalled()
    expect(scrolled).toHaveLength(0)
  })

  it('找到段但页卡已被切掉时，聚焦但不滚（交给界面自己稳定）', () => {
    const { api, onFocusSeg } = setup()
    act(() => api.onGotoAnyPage(7))
    expect(onFocusSeg).toHaveBeenCalledWith(2)
    expect(scrolled).toHaveLength(0)
  })
})

describe('onLocateBlock：右栏一条 → 原页', () => {
  it('传 null 只清高亮、不滚动（取消定位不该把视线拽走）', () => {
    const { api, onHighlightBlock } = setup()
    act(() => api.onLocateBlock(null))
    expect(onHighlightBlock).toHaveBeenCalledWith(null)
    expect(scrolled).toHaveLength(0)
  })

  it('键里的段找不到时只高亮', () => {
    const { api, onHighlightBlock } = setup()
    act(() => api.onLocateBlock('Z:3:0'))
    expect(onHighlightBlock).toHaveBeenCalledWith('Z:3:0')
    expect(scrolled).toHaveLength(0)
  })

  it('键里的页在段内找不到时只高亮（跳号序列不能靠减法定位）', () => {
    const { api } = setup()
    act(() => api.onLocateBlock('A:2:0'))
    expect(scrolled).toHaveLength(0)
  })

  it('正常键 → 高亮 + 滚到那一页', () => {
    const { api, onHighlightBlock } = setup()
    act(() => api.onLocateBlock('A:3:1'))
    expect(onHighlightBlock).toHaveBeenCalledWith('A:3:1')
    expect(scrolled).toHaveLength(1)
  })
})

describe('onJumpEngineDisagreement：按唯一键定位', () => {
  it('一页多条分歧时按 key 取到对应那条的块坐标（不能按页号命中第一条）', () => {
    const { api, onHighlightEngine } = setup()
    act(() => api.onJumpEngineDisagreement(1, 'A:1:1'))
    expect(onHighlightEngine).toHaveBeenCalledWith('A:1:1')
    // 第 2 条分歧的 blocks 是空数组：必须是它，而不是第 1 条那一组坐标
    expect(scrollToEngineRects).toHaveBeenCalledWith(0, 1, [])
  })

  it('取第一条时带上它自己的块坐标', () => {
    const { api } = setup()
    act(() => api.onJumpEngineDisagreement(1, 'A:1:0'))
    expect(scrollToEngineRects).toHaveBeenCalledWith(0, 1, [{ x: 1, y: 2, w: 3, h: 4 }])
  })

  it('页找不到时只记高亮，不滚不画框', () => {
    const { api, onHighlightEngine } = setup()
    act(() => api.onJumpEngineDisagreement(42, 'X:42:0'))
    expect(onHighlightEngine).toHaveBeenCalledWith('X:42:0')
    expect(scrollToEngineRects).not.toHaveBeenCalled()
  })

  it('块坐标缺失（约 11%）时保持「只跳页」不伪造精度', () => {
    const { api } = setup()
    act(() => api.onJumpEngineDisagreement(7, 'C:7:0'))
    // 第 7 页的页卡被切掉了：页跳不过去，但块坐标仍按 [] 传（函数内部会自行返回）
    expect(scrollToEngineRects).toHaveBeenCalledWith(2, 7, [])
  })
})
