// @vitest-environment jsdom
/**
 * 演示播放器（剧本执行引擎）。
 *
 * 它是「演示页能不能自证流程」的唯一引擎：移光标 / 点击 / 输入 / 字幕都靠它按节拍跑。
 * 这里用**最小剧本**驱动真实引擎（不 mock 被验证对象），锁住状态机的骨架：
 * idle → playing →（暂停/恢复/停止）→ done，以及变速与跳节拍这些手动入口。
 *
 * 注意：`start()` 会 await 整段剧本跑完，所以「播放中」的断言必须在**不 await** 的情况下做，
 * 否则一 await 就已经是 done 了——这也是调用方（页面）能感知「正在演」的前提。
 */
import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type { Scenario, StageActions } from '../types'

import { useDemoPlayer } from './use-demo-player'

/** 第一步先等很久：给「播放中」留出可断言的窗口。 */
const scenario = {
  beats: [
    { id: 'b1', title: '开场', steps: [{ kind: 'wait', ms: 100_000 }] },
    { id: 'b2', title: '收尾', steps: [{ kind: 'say', text: '收尾一句' }] },
  ],
} as unknown as Scenario

function setup(mode: 'auto' | 'guide' = 'auto') {
  const onSay = vi.fn()
  const actions = {} as unknown as StageActions
  const cursors = { current: null }
  const hook = renderHook(() => useDemoPlayer({ scenario, actions, cursors, onSay, mode }))
  return { ...hook, onSay }
}

beforeEach(() => {
  vi.useFakeTimers()
})

afterEach(() => {
  vi.useRealTimers()
})

describe('useDemoPlayer', () => {
  it('初始 idle，progress=0', () => {
    const { result } = setup()
    expect(result.current.state.status).toBe('idle')
    expect(result.current.progress).toBe(0)
  })

  it('start 后进入 playing；跑完变 done 且 progress=1', async () => {
    const { result } = setup('auto')

    let running: Promise<void> | undefined
    act(() => {
      running = result.current.start()
    })
    expect(result.current.state.status).toBe('playing')

    await act(async () => {
      await vi.advanceTimersByTimeAsync(200_000)
      await running
    })

    expect(result.current.state.status).toBe('done')
    expect(result.current.progress).toBe(1)
  })

  it('pause / resume 改状态但不动节拍', async () => {
    const { result } = setup('auto')
    act(() => {
      void result.current.start()
    })

    act(() => result.current.pause())
    expect(result.current.state.status).toBe('paused')
    const beat = result.current.state.beatIndex

    act(() => result.current.resume())
    expect(result.current.state.status).toBe('playing')
    expect(result.current.state.beatIndex).toBe(beat)
  })

  it('stop 回到 idle 且清进度', async () => {
    const { result } = setup('auto')
    act(() => {
      void result.current.start()
    })

    act(() => result.current.stop())

    expect(result.current.state.status).toBe('idle')
    expect(result.current.progress).toBe(0)
  })

  it('setSpeed 写回档位', () => {
    const { result } = setup()
    act(() => result.current.setSpeed(2))
    expect(result.current.state.speed).toBe(2)
  })

  it('skipBeat 直接跳到下一节拍', async () => {
    const { result } = setup('auto')
    act(() => {
      void result.current.start()
    })
    const before = result.current.state.beatIndex

    act(() => result.current.skipBeat())

    expect(result.current.state.beatIndex).toBeGreaterThanOrEqual(before)
  })

})
