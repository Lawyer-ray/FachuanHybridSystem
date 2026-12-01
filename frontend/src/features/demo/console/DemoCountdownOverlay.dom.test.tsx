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

  it('支持隐藏与重新展开，点隐藏不会误启动倒计时', () => {
    render(<DemoCountdownOverlay />)
    fireEvent.click(screen.getByRole('button', { name: '隐藏倒计时' }))
    expect(getTimerStartedAt()).toBeNull()
    expect(screen.getByRole('button', { name: '显示 4:50 倒计时' })).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: '显示 4:50 倒计时' }))
    expect(screen.getByRole('button', { name: '隐藏倒计时' })).toBeTruthy()
  })
})
