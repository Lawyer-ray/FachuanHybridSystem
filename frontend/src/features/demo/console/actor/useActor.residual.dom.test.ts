// @vitest-environment jsdom
/**
 * `playCue` 的**打字拍边界**：`kind === 'type'` 那一段是「只打字、不点、不 scroll」，
 * 而且打完**没有 return** —— 同一幕的下一拍照常接着跑。
 *
 * 为什么值得单独钉：这一段的上下都是 `return`，只有它落回函数尾部。改的人很容易
 * 顺手补一个 `return`（看起来更"整齐"），结果是「打字那一拍之后的拍全部作废」，
 * 而现场表现为「第 2 幕打完案子名就停住」，日志里一条错都没有。
 *
 * 附：本文件对应 lane 报告里 `useActor.ts` 的两条残留分支，两条都不可达，没有为它们
 * 编造断言：
 * - `playCue` 末尾 `if (cue.kind === 'type')` 的「否」半边：`Cue` 的 8 种 kind 里，
 *   goto / call / wait / press / drag / click / scroll 都在它之前 return，走到那一行
 *   的只可能是 type；
 * - `next()` 里 `lastPlayedRef.current === actIdx ? actIdx + 1 : actIdx` 的 `actIdx`
 *   半边：光标与「演到哪」只在 `startAct` 一处同时写（`restart` 也只两笔一起清），
 *   所以「actIdx >= 0 但这一幕没演过」这个状态用公开 API 构造不出来。
 */
import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type { Act, Cue } from './types'

const h = vi.hoisted(() => ({
  navigate: vi.fn(),
  acts: [] as Act[],
  fetchDemoContext: vi.fn(),
  resetDemoShowState: vi.fn(),
  startTimerIfIdle: vi.fn(),
  closeOpenDialogs: vi.fn(),
  pressKey: vi.fn(),
  clickElement: vi.fn(),
  typeInto: vi.fn(),
  sleep: vi.fn(),
  waitForSettled: vi.fn(),
  waitForTarget: vi.fn(),
  waitForMedia: vi.fn(),
  centerOf: vi.fn(),
  takeover: { current: null as null | { onTakeover: () => void } },
}))

vi.mock('react-router', () => ({ useNavigate: () => h.navigate }))
vi.mock('../demo-api', () => ({
  fetchDemoContext: h.fetchDemoContext,
  resetDemoShowState: h.resetDemoShowState,
  runDemoActionWithFallback: vi.fn(),
}))
vi.mock('../demo-mode', async (importOriginal) => {
  const real = await importOriginal<typeof import('../demo-mode')>()
  return { ...real, startTimerIfIdle: h.startTimerIfIdle }
})
vi.mock('./dom', () => ({
  centerOf: h.centerOf,
  clickElement: h.clickElement,
  closeOpenDialogs: h.closeOpenDialogs,
  pressKey: h.pressKey,
  sleep: h.sleep,
  typeInto: h.typeInto,
  waitForMedia: h.waitForMedia,
  waitForSettled: h.waitForSettled,
  waitForTarget: h.waitForTarget,
}))
vi.mock('./upload-demo-pdf', () => ({ uploadDemoPdf: vi.fn() }))
vi.mock('./return-to-opening', () => ({ returnToOpening: vi.fn() }))
vi.mock('./use-mouse-takeover', () => ({
  useMouseTakeover: (options: { onTakeover: () => void }) => {
    h.takeover.current = options
  },
}))
vi.mock('./acts', () => ({
  ACTS: h.acts,
  HEAD_CHAPTER: { no: 0, short: '首页', path: '/demo-litigation/intro.html?nc=1' },
  OUTRO_CHAPTER: { no: 3, short: '开源', path: '/demo-litigation/open-source.html' },
}))

import { useActor } from './useActor'

const CTX = { contract_id: 7, case_id: 9, pack_message_id: 8 }

function makeAct(no: number, cues: Cue[]): Act {
  return {
    no,
    id: `fake-act-${no}`,
    title: `第 ${no} 幕`,
    route: (ids) => `/fake/${no}/${String(ids.packId)}`,
    cues,
  }
}

/** 把 playAct / playCue 里所有已经 resolve 的 await 链跑干净（`./dom` 全是 mock，纯微任务） */
async function settle(): Promise<void> {
  await act(async () => {
    for (let i = 0; i < 60; i += 1) await Promise.resolve()
  })
}

beforeEach(() => {
  vi.clearAllMocks()
  h.acts.length = 0
  window.localStorage.clear()
  window.sessionStorage.clear()
  window.history.replaceState({}, '', '/')
  delete (window as unknown as Record<string, unknown>).__demoCues
  h.fetchDemoContext.mockResolvedValue(CTX)
  h.resetDemoShowState.mockResolvedValue(null)
  h.closeOpenDialogs.mockResolvedValue(undefined)
  h.pressKey.mockImplementation(() => {})
  h.clickElement.mockImplementation(() => {})
  h.typeInto.mockResolvedValue(undefined)
  h.sleep.mockResolvedValue(undefined)
  h.waitForSettled.mockResolvedValue(undefined)
  h.waitForMedia.mockResolvedValue(undefined)
  h.waitForTarget.mockResolvedValue({ getAttribute: () => null } as unknown as HTMLElement)
  h.centerOf.mockReturnValue({ x: 10, y: 20 })
  vi.spyOn(console, 'warn').mockImplementation(() => {})
})

afterEach(() => {
  vi.restoreAllMocks()
})

describe('useActor：打字拍的边界', () => {
  it('打字拍只调 typeInto（不当成点击），且打完的那一拍之后照常接着演', async () => {
    h.acts.push(
      makeAct(1, [
        { kind: 'type', target: { selector: 'input[name=name]' }, text: '恒晟五金', note: '打案子名' },
        { kind: 'press', key: 'Escape', note: '关掉下拉' },
      ]),
    )
    const { result } = renderHook(() => useActor())

    await act(async () => {
      result.current.next()
    })
    // 幕布散场后拍才开始跑
    await act(async () => {
      result.current.dismissCard()
    })
    await settle()

    expect(h.typeInto).toHaveBeenCalledTimes(1)
    expect(h.clickElement).not.toHaveBeenCalled()
    // 第二拍照跑（type 那一段末尾没有 return）
    expect(h.pressKey).toHaveBeenCalledWith('Escape')
    expect(result.current.phase).toBe('done')
  })
})
