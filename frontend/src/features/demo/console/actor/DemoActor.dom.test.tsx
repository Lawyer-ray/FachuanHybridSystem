// @vitest-environment jsdom
/**
 * 演示演员的挂载点（jsdom）：过场卡 + 假光标 + 幕次导航 + 胶囊。
 *
 * `DemoActor` 自己几乎不含逻辑，但它决定**台上看得见什么**，而这几件事都踩过：
 *
 * | 断言 | 钉的是 |
 * |:--|:--|
 * | 非演示栈（5090 日常开发）一个节点都不渲染 | 开发时打开任何页面都挂着假光标和 4:55 |
 * | 卡在屏上时把假光标收起来 | 光标浮在卡面正中间，像卡上多了一个脏点 |
 * | 胶囊的幕号 / 总数 / 幕名 / 相位来自演员 | 「正在播放第 2/6 幕」写错一位，主持人照着讲错 |
 * | 三颗按钮仍接在演员的动作上 | 胶囊是台上唯一的控件，接错就等于现场没法往下走 |
 *
 * 子组件用真件（不是 stub）：它们是台上真正被看见的东西，用文案 / role 断言才有意义。
 */
import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type { ActCardSpec } from './cards'

const h = vi.hoisted(() => ({
  actor: null as unknown as ActorFixture,
  isDemoStack: vi.fn(() => true),
  fetchDemoContext: vi.fn(),
}))

vi.mock('../demo-mode', async (importOriginal) => {
  const real = await importOriginal<typeof import('../demo-mode')>()
  return { ...real, isDemoStack: h.isDemoStack }
})
vi.mock('./useActor', () => ({ useActor: () => h.actor }))
vi.mock('react-router', () => ({ useLocation: () => ({ pathname: '/material-prep' }) }))
vi.mock('../demo-api', () => ({ fetchDemoContext: h.fetchDemoContext }))

import { ACT_CARDS } from './cards'
import { DemoActor } from './DemoActor'
import type { DragGhost } from './useActor'

interface ActorFixture {
  acts: { no: number; id: string; title: string; route: () => string; cues: never[] }[]
  actIdx: number
  phase: 'idle' | 'running' | 'paused' | 'done'
  card: ActCardSpec | null
  dismissCard: () => void
  cursor: { x: number; y: number; pulse: number }
  ghost: DragGhost
  cursorHidden: boolean
  next: () => void
  restart: () => void
  toggleCursor: () => void
}

const ACTS_FIXTURE = Array.from({ length: 6 }, (_, i) => ({
  no: i + 1,
  id: `fake-act-${i + 1}`,
  title: `第 ${i + 1} 幕标题`,
  route: () => '/',
  cues: [],
}))

function makeActor(overrides: Partial<ActorFixture> = {}): ActorFixture {
  return {
    acts: ACTS_FIXTURE,
    actIdx: -1,
    phase: 'idle',
    card: null,
    dismissCard: vi.fn(),
    cursor: { x: 10, y: 20, pulse: 0 },
    ghost: { label: '', active: false },
    cursorHidden: false,
    next: vi.fn(),
    restart: vi.fn(),
    toggleCursor: vi.fn(),
    ...overrides,
  }
}

/** 假光标用 `data-demo-actor-cursor` 这个机器钩子抓（它 aria-hidden，没有 role 可查） */
function cursorBall(): Element | null {
  return document.querySelector('[data-demo-actor-cursor]')
}

beforeEach(() => {
  h.isDemoStack.mockReturnValue(true)
  // 幕次导航挂载就会拉演示上下文：这里给一个永不 resolve 的 promise，
  // 免得它的 setState 落在 act() 之外污染断言（导航自己的用例在 DemoChapterRail 那份里）
  h.fetchDemoContext.mockImplementation(() => new Promise(() => {}))
})

afterEach(() => {
  vi.restoreAllMocks()
})

describe('DemoActor', () => {
  it('非演示栈（5090 日常开发）什么都不渲染', () => {
    h.isDemoStack.mockReturnValue(false)
    h.actor = makeActor()

    const { container } = render(<DemoActor />)

    expect(container.childElementCount).toBe(0)
    expect(cursorBall()).toBeNull()
  })

  it('演示栈、还没开演：假光标在、胶囊一颗 ▶ 在、没有过场卡', () => {
    h.actor = makeActor()

    render(<DemoActor />)

    // 假光标的根节点是 aria-hidden 的纯视觉层（机器钩子 data-demo-actor-cursor）
    expect(cursorBall()?.getAttribute('aria-hidden')).toBe('true')
    // 胶囊上只有一颗播放键，机器钩子是不随「播放中」变的 data-act
    expect(screen.getByRole('button', { name: '播放当前页面' }).getAttribute('data-act')).toBe('play')
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('演到第 2 幕：胶囊读的是演员的幕号 / 总数 / 相位', () => {
    h.actor = makeActor({ actIdx: 1, phase: 'running' })

    render(<DemoActor />)

    const play = screen.getByRole('button', { name: '正在播放第 2/6 幕' })
    expect(play.getAttribute('title')).toBe('播放：第 2 幕标题（快捷键 n）')
  })

  it('幕布卡在屏上：卡按卡片数据渲染，且假光标被收起来', () => {
    const spec = ACT_CARDS[0] as ActCardSpec
    h.actor = makeActor({ actIdx: 0, phase: 'running', card: spec })

    render(<DemoActor />)

    expect(screen.getByRole('dialog', { name: `${spec.eyebrow}：${spec.headline}` }).getAttribute('data-demo-act-card')).toBe('1')
    expect(screen.getByText(/以前这一叠纸/).tagName).toBe('H2')
    // 光标会浮在卡面正中间，像卡上多了一个脏点
    expect(cursorBall()).toBeNull()
  })

  it('三颗按钮仍接在演员的动作上（胶囊是台上唯一的控件）', () => {
    const actor = makeActor()
    h.actor = actor

    render(<DemoActor />)
    fireEvent.click(screen.getByRole('button', { name: '播放当前页面' }))
    fireEvent.click(screen.getByRole('button', { name: '重来' }))
    fireEvent.click(screen.getByRole('button', { name: '隐藏演示光标' }))

    expect(actor.next).toHaveBeenCalledTimes(1)
    expect(actor.restart).toHaveBeenCalledTimes(1)
    expect(actor.toggleCursor).toHaveBeenCalledTimes(1)
  })
})
