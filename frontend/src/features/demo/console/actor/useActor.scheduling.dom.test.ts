// @vitest-environment jsdom
/**
 * 演示演员的**调度核心**（jsdom；`./dom` 的交互原语、后端接口、上传、回封面全部 mock，
 * 这样测到的是「谁演哪一拍、按什么顺序、什么时候作废」，而不是 DOM 细节——DOM 细节归
 * `dom.dom.test.ts`）。
 *
 * 每条断言都对着一次真机翻车或一条现场硬承诺：
 *
 * | 断言 | 钉的是 |
 * |:--|:--|
 * | 卡先亮、拍后跑；卡没散场一拍都不跑 | 「进入演示」第一屏直接落到卡上，不是收件箱骨架 |
 * | 卡在屏上时按 ▶ 只散场、不换幕 | 主持人为了散场按的那一下顺手把整幕跳过去 |
 * | 这一幕演完再按 ▶ 才是下一幕 | 「演我眼前这一页」而不是「接下来播第几幕」 |
 * | 起点 → 路由 → 等页面稳定 → 才动光标 | 假光标在空白页上就开始动（用户原话「很诡异」） |
 * | 找不到目标只打 warn、后面几拍照跑 | 页面结构一变就整幕停在半路等人按 F5 |
 * | `skipIfExpanded` 命中就不点 | 重演时把已展开的条目**收起来**（演成了反面） |
 * | 接管 / 新一轮 ▶ → 剩下的拍全部作废 | 停下来的一幕还在后台自己往下点 |
 * | 速度档位除了 `sleep` 还要影响「复位/落地的等待」 | 档位只在部分拍上生效，现场快慢不一 |
 * | 存储被禁用照样能播 | 隐私模式 / 站点数据清理后演示直接白屏 |
 */
import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type { Act, Cue } from './types'

