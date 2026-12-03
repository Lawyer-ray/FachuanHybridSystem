// @vitest-environment jsdom
/**
 * 4:55 计时器悬浮条的契约测试。
 *
 * 2026-12-03 起计时**只由开场介绍页的「开始」按钮启动**：回车与「任意点击自动起表」
 * 两条旁路都删了（现场会抢在主持人开口前跑表）。这里钉住剩下的三件事：
 * 展示、隐藏/展开、重置；以及演示栈上不渲染（数字并进胶囊）。
 */

import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'

import { DemoCountdownOverlay } from './DemoCountdownOverlay'
import { getTimerStartedAt, resetTimer, setTimerHidden, startTimerIfIdle } from './demo-mode'

beforeEach(() => {
  window.localStorage.clear()
  window.sessionStorage.clear()
  resetTimer()
  setTimerHidden(false)
})

afterEach(() => {
  resetTimer()
})

describe('DemoCountdownOverlay（非演示栈）', () => {
  it('默认显示 04:55，并提示要点「开始」才计时', () => {
    render(<DemoCountdownOverlay />)
    expect(screen.getByText('04:55')).toBeTruthy()
    expect(screen.getByText('点「开始」计时')).toBeTruthy()
    expect(getTimerStartedAt()).toBeNull()
  })

  it('起表后显示「倒计时」', () => {
    const ts = startTimerIfIdle(Date.now())
    expect(ts).toBeGreaterThan(0)
    render(<DemoCountdownOverlay />)
    expect(screen.getByText('倒计时')).toBeTruthy()
  })

  it('「重置倒计时」把表清回未开始', () => {
    startTimerIfIdle(Date.now())
    render(<DemoCountdownOverlay />)
    fireEvent.click(screen.getByRole('button', { name: '重置倒计时' }))
    expect(getTimerStartedAt()).toBeNull()
  })

  it('支持隐藏与重新展开', () => {
    render(<DemoCountdownOverlay />)
    fireEvent.click(screen.getByRole('button', { name: '隐藏倒计时' }))
    expect(screen.getByRole('button', { name: /显示 .* 倒计时/ })).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: /显示 .* 倒计时/ }))
    expect(screen.getByRole('button', { name: '隐藏倒计时' })).toBeTruthy()
  })
})
