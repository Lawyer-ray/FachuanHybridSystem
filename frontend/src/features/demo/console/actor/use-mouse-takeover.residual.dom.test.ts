// @vitest-environment jsdom
/**
 * 「真鼠标接管」的**残差**（主约定已由 `use-mouse-takeover.dom.test.ts` 钉住，这里不重跑）。
 *
 * ## 为什么这个文件只有一条用例
 *
 * 读源码可以确认：整个 `useEffect` 的函数体（第 40–63 行：`last` 起点、触控豁免、
 * 40px 阈值、`suspended` 豁免、`pointerdown` 判定、注册/解绑）全部落在
 * `if (!MOUSE_TAKEOVER) return` 之后，而 `MOUSE_TAKEOVER` 是**模块级 `const false`**
 * ——不是 prop、不是 `import.meta.env`、不是可注入参数。也就是说这 11 个分支
 * （12 个里的 11 个）在不改源码的前提下**一条都执行不到**：`vi.mock` 只能替换模块
 * 导出，改不了模块内部的常量；要翻开关就得动 `use-mouse-takeover.ts` 或给 vitest
 * 配 alias 把整个模块换成改写后的副本（那是改配置 + 测副本，不是测真代码）。
 *
 * 因此这里只补既有文件**没有**钉住的两件事，都在「开关关闭」这一段真实可执行的路径上：
 * 1. 监听目标只有 `window`——不扩散到 `document`（既有文件只 spy 了 `window`）；
 * 2. `onTakeover` / `suspended` 换新实例让 effect 重跑之后，仍然一个监听都不挂
 *    （既有文件只测了初次挂载）。
 *
 * 剩下 11 个分支的处置见交付报告的「仍测不到的分支」。
 */
import { renderHook } from '@testing-library/react'
import type { RefObject } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { useMouseTakeover } from './use-mouse-takeover'

const POINTER_TYPES = ['pointermove', 'pointerdown']

/** 只留 pointer* 的注册，别的库加了什么都与本文件无关 */
function pointerRegistrations(spy: { mock: { calls: unknown[][] } }): string[] {
  return spy.mock.calls.map((call) => String(call[0])).filter((type) => POINTER_TYPES.includes(type))
}

afterEach(() => {
  vi.restoreAllMocks()
})

describe('useMouseTakeover：开关关闭时的监听面', () => {
  it('window 与 document 都不挂 pointer 监听，props 换实例重跑 effect 后依旧不挂', () => {
    const windowAdd = vi.spyOn(window, 'addEventListener')
    const documentAdd = vi.spyOn(document, 'addEventListener')

    const initialProps: { onTakeover: () => void; suspended: RefObject<unknown> } = {
      onTakeover: vi.fn(),
      suspended: { current: null },
    }
    const { rerender, unmount } = renderHook(
      (props: { onTakeover: () => void; suspended: RefObject<unknown> }) => useMouseTakeover(props),
      { initialProps },
    )
    // 现场换 reuse：讲台组件重渲染时回调与 ref 都会是新实例，effect 会重跑
    rerender({ onTakeover: vi.fn(), suspended: { current: {} } })
    unmount()

    expect(pointerRegistrations(windowAdd)).toEqual([])
    expect(pointerRegistrations(documentAdd)).toEqual([])
  })
})
