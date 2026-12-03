// @vitest-environment jsdom
/**
 * 胶囊里那条 4:55 倒计时与三个小控件的契约（`ActsCapsule.tsx` 的第二层）。
 *
 * `ActsCapsule.dom.test.tsx` 锁的是「胶囊只该是一个播放键」；这里锁**同一颗胶囊上
 * 现场真会被按的那几处**，每一条都对应一次台上翻车或主办方的明确要求：
 *
 * 1. **读数必须与 `countdownState()` 同源**：胶囊曾经自己算一份，结果一条显示 00:00、
 *    一条显示 04:55（`demo-mode.ts` 头注释写明了这件事）。这里从 localStorage 的起点
 *    造出「已经跑了 60 秒」，断言屏幕上就是 03:55；
 * 2. **不刷新也得自己走**：每 500ms 轮询一次，读数是「剩余」而不是「开始时刻」；
 * 3. **最后 30 秒变醒目**：`remaining <= 30` 换成 `text-foreground`，其余时间是弱化色；
 * 4. **↻ 先把计时退回「未开始」再回调**：一场重新开演不该带着上一场的剩余时间，
 *    镜下必须是一块没起表的 04:55；
 * 5. **鼠标指针开关的文案与 aria-label 双向一致**：按不出名字的按钮现场没人敢按；
 * 6. **`pointer-events-auto` / `z-[150]` 不能删**：第 4 幕故意不关短信弹窗（Radix 会把
 *    body 设成 `pointer-events: none`，胶囊是 body 的直接子节点），胶囊自己接不回事件
 *    就是「▶ 按了没反应」；z 比过场卡（140）、对话框（130）低就是「存在但看不见」。
 */
import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { DEMO_COUNTDOWN_SECONDS, TIMER_STARTED_AT_KEY } from '../demo-mode'
import { ActsCapsule, type ActsCapsuleProps } from './ActsCapsule'

function base(overrides: Partial<ActsCapsuleProps> = {}): ActsCapsuleProps {
  return {
    actNo: 0,
    total: 6,
    title: '',
    phase: 'idle',
    cursorHidden: false,
    onNext: vi.fn(),
    onRestart: vi.fn(),
    onToggleCursor: vi.fn(),
    ...overrides,
  }
}

function setup(overrides: Partial<ActsCapsuleProps> = {}) {
  const props = base(overrides)
  const view = render(<ActsCapsule {...props} />)
  return { props, view }
}

/** 把倒计时起点拨到 `seconds` 秒前，模拟「表已经跑了这么久」 */
function startedSecondsAgo(seconds: number): void {
  window.localStorage.setItem(TIMER_STARTED_AT_KEY, String(Date.now() - seconds * 1000))
}

function clockText(): string {
  return screen.getByTitle(/^剩余 /).textContent ?? ''
}

beforeEach(() => {
  // 假定时器同时接管 Date.now：倒计时读数才不会随真实时间漂
  vi.useFakeTimers()
  window.localStorage.clear()
})

afterEach(() => {
  vi.useRealTimers()
  window.localStorage.clear()
})

describe('倒计时读数', () => {
  it('从 countdownState() 读：起表 60 秒后屏幕上是 03:55', () => {
    startedSecondsAgo(60)
    setup()
    const clock = screen.getByTitle(`剩余 03:55（总长 ${Math.floor(DEMO_COUNTDOWN_SECONDS / 60)}:55）`)
    expect(clock.textContent).toBe('03:55')
    // 还剩很多时间时用弱化色，不抢 ▶ 的注意力
    expect(clock.classList.contains('text-muted-foreground')).toBe(true)
  })

  it('每 500ms 自己走一格（不刷新页面，读数也得动）', () => {
    startedSecondsAgo(0)
    setup()
    expect(clockText()).toBe('04:55')
    act(() => {
      vi.advanceTimersByTime(1_000)
    })
    expect(clockText()).toBe('04:54')
  })

  it('最后 30 秒换成醒目色（台上只剩半分钟时要看得出来）', () => {
    startedSecondsAgo(DEMO_COUNTDOWN_SECONDS - 25)
    setup()
    const clock = screen.getByTitle('剩余 00:25（总长 4:55）')
    expect(clock.textContent).toBe('00:25')
    expect(clock.classList.contains('text-foreground')).toBe(true)
    expect(clock.classList.contains('text-muted-foreground')).toBe(false)
  })
})