const h = vi.hoisted(() => ({
  navigate: vi.fn(),
  /** 剧本本身用固定小剧本：真 6 幕的时长与选择器归 `useActor.real-script` 那一份 */
  acts: [] as Act[],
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
  takeover: { current: null as null | { onTakeover: () => void } },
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

import { DEMO_ACT_NEXT_EVENT, DEMO_ACT_PLAY_EVENT } from '../demo-mode'
import { useActor } from './useActor'

type Actor = ReturnType<typeof useActor>

/** warn 单独一个句柄：「没找到目标」这种话只在日志里，断言它等于断言现场不会白演 */
const warn = vi.fn()

const CTX = { contract_id: 7, case_id: 9, pack_message_id: 8 }

function makeAct(no: number, cues: Cue[], overrides: Partial<Act> = {}): Act {
  return {
    no,
    id: `fake-act-${no}`,
    title: `第 ${no} 幕`,
    route: (ids) => `/fake/${no}/${String(ids.packId)}`,
    cues,
    ...overrides,
  }
}

/** 起 hook 之前把剧本换成这一条用例要的那几幕 */
function setup(acts: Act[]) {
  h.acts.splice(0, h.acts.length, ...acts)
  return renderHook(() => useActor())
}

/** 把 playAct / playCue 里所有已经 resolve 的 await 链跑干净（`./dom` 全是 mock，纯微任务） */
async function settle(): Promise<void> {
  await act(async () => {
    for (let i = 0; i < 60; i += 1) await Promise.resolve()
  })
}

async function pressPlay(result: { current: Actor }): Promise<void> {
  await act(async () => {
    result.current.next()
  })
  await settle()
}

/** 假的 DOM 目标：只实现 useActor 真正用到的 `getAttribute` */
function fakeEl(attrs: Record<string, string> = {}): HTMLElement {
  return { getAttribute: (name: string) => attrs[name] ?? null } as unknown as HTMLElement
}

/** 只替换 `assign`，其余 location 字段保持原样（jsdom 的 location 只能整对象替换） */
function stubAssign(): { assign: ReturnType<typeof vi.fn>; restore: () => void } {
  const assign = vi.fn()
  const original = window.location
  Object.defineProperty(window, 'location', { value: { ...original, assign }, writable: true, configurable: true })
  return {
    assign,
    restore: () => {
      Object.defineProperty(window, 'location', { value: original, writable: true, configurable: true })
    },
  }
}

function auditKinds(): string[] {
  const cues = (window as unknown as { __demoCues?: { kind: string }[] }).__demoCues ?? []
  return cues.map((cue) => cue.kind)
}

beforeEach(() => {
  vi.clearAllMocks()
  h.acts.length = 0
  h.takeover.current = null
  window.localStorage.clear()
  window.sessionStorage.clear()
  window.history.replaceState({}, '', '/')
  delete (window as unknown as Record<string, unknown>).__demoCues
  h.fetchDemoContext.mockResolvedValue(CTX)
  h.resetDemoShowState.mockResolvedValue(null)
  h.runDemoActionWithFallback.mockResolvedValue({})
  h.uploadDemoPdf.mockResolvedValue(42)
  h.returnToOpening.mockResolvedValue(undefined)
  h.closeOpenDialogs.mockResolvedValue(undefined)
  h.pressKey.mockImplementation(() => {})
  h.clickElement.mockImplementation(() => {})
  h.typeInto.mockResolvedValue(undefined)
  h.sleep.mockResolvedValue(undefined)
  h.waitForSettled.mockResolvedValue(undefined)
  h.waitForMedia.mockResolvedValue(undefined)
  h.waitForTarget.mockResolvedValue(null)
  h.centerOf.mockReturnValue({ x: 10, y: 20 })
  warn.mockClear()
  vi.spyOn(console, 'warn').mockImplementation(warn)
})

afterEach(() => {
  vi.restoreAllMocks()
})

describe('useActor 起始状态', () => {
  it('刚进演示：没演任何一幕、相位 idle、剧本原样给出去', () => {
    const { result } = setup([makeAct(1, [])])

    expect(result.current.actIdx).toBe(-1)
    expect(result.current.phase).toBe('idle')
    expect(result.current.card).toBeNull()
    expect(result.current.acts).toEqual(h.acts)
    expect(result.current.ghost).toEqual({ label: '', active: false })
  })

  it('光标位置 / 隐藏状态 / 速度档位从 localStorage 恢复（演示中途刷新不能跳位）', () => {
    window.localStorage.setItem('fachuan.demo.actor.cursorPos', '300,400')
    window.localStorage.setItem('fachuan.demo.actor.cursorHidden', '1')
    window.localStorage.setItem('fachuan.demo.actor.speed', '2')

    const { result } = setup([makeAct(1, [])])

    expect(result.current.cursor).toEqual({ x: 300, y: 400, pulse: 0 })
    expect(result.current.cursorHidden).toBe(true)
    expect(result.current.speed).toBe(2)
  })

  it('存的是脏值（`abc` / `0`）就退回默认：光标 (1200,600)、速度 1、光标可见', () => {
    window.localStorage.setItem('fachuan.demo.actor.cursorPos', 'abc')
    window.localStorage.setItem('fachuan.demo.actor.speed', 'abc')
    const first = setup([makeAct(1, [])])
    expect(first.result.current.cursor).toEqual({ x: 1200, y: 600, pulse: 0 })
    expect(first.result.current.speed).toBe(1)
    expect(first.result.current.cursorHidden).toBe(false)
    first.unmount()

    // 速度 0 会让 pace() 除以 0 → Infinity，必须当脏值丢掉
    window.localStorage.setItem('fachuan.demo.actor.speed', '0')
    const second = setup([makeAct(1, [])])
    expect(second.result.current.speed).toBe(1)
  })

  it('存储被禁用（隐私模式）也能起来，默认值兜底', () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('denied')
    })

    const { result } = setup([makeAct(1, [])])

    expect(result.current.cursor).toEqual({ x: 1200, y: 600, pulse: 0 })
    expect(result.current.speed).toBe(1)
  })

  it('存储写不进去也不影响播放（记不住就算了）', async () => {
    const { result } = setup([makeAct(1, [])])
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('denied')
    })

    await act(async () => {
      result.current.setSpeed(2)
      result.current.toggleCursor()
    })

    expect(result.current.speed).toBe(2)
    expect(result.current.cursorHidden).toBe(true)
  })
})

