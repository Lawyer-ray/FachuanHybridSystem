// @vitest-environment jsdom
/**
 * 过场卡「放在投影上是什么样」的契约（`ActCard.tsx` 的尺寸 / 分镜 / 兜底路径）。
 *
 * `ActCard.dom.test.tsx` 守的是「怎么散场」与「卡上不许有什么」；这里守**卡亮起来那一下**：
 *
 * 1. **整块舞台按 1440×810 的设计稿缩放**（2026-12-06 修）：旧版把内容行卡在
 *    `max-w-[1160px]` + 写死 42px 字号 + 垂直居中，1920×1080 全屏投影上就是
 *    「中间一小团字 + 上下两大块白」，台下一排看不清。取宽高两个方向里**小**的那个，
 *    宁可露白也不裁切；视口读数还是 0（后台标签页 / 首帧未布局）时按 1:1 兜底，
 *    绝不能缩成 0 或者 NaN。
 * 2. **入场分镜只跑一次、次序写死在数据里**：kicker → 标题 → 以前 → 现在 → 插图 → 旁白。
 *    这些 delay 是设计的一部分（卡要停 20 秒以上），改字号/改次序都得先看见它们被钉住了。
 * 3. **`prefers-reduced-motion` 直接到终态**、且散场不再等那 200ms：
 *    卡停在 0 透明度上就等于给台下一块白屏。
 * 4. **没有 `requestAnimationFrame` 的环境**同样要给终态（弱环境/被策略关掉）。
 * 5. **键盘只认回车 / 空格 / ESC**：其它键不许散场（`n` 是胶囊的"下一幕"快捷键），
 *    但这三个键必须 `preventDefault`——空格否则会连页面一起滚。
 * 6. **`footnote` 可选**：没有旁白时不留一个空 `<p>`（空段落会把页脚那条细线顶离底边）。
 */
import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { ActCard } from './ActCard'
import { cardForAct, type ActCardSpec } from './cards'

/** 设计稿尺寸（与 `ActCard.tsx` 的 STAGE 同源） */
const STAGE = { width: 1440, height: 810 } as const
/** 散场淡出 200ms + 余量 */
const LEAVE_ADVANCE_MS = 260
/** jsdom 的默认视口，测完还原，免得漏到别的文件 */
const JSDOM_VIEWPORT = { width: 1024, height: 768 } as const

function specOf(actId = 'preprocess'): ActCardSpec {
  const found = cardForAct(actId)
  if (!found) throw new Error(`cards.ts 少了 ${actId} 这张卡`)
  return found
}

function setViewport(width: number, height: number): void {
  Object.defineProperty(window, 'innerWidth', { value: width, writable: true, configurable: true })
  Object.defineProperty(window, 'innerHeight', { value: height, writable: true, configurable: true })
}

/** 卡里那层 1440×810 的舞台（根节点 `role="dialog"` 的唯一子节点） */
function stageOf(container: HTMLElement): HTMLElement {
  const stage = container.firstElementChild?.firstElementChild
  if (!(stage instanceof HTMLElement)) throw new Error('过场卡里没有舞台节点')
  return stage
}

function scaleOf(stage: HTMLElement): number {
  const matched = /scale\(([\d.]+)\)/.exec(stage.style.transform)
  if (!matched) throw new Error(`舞台没有整块缩放：${JSON.stringify(stage.style.transform)}`)
  return Number(matched[1])
}

/** 把入场那一帧推完（断言与分镜无关的用例统一先推完，别把 rAF 留在测试之外） */
function flushRevealFrame(): void {
  act(() => {
    vi.advanceTimersByTime(50)
  })
}

/** 所有参与分镜的块的 transition-delay，按 DOM 次序（= 页头左 / 页头右 / 标题 / 以前 / 现在 / 插图 / 旁白） */
function revealDelays(container: HTMLElement): string[] {
  return Array.from(container.querySelectorAll<HTMLElement>('[style*="transition-delay"]')).map(
    (el) => el.style.transitionDelay,
  )
}

