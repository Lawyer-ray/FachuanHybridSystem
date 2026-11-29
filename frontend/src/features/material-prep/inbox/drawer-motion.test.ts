// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest'

import { DRAWER_EXIT_MS, DRAWER_EXIT_SETTLE_MS, drawerExitDelayMs, prefersReducedMotion } from './drawer-motion'

/**
 * 抽屉退场收尾参数（jsdom）。
 *
 * 必须是 jsdom：被测函数读 `window.matchMedia`，node 环境里没有 `window`，
 * 函数会按「非浏览器」直接返回 false，三条用例全部测不到东西。
 *
 * 两条断言值得单独钉住，它们各自对应一个真实会犯的错：
 *
 * 1. **`window.matchMedia` 不存在时不能抛错**。jsdom 没实现它（`undefined`），
 *    裸调用会把整套抽屉用例炸掉——仓库里既有可选链写法也有裸调用（后者靠测试
 *    自己打桩才没炸），新代码必须走可选链。
 * 2. **减少动效时等待必须归零**。CSS 那边被 `motion-reduce:animate-none` 关掉了
 *    动画，JS 却还傻等 220ms 的话，用户会看到「点关闭 → 面板不动地停 0.22 秒 →
 *    消失」，比有动画更难受。
 */

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('prefersReducedMotion', () => {
  it('matchMedia 不存在时返回 false，不抛错（jsdom 的常态）', () => {
    vi.stubGlobal('matchMedia', undefined)
    expect(() => prefersReducedMotion()).not.toThrow()
    expect(prefersReducedMotion()).toBe(false)
  })

  it('报告 reduce 时返回 true', () => {
    vi.stubGlobal('matchMedia', () => ({ matches: true }))
    expect(prefersReducedMotion()).toBe(true)
  })

  it('查询的是 prefers-reduced-motion: reduce', () => {
    const spy = vi.fn(() => ({ matches: false }))
    vi.stubGlobal('matchMedia', spy)
    prefersReducedMotion()
    expect(spy).toHaveBeenCalledWith('(prefers-reduced-motion: reduce)')
  })
})

describe('drawerExitDelayMs', () => {
  it('正常情况 = 动画时长 + 缓冲（不能等值，否则最后一帧抢跑）', () => {
    vi.stubGlobal('matchMedia', () => ({ matches: false }))
    expect(drawerExitDelayMs()).toBe(DRAWER_EXIT_SETTLE_MS)
    expect(DRAWER_EXIT_SETTLE_MS).toBeGreaterThan(DRAWER_EXIT_MS)
  })

  it('减少动效时归零（没有东西要等）', () => {
    vi.stubGlobal('matchMedia', () => ({ matches: true }))
    expect(drawerExitDelayMs()).toBe(0)
  })

  it('时长落在仓库既有的浮层节奏带里（0.2–0.24s）', () => {
    // 与 .mp-reader(240) / drawer-in(200) / app-page-enter(220) 同带，不自立一套
    expect(DRAWER_EXIT_MS).toBeGreaterThanOrEqual(200)
    expect(DRAWER_EXIT_MS).toBeLessThanOrEqual(240)
  })
})
