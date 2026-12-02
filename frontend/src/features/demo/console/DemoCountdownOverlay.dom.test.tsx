// @vitest-environment jsdom
/**
 * 4:55 全局悬浮倒计时 + **回车单键**推进的契约测试。
 *
 * 现场只认回车（空格已删除）：第一次回车开倒计时，之后每次回车推进一幕。
 * 这里钉的就是这条节奏，以及两个真踩过的坑：
 * - 弹窗自动聚焦的空输入框，回车不能被吞（第 2/4 幕会"按回车没反应"）；
 * - 正在打字的输入框，回车归输入框（不能把人家输入的内容提交/跳走）。
 */

import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { DemoCountdownOverlay } from './DemoCountdownOverlay'
import { DEMO_SPACE_ADVANCE_EVENT, disableDemoMode, enableDemoMode, getTimerStartedAt, resetTimer, setTimerHidden } from './demo-mode'

beforeEach(() => {
  window.localStorage.clear()
  window.sessionStorage.clear()
  resetTimer()
  setTimerHidden(false)
  disableDemoMode()
})

afterEach(() => {
  resetTimer()
  disableDemoMode()
})

function listenAdvance() {
  const spy = vi.fn()
  window.addEventListener(DEMO_SPACE_ADVANCE_EVENT, spy)
  return { spy, stop: () => window.removeEventListener(DEMO_SPACE_ADVANCE_EVENT, spy) }
}

describe('DemoCountdownOverlay', () => {
  it('默认显示 04:55 倒计时（待启动状态，提示按回车）', () => {
    render(<DemoCountdownOverlay />)
    expect(screen.getByText('04:55')).toBeTruthy()
    expect(screen.getByText('按回车开始')).toBeTruthy()
    expect(getTimerStartedAt()).toBeNull()
  })

  it('首次鼠标点击页面任意位置后自动开始倒计时', () => {
    render(<DemoCountdownOverlay />)
    fireEvent.pointerDown(document.body, { button: 0, pointerType: 'mouse' })
    expect(getTimerStartedAt()).not.toBeNull()
    expect(screen.getByText('倒计时')).toBeTruthy()
  })

  it('第一次回车只开倒计时，**不**推进演示', () => {
    enableDemoMode()
    const { spy, stop } = listenAdvance()
    render(<DemoCountdownOverlay />)

    fireEvent.keyDown(window, { key: 'Enter' })
    expect(getTimerStartedAt()).not.toBeNull()
    expect(spy).not.toHaveBeenCalled()
    stop()
  })

  it('倒计时已启动后，每次回车推进一幕', () => {
    enableDemoMode()
    const { spy, stop } = listenAdvance()
    render(<DemoCountdownOverlay />)

    fireEvent.keyDown(window, { key: 'Enter' }) // 开倒计时
    fireEvent.keyDown(window, { key: 'Enter' }) // 推进一次
    fireEvent.keyDown(window, { key: 'Enter' }) // 再推进一次
    expect(spy).toHaveBeenCalledTimes(2)
    stop()
  })

  it('空格不再推进演示（已彻底删除）', () => {
    enableDemoMode()
    const { spy, stop } = listenAdvance()
    render(<DemoCountdownOverlay />)

    fireEvent.pointerDown(document.body, { button: 0, pointerType: 'mouse' })
    fireEvent.keyDown(window, { key: ' ', code: 'Space' })
    expect(spy).not.toHaveBeenCalled()
    stop()
  })

  it('演示态下输入框只是被自动聚焦、还没改过内容时，回车仍然推进', () => {
    // 第 2 步的真实新建项目弹窗会自动聚焦案由输入框；一刀切会让主持人"按回车没反应"。
    enableDemoMode()
    const { spy, stop } = listenAdvance()
    render(<DemoCountdownOverlay />)

    const input = document.createElement('input')
    input.value = '甲诉乙买卖合同纠纷'
    document.body.appendChild(input)
    input.focus()
    fireEvent.focusIn(input)
    fireEvent.pointerDown(document.body, { button: 0, pointerType: 'mouse' })
    fireEvent.keyDown(input, { key: 'Enter' })

    expect(spy).toHaveBeenCalledTimes(1)
    stop()
    input.remove()
  })

  it('演示态下真在打字的输入框，回车归输入框（不推进、不吞键）', () => {
    enableDemoMode()
    const { spy, stop } = listenAdvance()
    render(<DemoCountdownOverlay />)

    const input = document.createElement('input')
    input.value = ''
    document.body.appendChild(input)
    input.focus()
    fireEvent.focusIn(input)
    input.value = '甲商贸' // 聚焦后改过内容 = 真在输入
    fireEvent.pointerDown(document.body, { button: 0, pointerType: 'mouse' })
    fireEvent.keyDown(input, { key: 'Enter' })

    expect(spy).not.toHaveBeenCalled()
    stop()
    input.remove()
  })

  it('支持隐藏与重新展开，点隐藏不会误启动倒计时', () => {
    render(<DemoCountdownOverlay />)
    fireEvent.click(screen.getByRole('button', { name: '隐藏倒计时' }))
    expect(getTimerStartedAt()).toBeNull()
    expect(screen.getByRole('button', { name: '显示 4:55 倒计时' })).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: '显示 4:55 倒计时' }))
    expect(screen.getByRole('button', { name: '隐藏倒计时' })).toBeTruthy()
  })
})
