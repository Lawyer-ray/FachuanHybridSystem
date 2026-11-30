// @vitest-environment jsdom
/**
 * 演示播放器（剧本执行引擎）。
 *
 * 它是「演示页能不能自证流程」的唯一引擎：移动 / 点击 / 输入 / 字幕都靠它按节拍跑。
 * 这里用**真实引擎 + 真实 DOM 目标**（`data-demo="..."`）逐种步骤跑一遍：
 * say / wait / click / type / do，外加「动作没注册」的错误路径与停止 / 变速 / 跳节拍。
 *
 * 注意 `start()` 会 await 整段剧本，所以「播放中」的断言必须在**不 await** 时做。
 */
import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type { Scenario, StageActions } from '../types'

import { useDemoPlayer } from './use-demo-player'

function scenarioOf(steps: Array<Record<string, unknown>>): Scenario {
  return { beats: [{ id: 'b1', title: '开场', steps }] } as unknown as Scenario
}

function setup(steps: Array<Record<string, unknown>>, opts: { actions?: Partial<StageActions>; mode?: 'auto' | 'guide' } = {}) {
  const onSay = vi.fn()
  const actions = (opts.actions ?? {}) as unknown as StageActions
  const cursors = { current: null }
  const hook = renderHook(() =>
    useDemoPlayer({ scenario: scenarioOf(steps), actions, cursors, onSay, mode: opts.mode ?? 'auto' }),
  )
  return { ...hook, onSay }
}

async function runToEnd(result: { current: { start: () => Promise<void> } }) {
  let running: Promise<void> | undefined
  act(() => {
    running = result.current.start()
  })
  await act(async () => {
    await vi.advanceTimersByTimeAsync(200_000)
    await running
  })
}

beforeEach(() => {
  vi.useFakeTimers()
  document.body.innerHTML = ''
})

afterEach(() => {
  vi.useRealTimers()
  document.body.innerHTML = ''
})

describe('useDemoPlayer', () => {
  it('初始 idle，progress=0', () => {
    const { result } = setup([{ do: 'say', text: '嗯' }])
    expect(result.current.state.status).toBe('idle')
    expect(result.current.progress).toBe(0)
  })

  it('say 步骤把字幕交给调用方，跑完变 done 且 progress=1', async () => {
    const { result, onSay } = setup([{ do: 'say', text: '第一句' }])

    await runToEnd(result)

    expect(onSay).toHaveBeenCalledWith('第一句', undefined)
    expect(result.current.state.status).toBe('done')
    expect(result.current.progress).toBe(1)
  })

  it('click 步骤会真的点到 data-demo 目标', async () => {
    const button = document.createElement('button')
    button.setAttribute('data-demo', 'go')
    const onClick = vi.fn()
    button.addEventListener('click', onClick)
    document.body.appendChild(button)

    const { result } = setup([{ do: 'click', to: 'go' }])
    await runToEnd(result)

    expect(onClick).toHaveBeenCalled()
    expect(result.current.state.status).toBe('done')
  })

  it('type 步骤把文字写进输入框', async () => {
    const input = document.createElement('input')
    input.setAttribute('data-demo', 'field')
    document.body.appendChild(input)

    const { result } = setup([{ do: 'type', to: 'field', text: 'abc', cps: 1000 }])
    await runToEnd(result)

    expect(input.value).toBe('abc')
  })

  it('do 步骤调用注册好的动作；未注册则进 error 态', async () => {
    const ok = vi.fn().mockResolvedValue(undefined)
    const { result } = setup([{ do: 'do', action: 'clientSubmit' }], { actions: { clientSubmit: ok } })
    await runToEnd(result)
    expect(ok).toHaveBeenCalled()
    expect(result.current.state.status).toBe('done')

    const bad = setup([{ do: 'do', action: 'missing' }])
    await runToEnd(bad.result)
    expect(bad.result.current.state.status).toBe('error')
    expect(bad.result.current.state.error).toContain('演示动作未注册')
  })

  it('目标不存在时进 error 态并说明缺谁', async () => {
    const { result } = setup([{ do: 'click', to: 'nope' }])

    let running: Promise<void> | undefined
    act(() => {
      running = result.current.start()
    })
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10_000)
      await running
    })

    expect(result.current.state.status).toBe('error')
    expect(result.current.state.error).toContain('nope')
  })

  it('pause / resume 不动节拍，stop 回 idle 清进度', async () => {
    const { result } = setup([{ do: 'wait', ms: 100_000 }])

    act(() => {
      void result.current.start()
    })
    expect(result.current.state.status).toBe('playing')

    act(() => result.current.pause())
    expect(result.current.state.status).toBe('paused')
    const beat = result.current.state.beatIndex

    act(() => result.current.resume())
    expect(result.current.state.status).toBe('playing')
    expect(result.current.state.beatIndex).toBe(beat)

    act(() => result.current.stop())
    expect(result.current.state.status).toBe('idle')
    expect(result.current.progress).toBe(0)
  })

  it('setSpeed 写回档位', () => {
    const { result } = setup([{ do: 'say', text: 'x' }])
    act(() => result.current.setSpeed(2))
    expect(result.current.state.speed).toBe(2)
  })

  it('skipBeat 不会让节拍倒退', async () => {
    const { result } = setup([{ do: 'say', text: 'a' }, { do: 'say', text: 'b' }])
    act(() => {
      void result.current.start()
    })
    const before = result.current.state.beatIndex
    act(() => result.current.skipBeat())
    expect(result.current.state.beatIndex).toBeGreaterThanOrEqual(before)
  })
})
