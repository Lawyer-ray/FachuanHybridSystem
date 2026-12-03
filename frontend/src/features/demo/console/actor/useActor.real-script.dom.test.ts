// @vitest-environment jsdom
/**
 * 用**真剧本**（`acts.ts` 的 6 幕）驱动 `useActor`（jsdom；DOM 交互与后端接口 mock）。
 *
 * 与 `useActor.scheduling.dom.test.ts` 的分工：那一份用固定小剧本钉调度逻辑，这一份钉
 * 「真剧本 × 执行器」之间那两条**只在真数据上才成立**的承诺：
 *
 * 1. 第 1 幕的拖拽是 `reusePack` 模式——**只演拖拽、不真上传**。以前这一拍真 POST，
 *    每彩排一遍收件箱就多一封同名消息（彩排 12 次 = 12 封，包 id 一路涨到 86），
 *    而「秒出结果」靠的是拆分任务复用，跟这条新消息毫无关系。
 * 2. 全 6 幕跑完，「开始立案」这类真提交按钮**一次都没被点过**——脚本里它只是 `scroll`
 *    过去讲，点下去就是把案子真提交到法院（产品底线，机器不代点）。
 *    唯一允许真点的是第 2 幕的「新建项目」（现场要演「新建项目 → 当场利冲」）。
 */
import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type { CueTarget } from './types'

const h = vi.hoisted(() => ({
  navigate: vi.fn(),
  fetchDemoContext: vi.fn(),
  resetDemoShowState: vi.fn(),
  runDemoActionWithFallback: vi.fn(),
  startTimerIfIdle: vi.fn(),
  uploadDemoPdf: vi.fn(),
  returnToOpening: vi.fn(),
  closeOpenDialogs: vi.fn(),
  pressKey: vi.fn(),
  clickElement: vi.fn(),
  typeInto: vi.fn(),
  sleep: vi.fn(),
  waitForSettled: vi.fn(),
  waitForTarget: vi.fn(),
  waitForMedia: vi.fn(),
  centerOf: vi.fn(),
}))

vi.mock('react-router', () => ({ useNavigate: () => h.navigate }))
vi.mock('../demo-api', () => ({
  fetchDemoContext: h.fetchDemoContext,
  resetDemoShowState: h.resetDemoShowState,
  runDemoActionWithFallback: h.runDemoActionWithFallback,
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
vi.mock('./upload-demo-pdf', () => ({ uploadDemoPdf: h.uploadDemoPdf }))
vi.mock('./return-to-opening', () => ({ returnToOpening: h.returnToOpening }))
vi.mock('./use-mouse-takeover', () => ({ useMouseTakeover: () => {} }))

import { DEMO_ACT_PLAY_EVENT } from '../demo-mode'
import { ACTS } from './acts'
import { useActor } from './useActor'

type Actor = ReturnType<typeof useActor>

/** 真提交类按钮：机器**永远**不许代点（点下去就是把案子真提交到法院 / 律所 OA） */
const FORBIDDEN_CLICKS = ['开始立案', '提交 OA']

/** 「找到的目标」把 cue 的 target 带在身上，好让断言说得出点的是哪一颗 */
function targetEl(target: CueTarget): HTMLElement {
  return { getAttribute: () => null, __demoCueTarget: target } as unknown as HTMLElement
}

function clickedTargets(): CueTarget[] {
  return h.clickElement.mock.calls.map(([el]) => (el as unknown as { __demoCueTarget: CueTarget }).__demoCueTarget)
}

async function settle(): Promise<void> {
  await act(async () => {
    for (let i = 0; i < 120; i += 1) await Promise.resolve()
  })
}

async function playActAt(result: { current: Actor }, no: number): Promise<void> {
  await act(async () => {
    window.dispatchEvent(new CustomEvent(DEMO_ACT_PLAY_EVENT, { detail: { no } }))
  })
  // 六幕都有过场卡：卡不散场，一拍都不会跑
  await act(async () => {
    result.current.dismissCard()
  })
  await settle()
}

beforeEach(() => {
  vi.clearAllMocks()
  window.localStorage.clear()
  window.sessionStorage.clear()
  window.history.replaceState({}, '', '/')
  delete (window as unknown as Record<string, unknown>).__demoCues
  h.fetchDemoContext.mockResolvedValue({ contract_id: 7, case_id: 9, pack_message_id: 8 })
  h.resetDemoShowState.mockResolvedValue(null)
  h.runDemoActionWithFallback.mockResolvedValue({})
  h.uploadDemoPdf.mockResolvedValue(42)
  h.returnToOpening.mockResolvedValue(undefined)
  h.closeOpenDialogs.mockResolvedValue(undefined)
  h.sleep.mockResolvedValue(undefined)
  h.waitForSettled.mockResolvedValue(undefined)
  h.waitForMedia.mockResolvedValue(undefined)
  h.waitForTarget.mockImplementation(async (target: CueTarget) => targetEl(target))
  h.centerOf.mockReturnValue({ x: 10, y: 20 })
  vi.spyOn(console, 'warn').mockImplementation(() => {})
})

afterEach(() => {
  vi.restoreAllMocks()
})

describe('真剧本 × useActor', () => {
  it('第 1 幕：拖拽走复用包（不真上传），落到种子包，整幕跑完', async () => {
    const { result } = renderHook(() => useActor())

    await playActAt(result, 1)

    // 彩排 12 次 = 12 封同名消息的那个事故：这一拍绝不许真上传
    expect(h.uploadDemoPdf).not.toHaveBeenCalled()
    // 幕首落地 + 拖拽落点
    expect(h.navigate.mock.calls.map((call) => call[0])).toEqual(['/material-prep', '/material-prep/8'])
    // 剧本自己那两下点击（自动分段 / 点开一段看正文）
    expect(clickedTargets().map((target) => target.text)).toEqual(['自动分段', '微信聊天记录'])
    expect(result.current.actIdx).toBe(0)
    expect(result.current.phase).toBe('done')
  })

  it('全 6 幕跑完：真提交类按钮一次都没点过（只滚过去讲）', async () => {
    const { result } = renderHook(() => useActor())

    for (let no = 1; no <= ACTS.length; no += 1) {
      await playActAt(result, no)
    }

    const clicked = clickedTargets()
      .map((target) => target.text ?? target.selector ?? '')
      .join(' | ')
    // 先证明这一轮真的点了很多地方，否则下面那条「没点过危险按钮」是空话
    expect(clickedTargets().length).toBeGreaterThan(5)
    for (const forbidden of FORBIDDEN_CLICKS) {
      expect(clicked).not.toContain(forbidden)
    }
    // 但它们确实被演到了——只是 `scroll` 过去停在视野里，最后一下留给律师本人
    expect(h.waitForTarget.mock.calls.some(([target]) => (target as CueTarget).text === '开始立案')).toBe(true)
  })
})
