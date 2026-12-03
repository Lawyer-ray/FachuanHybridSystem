// @vitest-environment jsdom
/**
 * 倒计时的三条契约（2026-12-05 定，改之前先读）。
 *
 * 1. **归零即停**：`remaining` 永远不返回负值。以前超时后屏幕上是「-00:35 已超时」，
 *    而收尾页往往在 4:55 之后才展示——那个红字正对评委。现在到 0 就冻结。
 * 2. **只有显式动作才起表**：没起表时 `started=false` 且是满额 04:55（`startTimerIfIdle`
 *    已起表则不改起点）。
 * 3. **复位一律走 `resetTimer`**：「回到未开始」（表不走了），而不是「从现在重新计 4:55」。
 *    胶囊的 ↻ 与 `?demoAct=0` 都是回开场首页，镜下必须是一块没起表的 04:55。
 */

import { afterEach, describe, expect, it } from 'vitest'

import { DEMO_COUNTDOWN_SECONDS, countdownState, resetTimer, startTimerIfIdle } from './demo-mode'

const KEY = 'fachuan.demo.timer.startedAt'

/** 把起点拨到 `seconds` 秒前，模拟「表已经跑了这么久」 */
function startedSecondsAgo(seconds: number): void {
  window.localStorage.setItem(KEY, String(Date.now() - seconds * 1000))
}

afterEach(() => {
  window.localStorage.clear()
})

describe('倒计时', () => {
  it('没起表：满额 04:55，started=false', () => {
    expect(countdownState()).toEqual({ remaining: DEMO_COUNTDOWN_SECONDS, started: false })
  })

  it('起表 60 秒：剩 235 秒', () => {
    startedSecondsAgo(60)
    const { remaining, started } = countdownState()
    expect(started).toBe(true)
    expect(remaining).toBe(DEMO_COUNTDOWN_SECONDS - 60)
  })

  it('跑过头：钳在 0，不返回负数（台上不会再出现 -00:35）', () => {
    startedSecondsAgo(400)
    const { remaining, started } = countdownState()
    expect(started).toBe(true)
    expect(remaining).toBe(0)
    expect(remaining).not.toBeLessThan(0)
  })

  it('startTimerIfIdle 已起表则不改起点（否则每按一次 ▶ 表就重置一次）', () => {
    startedSecondsAgo(30)
    const before = countdownState().remaining
    startTimerIfIdle()
    // 两次读数之间可能正好跨过一秒，留 1 秒容差
    expect(Math.abs(countdownState().remaining - before)).toBeLessThanOrEqual(1)
    expect(countdownState().remaining).toBeLessThanOrEqual(DEMO_COUNTDOWN_SECONDS - 29)
  })

  it('resetTimer 回到「未开始」（胶囊 ↻ 与 ?demoAct=0 用的就是它）', () => {
    startedSecondsAgo(400)
    expect(countdownState().remaining).toBe(0)
    resetTimer()
    expect(countdownState()).toEqual({ remaining: DEMO_COUNTDOWN_SECONDS, started: false })
  })
})