describe('▶ = 播当前这一页', () => {
  it('刚进演示（-1）按 ▶：起表 + 复位草稿 + 幕布先亮，卡没散场一拍都不跑', async () => {
    const route = vi.fn((ids: { packId: number | string }) => `/material-prep/${String(ids.packId)}`)
    const { result } = setup([
      makeAct(1, [{ kind: 'wait', ms: 1200, note: '等等' }], { id: 'preprocess', route }),
    ])

    await pressPlay(result)

    expect(h.startTimerIfIdle).toHaveBeenCalledTimes(1)
    // 第一幕的起跑线：把种子包草稿清回「未切分」（否则台词对着已经切好的 33 段说）
    expect(h.resetDemoShowState).toHaveBeenCalledTimes(1)
    expect(result.current.actIdx).toBe(0)
    expect(result.current.phase).toBe('running')
    expect(result.current.card?.actId).toBe('preprocess')
    // 卡背后已经在加载这一幕的落地页了
    expect(h.navigate).toHaveBeenCalledWith('/material-prep/8')
    expect(route).toHaveBeenCalledWith({ contractId: 7, packId: 8, caseId: 9 })
    // 但第一拍必须等散场
    expect(h.sleep).not.toHaveBeenCalled()
    expect(h.waitForSettled).not.toHaveBeenCalled()
  })

  it('卡散场后才跑拍，跑完相位变 done', async () => {
    const { result } = setup([makeAct(1, [{ kind: 'wait', ms: 1200, note: '等等' }], { id: 'preprocess' })])

    await pressPlay(result)
    await act(async () => {
      result.current.dismissCard()
    })
    await settle()

    expect(result.current.card).toBeNull()
    expect(result.current.phase).toBe('done')
    expect(h.sleep).toHaveBeenCalledWith(1200, expect.any(Function))
  })

  it('卡在屏上时再按 ▶：只散场、不换幕（否则散场那一下就跳过整幕）', async () => {
    const { result } = setup([
      makeAct(1, [{ kind: 'wait', ms: 300, note: '等等' }], { id: 'preprocess' }),
      makeAct(2, []),
    ])

    await pressPlay(result)
    await pressPlay(result)

    expect(result.current.card).toBeNull()
    expect(result.current.actIdx).toBe(0)
    expect(h.navigate).toHaveBeenCalledTimes(1)
  })

  it('这一幕演完再按 ▶ 才顺下去演下一幕（不是重播已经演过的幕）', async () => {
    const { result } = setup([makeAct(1, []), makeAct(2, [])])

    await pressPlay(result)
    expect(result.current.phase).toBe('done')

    await pressPlay(result)

    expect(result.current.actIdx).toBe(1)
    expect(h.navigate).toHaveBeenLastCalledWith('/fake/2/8')
  })

  it('最后一幕演完再按 ▶ 停在 done，不越界', async () => {
    const { result } = setup([makeAct(1, [])])

    await pressPlay(result)
    await pressPlay(result)

    expect(result.current.actIdx).toBe(0)
    expect(result.current.phase).toBe('done')
    expect(h.navigate).toHaveBeenCalledTimes(1)
  })

  it('只有第一幕复位草稿（后面几幕不该再清一遍演示库）', async () => {
    const { result } = setup([makeAct(1, []), makeAct(2, [])])
    await pressPlay(result)
    expect(h.resetDemoShowState).toHaveBeenCalledTimes(1)

    await act(async () => {
      window.dispatchEvent(new CustomEvent(DEMO_ACT_PLAY_EVENT, { detail: { no: 2 } }))
    })
    await settle()

    expect(result.current.actIdx).toBe(1)
    expect(h.resetDemoShowState).toHaveBeenCalledTimes(1)
  })

  it('拿不到演示上下文时用兜底 id（1/1/1）也能演，不空白', async () => {
    h.fetchDemoContext.mockResolvedValue(null)
    const route = vi.fn((ids: { contractId: number | string; packId: number | string; caseId: number | string }) => {
      return `/r/${String(ids.contractId)}/${String(ids.packId)}/${String(ids.caseId)}`
    })
    const { result } = setup([makeAct(1, [], { route })])

    await pressPlay(result)

    expect(route).toHaveBeenCalledWith({ contractId: 1, packId: 1, caseId: 1 })
  })

  it('上下文里 id 全是 null（演示库刚建）→ 三个都逐字段回落 1，不拼出 /r/null/null/null', async () => {
    h.fetchDemoContext.mockResolvedValue({ contract_id: null, pack_message_id: null, case_id: null })
    const route = vi.fn((ids: { contractId: number | string; packId: number | string; caseId: number | string }) => {
      return `/r/${String(ids.contractId)}/${String(ids.packId)}/${String(ids.caseId)}`
    })
    const { result } = setup([makeAct(1, [], { route })])

    await pressPlay(result)

    expect(route).toHaveBeenCalledWith({ contractId: 1, packId: 1, caseId: 1 })
  })

  it('顺序：先跳路由，再等页面画出来，最后才动光标（空白页上动光标是现场最诡异的一幕）', async () => {
    const { result } = setup([makeAct(1, [])])

    await pressPlay(result)

    const first = (mock: { mock: { invocationCallOrder: number[] } }) => mock.mock.invocationCallOrder[0] ?? 0
    expect(first(h.navigate)).toBeLessThan(first(h.waitForSettled))
    expect(first(h.waitForSettled)).toBeLessThan(first(h.sleep))
  })
})