describe('↻ 重来', () => {
  it('先把计时退回「未开始」，再回调（第二场开场不该带着上一场的剩余时间）', () => {
    startedSecondsAgo(120)
    const { props } = setup()
    expect(window.localStorage.getItem(TIMER_STARTED_AT_KEY)).not.toBeNull()

    fireEvent.click(screen.getByRole('button', { name: '重来' }))
    expect(props.onRestart).toHaveBeenCalledTimes(1)
    // 起点被清掉 = 回到未起表，下一次读数就是满额 04:55
    expect(window.localStorage.getItem(TIMER_STARTED_AT_KEY)).toBeNull()
    act(() => {
      vi.advanceTimersByTime(500)
    })
    expect(clockText()).toBe('04:55')
  })
})

describe('鼠标指针开关', () => {
  it('光标显示中：「隐藏演示光标」，点了就回调', () => {
    const { props } = setup({ cursorHidden: false })
    const button = screen.getByRole('button', { name: '隐藏演示光标' })
    expect(button.getAttribute('title')).toBe('隐藏演示光标')
    expect(button.classList.contains('text-muted-foreground')).toBe(true)

    fireEvent.click(button)
    expect(props.onToggleCursor).toHaveBeenCalledTimes(1)
  })

  it('光标已隐藏：文案翻成「显示演示光标」，图标同步变淡', () => {
    const { props } = setup({ cursorHidden: true })
    const button = screen.getByRole('button', { name: '显示演示光标' })
    expect(button.getAttribute('title')).toBe('显示演示光标')
    // 变淡是 `text-muted-foreground/45`：45 这个后缀不能被普通 muted 文案骗过去
    expect(button.classList.contains('text-muted-foreground/45')).toBe(true)

    fireEvent.click(button)
    expect(props.onToggleCursor).toHaveBeenCalledTimes(1)
  })
})

describe('▶ 的提示与机器钩子', () => {
  it('title 带上幕名（鼠标一悬停就知道会演哪一幕，屏幕上不铺讲稿）', () => {
    setup({ actNo: 5, title: '归档 · 结案归档' })
    const button = screen.getByRole('button', { name: '播放当前页面' })
    expect(button.getAttribute('title')).toBe('播放：归档 · 结案归档（快捷键 n）')
    expect(screen.queryByText('归档 · 结案归档')).toBeNull()
  })

  it('没有幕名时退回通用 title（不留「播放：（快捷键 n）」这种半句）', () => {
    setup({ title: '' })
    expect(screen.getByRole('button', { name: '播放当前页面' }).getAttribute('title')).toBe(
      '播放当前页面（快捷键 n）',
    )
  })

  it('有不变的机器钩子 data-act="play"（aria-label 会随播放态变，E2E 按名字抓会时中时不中）', () => {
    setup({ actNo: 2, total: 6, phase: 'running' })
    expect(screen.getByRole('button', { name: '正在播放第 2/6 幕' }).dataset.act).toBe('play')
  })
})

describe('层级与指针事件', () => {
  it('外壳 pointer-events-none、胶囊自己 pointer-events-auto（第 4 幕短信弹窗开着时 ▶ 必须点得动）', () => {
    const { view, props } = setup()
    const shell = view.container.firstElementChild
    if (!(shell instanceof HTMLElement)) throw new Error('胶囊外壳没渲染出来')
    // 外壳不吃点击：胶囊旁边那点空白不能挡住页面本身
    expect(shell.className).toContain('pointer-events-none')
    // 胶囊自己必须接回来，否则 Radix 把 body 设成 none 时整颗按钮被继承成「点不动」
    const pill = shell.firstElementChild
    if (!(pill instanceof HTMLElement)) throw new Error('胶囊本体没渲染出来')
    expect(pill.classList.contains('pointer-events-auto')).toBe(true)
    // 比过场卡（z-[140]）和 Radix 对话框（z-[130]）都高，否则卡一亮胶囊就被盖住
    expect(shell.className).toContain('z-[150]')

    fireEvent.click(screen.getByRole('button', { name: '播放当前页面' }))
    expect(props.onNext).toHaveBeenCalledTimes(1)
  })
})
