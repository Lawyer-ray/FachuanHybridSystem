/**
 * virtual-window 纯函数测试（node 环境，无 DOM / 无 React）。
 *
 * 压在这里的不变量（虚拟化最容易错、且错了最难看出来的是这三条）：
 * - **留白守恒**：`topSpacer + 已渲染行高 + bottomSpacer === 总高`——不成立滚动条
 *   长度就会在滚动中抖动；
 * - **窗口覆盖视口**：视口顶/底所在的行一定在 `[start, end)` 里，且不因为边界
 *   恰好贴合而多渲染一行；
 * - **锚点守恒**：前插历史 / 某行被实测改高之后，「同一条消息顶部的视口偏移」
 *   保持不变（下标会变，像素靠 `scrollTopOfAnchor` 补平）。
 */
import { describe, expect, it } from 'vitest'

import {
  VIRTUAL_ESTIMATE_HEIGHT,
  VIRTUAL_OVERSCAN,
  anchorAt,
  buildPrefix,
  rowIndexAt,
  scrollTopOfAnchor,
  totalHeight,
  windowOf,
} from './virtual-window'

/** 等高的 n 行，每行 `height` 像素 */
function uniform(count: number, height: number): number[] {
  return new Array<number>(count).fill(height)
}

/** 某窗口「已渲染行高之和」——留白守恒等式里的那一项 */
function renderedHeight(heights: readonly number[], start: number, end: number): number {
  let sum = 0
  for (let i = start; i < end; i += 1) sum += heights[i] ?? 0
  return sum
}

describe('buildPrefix / totalHeight：前缀和', () => {
  it('prefix[i] = 前 i 行累计高，长度恒为行数 + 1', () => {
    expect(buildPrefix([100, 40, 60])).toEqual([0, 100, 140, 200])
    expect(buildPrefix([])).toEqual([0])
  })

  it('负值按 0 处理（测量失败时不拖垮后面的行）', () => {
    expect(buildPrefix([100, -50, 30])).toEqual([0, 100, 100, 130])
  })

  it('totalHeight 是最后一项；空清单为 0', () => {
    expect(totalHeight(buildPrefix([10, 20]))).toBe(30)
    expect(totalHeight(buildPrefix([]))).toBe(0)
  })
})

describe('rowIndexAt：像素 → 行', () => {
  const prefix = buildPrefix(uniform(4, 100)) // 行 0..3，各 100

  it('落在行内返回该行；恰好贴行边界算下一行', () => {
    expect(rowIndexAt(prefix, 0)).toBe(0)
    expect(rowIndexAt(prefix, 99)).toBe(0)
    expect(rowIndexAt(prefix, 100)).toBe(1)
    expect(rowIndexAt(prefix, 250)).toBe(2)
  })

  it('越界钳到首行 / 末行（滚动回弹的负 scrollTop 不会算出 -1）', () => {
    expect(rowIndexAt(prefix, -40)).toBe(0)
    expect(rowIndexAt(prefix, 10_000)).toBe(3)
  })

  it('零高度行不占位置：像素跨过它落到下一行', () => {
    const zero = buildPrefix([100, 0, 100])
    expect(rowIndexAt(zero, 100)).toBe(2)
  })

  it('空清单返回 0（调用方另有空清单短路，这里只是不让它崩）', () => {
    expect(rowIndexAt(buildPrefix([]), 0)).toBe(0)
  })
})

