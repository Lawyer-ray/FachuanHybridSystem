/**
 * `demo-mode.ts` 的「没有 window」一侧（node 环境，本文件刻意不加 jsdom 头）。
 *
 * ## 为什么这些断言值得存在
 *
 * 这个模块在**四个入口**里被 import：静态开场页 `intro.html`、控制台、真业务页、
 * 收尾页 `open-source.html`。前两个里有构建期/预渲染期没有 `window` 的窗口，
 * 而模块里每一条存储读写的 `typeof window === 'undefined'` 守卫就是那层兜底。
 * 守卫一旦被删（或改成直接读 `window`），构建/预渲染当场 `ReferenceError`，
 * 而 jsdom 测试**永远看不到**——它把 window 补上了。
 *
 * 隐私模式同理：`localStorage.getItem` 会抛 SecurityError。这里一并钉住
 * 「抛了就返回默认值、不冒泡」——台上白屏一次就够丢人了。
 *
 * jsdom 一侧的读写行为见同目录 `demo-mode.storage.dom.test.ts`。
 */

import { describe, expect, it } from 'vitest'

import {
  DEMO_COUNTDOWN_SECONDS,
  consumeActAutostart,
  countdownState,
  demoActFromLocation,
  dispatchDemoSpaceAdvance,
  getDemoMode,
  getDemoPace,
  getDemoStepIndex,
  getTimerStartedAt,
  isDemoMode,
  isDemoPort,
  isDemoStack,
  pacedMs,
  requestActAutostart,
  resetTimer,
  setDemoMode,
  setDemoPace,
  setDemoStepIndex,
  startTimerIfIdle,
} from './demo-mode'

describe('demo-mode：没有 window 时全部退回默认值（构建期 / 预渲染）', () => {
  it('读状态一律是「未开演示」：isDemoPort / isDemoStack / getDemoMode / isDemoMode', () => {
    expect(isDemoPort()).toBe(false)
    expect(isDemoStack()).toBe(false)
    expect(getDemoMode()).toBe('off')
    expect(isDemoMode()).toBe(false)
  })

  it('写状态是静默 no-op，不抛 ReferenceError', () => {
    expect(() => setDemoMode('auto')).not.toThrow()
    expect(() => setDemoStepIndex(7)).not.toThrow()
    expect(() => setPaceAndMode()).not.toThrow()
    expect(getDemoMode()).toBe('off')
    expect(getDemoStepIndex()).toBe(0)
  })

  it('步号读回 0（不是 NaN、不是 undefined）', () => {
    expect(getDemoStepIndex()).toBe(0)
  })

  it('倒计时：没起表就满额 04:55；起表/复位都不炸', () => {
    // 无 window 时读起点走 catch（取不到存储），等价「没起表」
    expect(countdownState()).toEqual({ remaining: DEMO_COUNTDOWN_SECONDS, started: false })
    expect(getTimerStartedAt()).toBeNull()
    expect(startTimerIfIdle(1_700_000_000_000)).toBe(1_700_000_000_000)
    expect(() => resetTimer()).not.toThrow()
  })

  it('全局事件派发是无 window 下的 no-op', () => {
    expect(() => dispatchDemoSpaceAdvance()).not.toThrow()
  })

  it('慢放档固定 normal，写入被忽略', () => {
    expect(getDemoPace()).toBe('normal')
    expect(() => setDemoPace('slow')).not.toThrow()
    expect(getDemoPace()).toBe('normal')
  })

  it('开场页的 autostart 存储：记不住也不抛，读回 null', () => {
    expect(() => requestActAutostart()).not.toThrow()
    expect(consumeActAutostart()).toBeNull()
    expect(demoActFromLocation('?demoAct=3')).toBeNull()
  })
})

describe('pacedMs：慢放倍率换算（纯函数，与存储无关）', () => {
  it('slow 翻倍、normal 原值、fast 减半', () => {
    expect(pacedMs(450, 'slow')).toBe(900)
    expect(pacedMs(450, 'normal')).toBe(450)
    expect(pacedMs(450, 'fast')).toBe(225)
  })

  it('四舍五入而不是截断：3ms 的 fast 档是 2ms（Math.round）', () => {
    expect(pacedMs(3, 'fast')).toBe(2)
  })

  it('不传档位时取当前档（无 window 即 normal）', () => {
    expect(pacedMs(2_200)).toBe(2_200)
  })
})

/** 把「写档位 + 写模式」两条 no-op 守卫收在一处，免得用例里堆四行 */
function setPaceAndMode(): void {
  setDemoPace('slow')
  setDemoMode('live')
  setDemoStepIndex(3)
  requestActAutostart(2)
}