/** 把 `window.matchMedia` 换成一个只会回答「减少动效开/关」的替身 */
function stubMatchMedia(reduced: boolean): void {
  vi.stubGlobal('matchMedia', (query: string) => ({ matches: reduced, media: query }))
}

beforeEach(() => {
  // rAF 也走假定时器：不主动推进就停在起点，断言才确定
  vi.useFakeTimers()
  setViewport(JSDOM_VIEWPORT.width, JSDOM_VIEWPORT.height)
})

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  setViewport(JSDOM_VIEWPORT.width, JSDOM_VIEWPORT.height)
})

describe('投影尺寸：整块舞台缩放', () => {
  it('按 1440×810 的设计稿排版，1920×1080 投影上整块放大到 ×1.33', () => {
    setViewport(1920, 1080)
    const { container } = render(<ActCard spec={specOf()} onDismiss={vi.fn()} />)
    flushRevealFrame()
    const stage = stageOf(container)
    expect(stage.style.width).toBe(`${STAGE.width}px`)
    expect(stage.style.height).toBe(`${STAGE.height}px`)
    expect(scaleOf(stage)).toBeCloseTo(1920 / STAGE.width, 3)
  })

  it('宽高两个方向取小的那个（1280×700 的笔记本受高度限，宁可露白也不裁切）', () => {
    setViewport(1280, 700)
    const { container } = render(<ActCard spec={specOf()} onDismiss={vi.fn()} />)
    flushRevealFrame()
    expect(scaleOf(stageOf(container))).toBeCloseTo(700 / STAGE.height, 3)
  })

  it('视口读数还是 0 时按 1:1 兜底（后台标签页 / 首帧未布局不至于缩成 0）', () => {
    setViewport(0, 0)
    const { container } = render(<ActCard spec={specOf()} onDismiss={vi.fn()} />)
    flushRevealFrame()
    expect(scaleOf(stageOf(container))).toBe(1)
  })

  it('视口变了跟着变（全屏切换 / 投屏改分辨率都不用手动刷新）', () => {
    setViewport(1920, 1080)
    const { container } = render(<ActCard spec={specOf()} onDismiss={vi.fn()} />)
    flushRevealFrame()
    const stage = stageOf(container)
    expect(scaleOf(stage)).toBeCloseTo(4 / 3, 3)
    setViewport(960, 540)
    act(() => {
      window.dispatchEvent(new Event('resize'))
    })
    expect(scaleOf(stage)).toBeCloseTo(2 / 3, 3)
  })
})

describe('入场分镜：只跑一次，次序写在数据里', () => {
  it('挂载那一下全部在起点，下一帧按 kicker → 标题 → 以前 → 现在 → 插图 → 旁白的次序上浮', () => {
    const { container } = render(<ActCard spec={specOf()} onDismiss={vi.fn()} />)
    // 起点：还没 shown，所有块 delay 都是 0ms（下一帧统一推到终态）
    expect(revealDelays(container)).toEqual(Array(7).fill('0ms'))
    expect(screen.getByRole('heading').className).toContain('opacity-0')

    act(() => {
      vi.advanceTimersByTime(50)
    })

    const heading = screen.getByRole('heading')
    expect(heading.className).toContain('opacity-100')
    expect(revealDelays(container)).toEqual(['0ms', '760ms', '150ms', '350ms', '560ms', '260ms', '760ms'])
  })

  it('普通浏览器（matchMedia 在、但没开减少动效）照常分镜', () => {
    stubMatchMedia(false)
    render(<ActCard spec={specOf()} onDismiss={vi.fn()} />)
    expect(screen.getByRole('heading').className).toContain('opacity-0')
    act(() => {
      vi.advanceTimersByTime(50)
    })
    expect(screen.getByRole('heading').className).toContain('opacity-100')
  })
})