describe('剧本每一拍的执行', () => {
  it('goto：按运行时 id 拼路由 + 等页面稳定后再走 250ms', async () => {
    const { result } = setup([
      makeAct(1, [{ kind: 'goto', path: (ids) => `/projects/${String(ids.contractId)}`, note: '去项目页' }]),
    ])

    await pressPlay(result)

    expect(h.navigate).toHaveBeenLastCalledWith('/projects/7')
    expect(h.waitForSettled).toHaveBeenLastCalledWith(expect.any(Function), 9000)
    expect(h.sleep).toHaveBeenCalledWith(250, expect.any(Function))
    expect(result.current.phase).toBe('done')
  })

  it('goto 到 `public/` 下的静态页（.html）→ 整页跳，不走 router', async () => {
    const { assign, restore } = stubAssign()
    try {
      const { result } = setup([
        makeAct(1, [{ kind: 'goto', path: '/demo-litigation/intro.html?nc=1', note: '回封面' }]),
      ])

      await pressPlay(result)

      expect(assign).toHaveBeenCalledWith('/demo-litigation/intro.html?nc=1')
      // 只有幕首那条路由走了 navigate；这一拍自己没有再走 router
      expect(h.navigate.mock.calls.map((call) => call[0])).toEqual(['/fake/1/8'])
    } finally {
      restore()
    }
  })

  it('goto 到 /demo-litigation/ 前缀（不带 .html）→ 同样整页跳', async () => {
    const { assign, restore } = stubAssign()
    try {
      const { result } = setup([makeAct(1, [{ kind: 'goto', path: '/demo-litigation/act-2', note: '静态页' }])])

      await pressPlay(result)

      expect(assign).toHaveBeenCalledWith('/demo-litigation/act-2')
      expect(h.navigate.mock.calls.map((call) => call[0])).toEqual(['/fake/1/8'])
    } finally {
      restore()
    }
  })

  it('call：本来就要等 20–40s 的三处直接打演示接口，再等 600ms', async () => {
    const { result } = setup([makeAct(1, [{ kind: 'call', action: 'court_sms_bridge', note: '跑短信解析' }])])

    await pressPlay(result)

    expect(h.runDemoActionWithFallback).toHaveBeenCalledWith('court_sms_bridge')
    expect(h.sleep).toHaveBeenCalledWith(600, expect.any(Function))
  })

  it('press：敲键（关弹窗）再等 500ms', async () => {
    const { result } = setup([makeAct(1, [{ kind: 'press', key: 'Escape', note: '收起工作台' }])])

    await pressPlay(result)

    expect(h.pressKey).toHaveBeenCalledWith('Escape')
    expect(h.sleep).toHaveBeenCalledWith(500, expect.any(Function))
  })

  it('drag(reusePack)：只演拖拽，不真上传，落到种子包', async () => {
    const { result } = setup([
      makeAct(1, [{ kind: 'drag', filename: '45页扫描件.pdf', note: '拖入客户材料', reusePack: true }]),
    ])

    await pressPlay(result)

    expect(h.uploadDemoPdf).not.toHaveBeenCalled()
    expect(h.navigate).toHaveBeenNthCalledWith(1, '/fake/1/8')
    expect(h.navigate).toHaveBeenNthCalledWith(2, '/material-prep/8')
    // 三段飞行结束时光标停在中点，且点击涟漪序号 +1
    expect(result.current.cursor).toEqual({ x: 512, y: 300, pulse: 1 })
    // 落点后文件卡片消失
    expect(result.current.ghost).toEqual({ label: '', active: false })
    expect(result.current.phase).toBe('done')
  })

  it('drag(fileUrl)：真上传成功后就地跳到新材料包', async () => {
    const { result } = setup([
      makeAct(1, [
        {
          kind: 'drag',
          filename: '45页扫描件.pdf',
          note: '真上传',
          fileUrl: '/media/demo/scan-45p.pdf',
          subject: '证据材料',
        },
      ]),
    ])

    await pressPlay(result)

    expect(h.uploadDemoPdf).toHaveBeenCalledWith(
      '/media/demo/scan-45p.pdf',
      '45页扫描件.pdf',
      '证据材料',
      expect.any(Function),
    )
    expect(h.navigate).toHaveBeenLastCalledWith('/material-prep/42')
  })

  it('drag 上传失败：打一条 warn 并继续，不把整幕卡死', async () => {
    h.uploadDemoPdf.mockResolvedValue(null)
    const { result } = setup([
      makeAct(1, [
        { kind: 'drag', filename: 'a.pdf', note: '真上传', fileUrl: '/media/demo/a.pdf' },
        { kind: 'press', key: 'Escape', note: '后面这一拍照跑' },
      ]),
    ])

    await pressPlay(result)

    expect(warn).toHaveBeenCalledWith('[demo] 上传失败，跳过这一拍：', '真上传')
    expect(h.pressKey).toHaveBeenCalledWith('Escape')
    expect(result.current.phase).toBe('done')
    expect(h.navigate).toHaveBeenCalledTimes(1)
  })

  it('drag 没给 fileUrl：也不上传（只演拖拽），同样只记 note 往下走', async () => {
    const { result } = setup([makeAct(1, [{ kind: 'drag', filename: 'b.pdf', note: '光演不传' }])])

    await pressPlay(result)

    expect(h.uploadDemoPdf).not.toHaveBeenCalled()
    expect(warn).toHaveBeenCalledWith('[demo] 上传失败，跳过这一拍：', '光演不传')
    expect(result.current.phase).toBe('done')
  })

  it('click：等页面画完 → 找到目标 → 光标飞过去 → 真点 → 按 settle 停住', async () => {
    const el = fakeEl()
    h.waitForTarget.mockResolvedValue(el)
    const { result } = setup([
      makeAct(1, [{ kind: 'click', target: { text: '自动分段' }, note: '点自动分段', settle: 1234 }]),
    ])

    await pressPlay(result)

    expect(h.waitForMedia).toHaveBeenCalledWith(expect.any(Function), 4000)
    expect(h.waitForTarget).toHaveBeenCalledWith({ text: '自动分段' }, expect.any(Function), 5000)
    expect(h.centerOf).toHaveBeenCalledWith(el)
    expect(result.current.cursor).toEqual({ x: 10, y: 20, pulse: 1 })
    expect(h.clickElement).toHaveBeenCalledWith(el)
    expect(h.sleep).toHaveBeenCalledWith(1234, expect.any(Function))
  })

  it('click：没写 settle 就用 700ms 默认停顿', async () => {
    h.waitForTarget.mockResolvedValue(fakeEl())
    const { result } = setup([makeAct(1, [{ kind: 'click', target: { text: '开始扫描' }, note: '点一下' }])])

    await pressPlay(result)

    expect(h.sleep).toHaveBeenCalledWith(700, expect.any(Function))
  })

  it('click(skipIfExpanded)：目标已经摊开着就不再点（重演时不会被收起）', async () => {
    h.waitForTarget.mockResolvedValue(fakeEl({ 'aria-expanded': 'true' }))
    const { result } = setup([
      makeAct(1, [
        { kind: 'click', target: { text: '还有 4 条未显示' }, note: '展开更多', skipIfExpanded: true },
      ]),
    ])

    await pressPlay(result)

    expect(h.clickElement).not.toHaveBeenCalled()
    // 光标仍然停在那一行上，观众看到的还是「停在这一条」
    expect(result.current.cursor).toEqual({ x: 10, y: 20, pulse: 0 })
  })

  it('click(optional) 找不到目标：静默跳过（只等 1.5s，不写「没找到」）', async () => {
    const { result } = setup([
      makeAct(1, [{ kind: 'click', target: { text: '还有 4 条未显示' }, note: '可能已经点过', optional: true }]),
    ])

    await pressPlay(result)

    expect(h.waitForTarget).toHaveBeenCalledWith({ text: '还有 4 条未显示' }, expect.any(Function), 1500)
    expect(warn).not.toHaveBeenCalled()
    expect(result.current.phase).toBe('done')
  })

  it('click 找不到目标：打 warn 点名字，后面几拍照跑（不卡死）', async () => {
    const { result } = setup([
      makeAct(1, [
        { kind: 'click', target: { text: '开始立案' }, note: '滚过去讲' },
        { kind: 'press', key: 'Escape', note: '收起' },
      ]),
    ])

    await pressPlay(result)

    expect(h.waitForTarget).toHaveBeenCalledWith({ text: '开始立案' }, expect.any(Function), 5000)
    expect(warn).toHaveBeenCalledWith('[demo] 没找到目标，跳过这一拍：', '滚过去讲')
    expect(h.pressKey).toHaveBeenCalledWith('Escape')
    expect(result.current.phase).toBe('done')
  })

  it('scroll：只滚过去不点（危险按钮只能停在视野里让主持人讲）', async () => {
    h.waitForTarget.mockResolvedValue(fakeEl())
    const { result } = setup([makeAct(1, [{ kind: 'scroll', target: { text: '开始立案' }, note: '滚过去' }])])

    await pressPlay(result)

    expect(h.clickElement).not.toHaveBeenCalled()
    expect(result.current.cursor).toEqual({ x: 10, y: 20, pulse: 0 })
    expect(h.sleep).toHaveBeenCalledWith(700, expect.any(Function))
  })

  it('type：走原生 setter 逐字写（45ms 一个字），不等媒体、写完再等 280ms', async () => {
    const el = fakeEl()
    h.waitForTarget.mockResolvedValue(el)
    const { result } = setup([
      makeAct(1, [{ kind: 'type', target: { selector: 'input[name=name]' }, text: '恒晟五金', note: '打案子名' }]),
    ])

    await pressPlay(result)

    expect(h.typeInto).toHaveBeenCalledWith(el, '恒晟五金', expect.any(Function), 45)
    // 打字不需要等图片画出来（waitForMedia 只给 click / scroll）
    expect(h.waitForMedia).not.toHaveBeenCalled()
    expect(h.sleep).toHaveBeenCalledWith(280, expect.any(Function))
  })

  it('每一拍都进 window.__demoCues 审计数组（事后能对出哪一拍跑了、什么时候跑的）', async () => {
    const { result } = setup([
      makeAct(1, [
        { kind: 'wait', ms: 100, note: '第一拍' },
        { kind: 'press', key: 'Escape', note: '第二拍' },
      ]),
    ])

    await pressPlay(result)

    expect(auditKinds()).toEqual(['wait', 'press'])
    const first = (window as unknown as { __demoCues: { t: number }[] }).__demoCues[0]
    expect(typeof first?.t).toBe('number')
  })
})

