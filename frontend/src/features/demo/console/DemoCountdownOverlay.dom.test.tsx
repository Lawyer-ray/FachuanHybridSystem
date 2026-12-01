// @vitest-environment jsdom
/**
 * 4:50 全局悬浮倒计时 + 空格模式契约测试。
 */

import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { DemoCountdownOverlay } from './DemoCountdownOverlay'
import {
  DEMO_SPACE_ADVANCE_EVENT,
  disableDemoMode,
  enableDemoMode,
  getTimerStartedAt,
  resetTimer,
  setSpaceModeEnabled,
  setTimerHidden,
} from './demo-mode'

beforeEach(() => {
  window.localStorage.clear()
  window.sessionStorage.clear()
  resetTimer()
  setTimerHidden(false)
  setSpaceModeEnabled(true)
  disableDemoMode()
})

afterEach(() => {
  resetTimer()
  disableDemoMode()
})

describe('DemoCountdownOverlay', () => {
  it('默认显示 04:50 倒计时（待启动状态）', () => {
    render(<DemoCountdownOverlay />)
    expect(screen.getByText('04:50')).toBeTruthy()
    expect(screen.getByText('点击/空格开始')).toBeTruthy()
    expect(getTimerStartedAt()).toBeNull()
  })

  it('首次鼠标点击页面任意位置后自动开始倒计时', () => {
    render(<DemoCountdownOverlay />)
    fireEvent.pointerDown(document.body, { button: 0, pointerType: 'mouse' })
    expect(getTimerStartedAt()).not.toBeNull()
    expect(screen.getByText('倒计时')).toBeTruthy()
  })

  it('空格模式默认开启：敲空格启动倒计时并在 step 模式下派发推进事件', () => {
    enableDemoMode()
    const onAdvance = vi.fn()
    window.addEventListener(DEMO_SPACE_ADVANCE_EVENT, onAdvance)
    render(<DemoCountdownOverlay />)

    fireEvent.keyDown(window, { key: ' ', code: 'Space' })
    expect(getTimerStartedAt()).not.toBeNull()
    expect(onAdvance).toHaveBeenCalledTimes(1)
    window.removeEventListener(DEMO_SPACE_ADVANCE_EVENT, onAdvance)
  })

  it('演示态下输入框只是被自动聚焦、还没改过内容时，空格仍然推进演示', () => {
    // 第 2 步的真实新建项目弹窗会自动聚焦案由输入框；旧实现按「目标是否可编辑」一刀切，
    // 结果主持人在这一步按空格完全没反应（2026-12-01 实跑复现）。
    enableDemoMode()
    const onAdvance = vi.fn()
    window.addEventListener(DEMO_SPACE_ADVANCE_EVENT, onAdvance)
    render(<DemoCountdownOverlay />)

    const input = document.createElement('input')
    input.value = '甲诉乙买卖合同纠纷'
    document.body.appendChild(input)
    input.focus()
    fireEvent.focusIn(input)
    fireEvent.keyDown(input, { key: ' ', code: 'Space' })

    expect(onAdvance).toHaveBeenCalledTimes(1)
    window.removeEventListener(DEMO_SPACE_ADVANCE_EVENT, onAdvance)
    input.remove()
  })

  it('演示态下真在打字的输入框，空格归输入框（不推进、不吞键）', () => {
    enableDemoMode()
    const onAdvance = vi.fn()
    window.addEventListener(DEMO_SPACE_ADVANCE_EVENT, onAdvance)
    render(<DemoCountdownOverlay />)

    const input = document.createElement('input')
    input.value = ''
    document.body.appendChild(input)
    input.focus()
    fireEvent.focusIn(input)
    input.value = '甲商贸' // 聚焦后改过内容 = 真在输入
    fireEvent.keyDown(input, { key: ' ', code: 'Space' })

    expect(onAdvance).not.toHaveBeenCalled()
    window.removeEventListener(DEMO_SPACE_ADVANCE_EVENT, onAdvance)
    input.remove()
  })

  it('演示态下勾选框/单选框的空格仍归控件本体（不去抢）', () => {
    enableDemoMode()
    const onAdvance = vi.fn()
    window.addEventListener(DEMO_SPACE_ADVANCE_EVENT, onAdvance)
    render(<DemoCountdownOverlay />)

    const box = document.createElement('input')
    box.type = 'checkbox'
    document.body.appendChild(box)
    box.focus()
    fireEvent.focusIn(box)
    fireEvent.keyDown(box, { key: ' ', code: 'Space' })

    expect(onAdvance).not.toHaveBeenCalled()
    window.removeEventListener(DEMO_SPACE_ADVANCE_EVENT, onAdvance)
    box.remove()
  })

  it('非演示态下输入框里的空格永远不推进（旧行为不变）', () => {
    disableDemoMode()
    const onAdvance = vi.fn()
    window.addEventListener(DEMO_SPACE_ADVANCE_EVENT, onAdvance)
    render(<DemoCountdownOverlay />)

    const input = document.createElement('input')
    document.body.appendChild(input)
    input.focus()
    fireEvent.focusIn(input)
    fireEvent.keyDown(input, { key: ' ', code: 'Space' })

    expect(onAdvance).not.toHaveBeenCalled()
    window.removeEventListener(DEMO_SPACE_ADVANCE_EVENT, onAdvance)
    input.remove()
  })

  it('支持隐藏与重新展开，点隐藏不会误启动倒计时', () => {
    render(<DemoCountdownOverlay />)
    fireEvent.click(screen.getByRole('button', { name: '隐藏倒计时' }))
    expect(getTimerStartedAt()).toBeNull()
    expect(screen.getByRole('button', { name: '显示 4:50 倒计时' })).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: '显示 4:50 倒计时' }))
    expect(screen.getByRole('button', { name: '隐藏倒计时' })).toBeTruthy()
  })
})
