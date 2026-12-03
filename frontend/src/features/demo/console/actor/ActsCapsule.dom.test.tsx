// @vitest-environment jsdom
/**
 * 「播放当前页面」胶囊的契约测试。
 *
 * 只锁三件事（都是主办方明确要的语义，改动前先想清楚）：
 * 1. 胶囊里只有一颗 ▶：**不再印「下一幕 2/7」这种编号文案**（幕名/幕数归幕次导航）；
 *    播放中、暂停也照样是一颗能点的 ▶——「按了必定接着演」不能因为状态变化而消失；
 * 2. 点按钮只调 `onNext`，胶囊自己不做任何跳转（演哪一幕由 actor 决定，方便单测）；
 * 3. 速度与光标开关是可见可控的（现场要能在投影上调）。
 *
 * 另外锁一条「别把讲稿摆上台」：胶囊上方原来那条说明文案（拍注 / 「演完（再按 ▶ 继续）」）
 * 已删，**任何相位都不允许再出现文字提示条**。
 *
 */

import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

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
  render(<ActsCapsule {...props} />)
  return props
}

describe('ActsCapsule：一颗 ▶ 播当前页', () => {
  it('未开始：只有「播放当前页面」这一颗按钮，不出现「下一幕 / 开始演示」字样', () => {
    setup()
    expect(screen.getByRole('button', { name: '播放当前页面' })).toBeTruthy()
    expect(screen.queryByText(/下一幕/)).toBeNull()
    expect(screen.queryByText(/开始演示/)).toBeNull()
  })

  it('播放中：按钮仍是 ▶ 且可点，aria 说明在演第几幕', () => {
    const props = setup({ actNo: 3, total: 6, phase: 'running', title: '手续 · 委托合同 + 律所 OA 立案' })
    const btn = screen.getByRole('button', { name: '正在播放第 3/6 幕' })
    fireEvent.click(btn)
    expect(props.onNext).toHaveBeenCalledTimes(1)
  })

  it('暂停中：按钮依旧可点（不变成「继续」这种第二语义）', () => {
    const props = setup({ actNo: 3, total: 6, phase: 'paused' })
    fireEvent.click(screen.getByRole('button', { name: '播放当前页面' }))
    expect(props.onNext).toHaveBeenCalledTimes(1)
  })

  it('不算说明文案：播放中 / 暂停 / 演完都不出现提示条', () => {
    for (const phase of ['running', 'paused', 'done'] as const) {
      const { unmount } = render(
        <ActsCapsule {...base({ actNo: 6, total: 6, phase, title: '续封 · 保全到期自动出稿' })} />,
      )
      expect(screen.queryByText(/演完/)).toBeNull()
      expect(screen.queryByText(/再按 ▶/)).toBeNull()
      // 胶囊里除计时（\d\d:\d\d）以外不应有自由文本：幕名只进 title 提示，不铺在屏幕上
      expect(screen.queryByText('续封 · 保全到期自动出稿')).toBeNull()
      unmount()
    }
  })

  it('没有速度三档：胶囊上只有 ▶ / 计时 / 光标 / 重来', () => {
    setup()
    // 速度固定走现场档（演示栈恒 slow），台上不再提供 慢放/正常/快
    expect(screen.queryByRole('group', { name: '演示速度' })).toBeNull()
    expect(screen.queryByText('慢放')).toBeNull()
    expect(screen.queryByText('正常')).toBeNull()
    expect(screen.queryByText('快')).toBeNull()
  })

  it('光标开关可点（现场投影上要能调）', () => {
    const props = setup()
    fireEvent.click(screen.getByRole('button', { name: '隐藏演示光标' }))
    expect(props.onToggleCursor).toHaveBeenCalled()
  })
})