describe('接管 / 作废 / 重来', () => {
  it('鼠标接管发生在点击前的停顿里：这一拍不点了，剩下的拍也不再跑', async () => {
    h.waitForTarget.mockResolvedValue(fakeEl())
    h.sleep.mockImplementation(async (ms: number) => {
      if (ms === 650) h.takeover.current?.onTakeover()
    })
    const { result } = setup([
      makeAct(1, [
        { kind: 'click', target: { text: '自动分段' }, note: '点自动分段' },
        { kind: 'press', key: 'Escape', note: '后面这一拍不该跑' },
      ]),
    ])

    await pressPlay(result)

    expect(h.clickElement).not.toHaveBeenCalled()
    expect(h.pressKey).not.toHaveBeenCalled()
    expect(result.current.phase).toBe('paused')
  })

  it('接管后按 ▶ = 往下翻一幕（不会续播停下来的那一幕）', async () => {
    h.sleep.mockImplementation(async (ms: number) => {
      if (ms === 300) h.takeover.current?.onTakeover()
    })
    const { result } = setup([makeAct(1, [{ kind: 'wait', ms: 300, note: '等等' }]), makeAct(2, [])])

    await pressPlay(result)
    expect(result.current.phase).toBe('paused')

    await pressPlay(result)

    expect(result.current.actIdx).toBe(1)
    expect(h.navigate).toHaveBeenLastCalledWith('/fake/2/8')
  })

  it('取上下文期间被接管：这一轮整段作废，不做任何导航', async () => {
    h.fetchDemoContext.mockImplementation(async () => {
      h.takeover.current?.onTakeover()
      return CTX
    })
    const { result } = setup([makeAct(1, [])])

    await pressPlay(result)

    expect(h.navigate).not.toHaveBeenCalled()
    expect(h.closeOpenDialogs).not.toHaveBeenCalled()
    expect(result.current.phase).toBe('paused')
  })

  it('收上一幕弹窗期间被接管：同样不再导航（观众看到的是上一幕的画面）', async () => {
    h.closeOpenDialogs.mockImplementation(async () => {
      h.takeover.current?.onTakeover()
    })
    const { result } = setup([makeAct(1, [])])

    await pressPlay(result)

    expect(h.navigate).not.toHaveBeenCalled()
    expect(result.current.phase).toBe('paused')
  })

  it('↺ 重来：回开场封面、光标归零、相位 idle，并清掉「演到哪」的记账', async () => {
    const { result } = setup([makeAct(1, []), makeAct(2, [])])
    await pressPlay(result)
    expect(result.current.actIdx).toBe(0)

    await act(async () => {
      result.current.restart()
    })

    expect(h.returnToOpening).toHaveBeenCalledTimes(1)
    expect(result.current.actIdx).toBe(-1)
    expect(result.current.phase).toBe('idle')

    // 记账清零：再按 ▶ 是从第一幕开始，不是顺下去第二幕
    await pressPlay(result)
    expect(h.navigate).toHaveBeenLastCalledWith('/fake/1/8')
  })

  it('重来时卡还亮着：先把卡收掉（否则 playAct 的 await 永远等不到人点）', async () => {
    const { result } = setup([makeAct(1, [], { id: 'preprocess' })])
    await pressPlay(result)
    expect(result.current.card).not.toBeNull()

    await act(async () => {
      result.current.restart()
    })

    expect(result.current.card).toBeNull()
  })
})