describe('windowOf：渲染窗口与留白', () => {
  it('空清单：窗口全 0，不渲染任何行', () => {
    expect(windowOf(buildPrefix([]), 0, 600)).toEqual({
      start: 0,
      end: 0,
      topSpacer: 0,
      bottomSpacer: 0,
    })
  })

  it('overscan = 0 时窗口恰好覆盖视口（上下各不外扩）', () => {
    // 行高 60，视口 600 高：滚到 0 覆盖行 0..9
    const win = windowOf(buildPrefix(uniform(50, 60)), 0, 600, 0)
    expect(win).toMatchObject({ start: 0, end: 10, topSpacer: 0 })
  })

  it('默认 overscan 上下各多渲染 VIRTUAL_OVERSCAN 行，顶部不足时只裁上不裁下', () => {
    const heights = uniform(50, 60)
    const atTop = windowOf(buildPrefix(heights), 0, 600)
    expect(atTop.start).toBe(0) // 上界被清单头顶挡住
    expect(atTop.end).toBe(10 + VIRTUAL_OVERSCAN)
    const mid = windowOf(buildPrefix(heights), 600, 600) // 顶行 = 10，底行 = 19
    expect(mid.start).toBe(10 - VIRTUAL_OVERSCAN)
    expect(mid.end).toBe(20 + VIRTUAL_OVERSCAN)
  })

  it('滚到底部：end 到清单末尾，bottomSpacer 归零', () => {
    const heights = uniform(50, 60) // 总高 3000
    const win = windowOf(buildPrefix(heights), 3000 - 600, 600)
    expect(win.end).toBe(50)
    expect(win.bottomSpacer).toBe(0)
  })

  it('留白守恒：topSpacer + 已渲染行高 + bottomSpacer === 总高（多个滚动位置）', () => {
    const heights = [180, 60, 420, 90, 60, 300, 60, 60, 1200, 60, 74, 60]
    const prefix = buildPrefix(heights)
    const total = totalHeight(prefix)
    for (const scrollTop of [-100, 0, 37, 500, 1200, 2400, 3000, 99_999]) {
      const win = windowOf(prefix, scrollTop, 600)
      expect(win.topSpacer + renderedHeight(heights, win.start, win.end) + win.bottomSpacer).toBe(total)
    }
  })

  it('窗口覆盖视口：视口顶/底所在的行都在 [start, end) 内', () => {
    const heights = [180, 60, 420, 90, 60, 300, 60, 60, 1200, 60, 74, 60]
    const prefix = buildPrefix(heights)
    for (const scrollTop of [0, 260, 700, 1500]) {
      const win = windowOf(prefix, scrollTop, 500, 0)
      expect(win.start).toBeLessThanOrEqual(rowIndexAt(prefix, scrollTop))
      expect(win.end).toBeGreaterThan(rowIndexAt(prefix, scrollTop + 499))
    }
  })

  it('视口底边恰好贴行边界时不渲染那一行（不加 overscan）', () => {
    // 行高 60、滚到 0、视口 600：行 10 的顶边正好在视口底边，一像素没露
    const win = windowOf(buildPrefix(uniform(50, 60)), 0, 600, 0)
    expect(win.end).toBe(10)
  })

  it('视口高度未测量（0）：只渲染起始行 + 上下 overscan，不返回空窗口', () => {
    // 顶行 = 300 / 60 = 5；没有视口高度时底边就是顶边本身，窗口 = 5 ± overscan
    const win = windowOf(buildPrefix(uniform(20, 60)), 300, 0, VIRTUAL_OVERSCAN)
    expect(win).toMatchObject({ start: 5 - VIRTUAL_OVERSCAN, end: 5 + 1 + VIRTUAL_OVERSCAN })
  })
})

describe('anchorAt / scrollTopOfAnchor：锚点守恒', () => {
  it('anchorAt 是 scrollTopOfAnchor 的逆运算（round trip）', () => {
    const prefix = buildPrefix([180, 60, 420, 90])
    for (const scrollTop of [0, 100, 240, 500]) {
      const anchor = anchorAt(prefix, scrollTop)
      expect(scrollTopOfAnchor(prefix, anchor.index, anchor.offset)).toBe(scrollTop)
    }
  })

  it('前插 200 条历史：同一条消息的视口偏移保持不变', () => {
    // 原清单：id 200..299 各 60px；读到 id 250（下标 50）被切掉 20px
    const before = buildPrefix(uniform(100, 60))
    const anchor = anchorAt(before, 50 * 60 + 20)
    expect(anchor).toEqual({ index: 50, offset: 20 })

    // 前插 200 条（各 60px）后重新测量：同一条消息的下标变成 250
    const after = buildPrefix(uniform(300, 60))
    const nextIndex = anchor.index + 200
    const newScrollTop = scrollTopOfAnchor(after, nextIndex, anchor.offset)
    expect(newScrollTop).toBe(250 * 60 + 20)
    // 视觉不变：新位置反算回来的锚点仍是同一行、同一偏移
    expect(anchorAt(after, newScrollTop)).toEqual({ index: nextIndex, offset: 20 })
  })

  it('动态测量：某行从占位值变成实测高度后，锚点下面的行被一次补平', () => {
    const estimate = VIRTUAL_ESTIMATE_HEIGHT
    const before = buildPrefix([estimate, estimate, estimate])
    const anchor = anchorAt(before, estimate + 10) // 第 1 行 + 10px
    expect(anchor).toEqual({ index: 1, offset: 10 })

    // 第 0 行实测 300px（比占位高 180）：锚点行下标不变、视口偏移不变
    const after = buildPrefix([300, estimate, estimate])
    const newScrollTop = scrollTopOfAnchor(after, anchor.index, anchor.offset)
    expect(newScrollTop).toBe(300 + 10)
    expect(anchorAt(after, newScrollTop)).toEqual({ index: 1, offset: 10 })
  })

  it('scrollTop 越界时钳到清单尾行；空清单返回 0', () => {
    const prefix = buildPrefix(uniform(3, 100))
    expect(anchorAt(prefix, 99_999)).toEqual({ index: 2, offset: 99_999 - 200 })
    expect(anchorAt(buildPrefix([]), 0)).toEqual({ index: 0, offset: 0 })
    expect(scrollTopOfAnchor(buildPrefix([]), 0, 0)).toBe(0)
  })
})
