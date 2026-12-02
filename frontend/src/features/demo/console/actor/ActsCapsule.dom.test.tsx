// @vitest-environment jsdom
/**
 * 「一幕一个按钮」胶囊的契约测试。
 *
 * 只锁三件事（都是主办方明确要的语义，改动前先想清楚）：
 * 1. 未开始 / 播放中 / 暂停三种状态的按钮文案不同，**暂停也照样显示「下一幕」**——
 *    「按了必进下一幕」不能因为状态变化而消失；
 * 2. 点按钮只调 `onNext`，胶囊自己不做任何跳转（跳转由 actor 决定，方便单测）；
 * 3. 速度与光标开关是可见可控的（现场要能在投影上调）。
 */

import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { ActsCapsule, type ActsCapsuleProps } from './ActsCapsule'

function setup(overrides: Partial<ActsCapsuleProps> = {}) {
  const props: ActsCapsuleProps = {
    actNo: 0,
    total: 9,
    title: '',
    phase: 'idle',
    note: '',
    speed: 1,
    cursorHidden: false,
    onNext: vi.fn(),
    onRestart: vi.fn(),
    onSpeed: vi.fn(),
    onToggleCursor: vi.fn(),
    ...overrides,
  }
  render(<ActsCapsule {...props} />)
  return props
}

describe('ActsCapsule：一幕一个按钮', () => {
  it('未开始：显示「开始演示」', () => {
    setup()
    expect(screen.getByRole('button', { name: /开始演示/ })).toBeTruthy()
  })

  it('播放中：显示「演 3/9…」，按钮仍可点', () => {
    const props = setup({ actNo: 3, total: 9, phase: 'running', title: '手续 · 委托合同 + 律所 OA 立案' })
    const btn = screen.getByRole('button', { name: /演 3\/9/ })
    fireEvent.click(btn)
    expect(props.onNext).toHaveBeenCalledTimes(1)
  })

  it('暂停中：提示「你接管」，但按钮仍是「下一幕」而不是「继续」', () => {
    const props = setup({ actNo: 3, total: 9, phase: 'paused', note: '已暂停 · 你接管' })
    expect(screen.getByText('已暂停 · 你接管')).toBeTruthy()
    const btn = screen.getByRole('button', { name: /下一幕 4\/9/ })
    fireEvent.click(btn)
    expect(props.onNext).toHaveBeenCalledTimes(1)
  })

  it('速度与光标开关可点（现场投影上要能调）', () => {
    const props = setup({ speed: 1.5 })
    fireEvent.click(screen.getByTitle('切换播放速度'))
    expect(props.onSpeed).toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: '隐藏演示光标' }))
    expect(props.onToggleCursor).toHaveBeenCalled()
  })
})