describe('键盘与全局事件（同一颗 ▶）', () => {
  it('按 n 演下一幕；输入框里按 n 不跳幕；带修饰键也不跳', async () => {
    const { result } = setup([makeAct(1, []), makeAct(2, [])])
    await pressPlay(result)

    // 正在输入：`n` 是正常打字，不能把整幕跳掉
    const input = document.createElement('input')
    document.body.append(input)
    input.focus()
    await act(async () => {
      input.dispatchEvent(new KeyboardEvent('keydown', { key: 'n', bubbles: true, cancelable: true }))
    })
    expect(result.current.actIdx).toBe(0)

    await act(async () => {
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'n', ctrlKey: true, cancelable: true }))
    })
    expect(result.current.actIdx).toBe(0)

    // 别的键不管（这颗键是现场唯一捷径，撞键会让主持人莫名跳幕）
    await act(async () => {
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'x', cancelable: true }))
    })
    expect(result.current.actIdx).toBe(0)

    input.blur()
    input.remove()
    // 大写 N 同样有效（笔记本大写锁定也是现场常见状态）
    await act(async () => {
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'N', cancelable: true }))
    })
    await settle()

    expect(result.current.actIdx).toBe(1)
  })

  it(`外部按钮发 ${DEMO_ACT_NEXT_EVENT} → 走同一条 next()`, async () => {
    const { result } = setup([makeAct(1, []), makeAct(2, [])])
    await pressPlay(result)

    await act(async () => {
      window.dispatchEvent(new CustomEvent(DEMO_ACT_NEXT_EVENT))
    })
    await settle()

    expect(result.current.actIdx).toBe(1)
  })

  it('幕次导航点第 N 幕 → 演第 N 幕（不是只对齐游标）', async () => {
    const { result } = setup([makeAct(1, []), makeAct(2, []), makeAct(3, [])])
    await pressPlay(result)

    await act(async () => {
      window.dispatchEvent(new CustomEvent(DEMO_ACT_PLAY_EVENT, { detail: { no: 3 } }))
    })
    await settle()

    expect(result.current.actIdx).toBe(2)
    expect(h.navigate).toHaveBeenLastCalledWith('/fake/3/8')
  })

  it('幕次导航给的幕号非法（0 / 越界 / 缺省）→ 什么都不做', async () => {
    const { result } = setup([makeAct(1, []), makeAct(2, [])])
    await pressPlay(result)
    const navigations = h.navigate.mock.calls.length

    for (const detail of [{ no: 0 }, { no: 9 }, {}, undefined]) {
      await act(async () => {
        window.dispatchEvent(new CustomEvent(DEMO_ACT_PLAY_EVENT, { detail }))
      })
      await settle()
    }

    expect(result.current.actIdx).toBe(0)
    expect(h.navigate.mock.calls.length).toBe(navigations)
  })

  it('幕号是小数（0.5）时 startAct 找不到那一幕就安静返回，不崩', async () => {
    const { result } = setup([makeAct(1, []), makeAct(2, [])])

    await act(async () => {
      window.dispatchEvent(new CustomEvent(DEMO_ACT_PLAY_EVENT, { detail: { no: 0.5 } }))
    })
    await settle()

    expect(result.current.actIdx).toBe(-1)
    expect(h.navigate).not.toHaveBeenCalled()
  })
})