describe('动效兜底：任何环境下都不能停在透明上', () => {
  it('prefers-reduced-motion：不跑分镜、直接终态，散场也不再等 200ms', () => {
    stubMatchMedia(true)
    const onDismiss = vi.fn()
    render(<ActCard spec={specOf()} onDismiss={onDismiss} />)
    // 一行 rAF 都没推进，也已经是终态
    expect(screen.getByRole('heading').className).toContain('opacity-100')
    expect(screen.getByRole('dialog').className).toContain('motion-reduce:transition-none')

    fireEvent.click(screen.getByRole('dialog'))
    act(() => {
      vi.advanceTimersByTime(0)
    })
    expect(onDismiss).toHaveBeenCalledTimes(1)
  })

  it('读不到 matchMedia 时不当成「减少动效」（否则现场默认就丢掉整段分镜）', () => {
    vi.stubGlobal('matchMedia', undefined)
    render(<ActCard spec={specOf()} onDismiss={vi.fn()} />)
    expect(screen.getByRole('heading').className).toContain('opacity-0')
    act(() => {
      vi.advanceTimersByTime(50)
    })
    expect(screen.getByRole('heading').className).toContain('opacity-100')
  })

  it('没有 requestAnimationFrame 时直接给终态（否则卡永远停在 opacity-0，看着是一片白）', () => {
    stubMatchMedia(false)
    vi.stubGlobal('requestAnimationFrame', undefined)
    render(<ActCard spec={specOf()} onDismiss={vi.fn()} />)
    expect(screen.getByRole('heading').className).toContain('opacity-100')
  })
})

describe('键盘兜底的白名单', () => {
  it('只有回车 / 空格 / ESC 能散场，其它键既不散场也不吃掉默认行为', () => {
    const onDismiss = vi.fn()
    render(<ActCard spec={specOf()} onDismiss={onDismiss} />)

    // `n` 是胶囊「下一幕」的快捷键：过场卡亮着时按它不许散场
    const other = new KeyboardEvent('keydown', { key: 'n', cancelable: true })
    act(() => {
      window.dispatchEvent(other)
    })
    act(() => {
      vi.advanceTimersByTime(LEAVE_ADVANCE_MS)
    })
    expect(onDismiss).not.toHaveBeenCalled()
    expect(other.defaultPrevented).toBe(false)

    const enter = new KeyboardEvent('keydown', { key: 'Enter', cancelable: true })
    act(() => {
      window.dispatchEvent(enter)
    })
    // 空格尤其要吃掉默认行为，否则散场的同时页面会滚一段
    expect(enter.defaultPrevented).toBe(true)
    act(() => {
      vi.advanceTimersByTime(LEAVE_ADVANCE_MS)
    })
    expect(onDismiss).toHaveBeenCalledTimes(1)
  })
})

describe('无障碍与可选字段', () => {
  it('对话框有可读名字：幕序 + 标题（屏幕阅读器与按名字抓的 E2E 都靠它）', () => {
    render(<ActCard spec={specOf('seal-court')} onDismiss={vi.fn()} />)
    flushRevealFrame()
    expect(screen.getByRole('dialog', { name: /第三幕 · 回传与立案/ })).toBeTruthy()
  })

  it('footnote 可选：没有旁白就不留空段落，其余分镜块一个不少', () => {
    const withoutFootnote: ActCardSpec = { ...specOf('renewal'), footnote: undefined }
    const { container } = render(<ActCard spec={withoutFootnote} onDismiss={vi.fn()} />)
    flushRevealFrame()
    expect(container.querySelectorAll('p')).toHaveLength(0)
    // 右上角走法提示还在（它与旁白共用同一档 delay，但它们是两块）
    expect(screen.getByText(withoutFootnote.hint)).toBeTruthy()
    expect(revealDelays(container)).toHaveLength(6)
  })
})