describe('速度档位与光标开关', () => {
  it('速度 2 档：等待时长按倍率缩短，并记进 localStorage', async () => {
    const { result } = setup([makeAct(1, [{ kind: 'wait', ms: 1200, note: '等等' }])])
    await act(async () => {
      result.current.setSpeed(2)
    })

    await pressPlay(result)

    expect(result.current.speed).toBe(2)
    expect(window.localStorage.getItem('fachuan.demo.actor.speed')).toBe('2')
    expect(h.sleep).toHaveBeenCalledWith(600, expect.any(Function))
    // 落地后的 350ms 也走同一倍率（档位只在部分拍上生效的话，现场快慢会不一致）
    expect(h.sleep).toHaveBeenCalledWith(175, expect.any(Function))
  })

  it('光标开关：翻转 + 落盘（下次刷新还保持主持人选的）', async () => {
    const { result } = setup([makeAct(1, [])])
    expect(result.current.cursorHidden).toBe(false)

    await act(async () => {
      result.current.toggleCursor()
    })
    expect(result.current.cursorHidden).toBe(true)
    expect(window.localStorage.getItem('fachuan.demo.actor.cursorHidden')).toBe('1')

    await act(async () => {
      result.current.toggleCursor()
    })
    expect(result.current.cursorHidden).toBe(false)
    expect(window.localStorage.getItem('fachuan.demo.actor.cursorHidden')).toBe('0')
  })
})
