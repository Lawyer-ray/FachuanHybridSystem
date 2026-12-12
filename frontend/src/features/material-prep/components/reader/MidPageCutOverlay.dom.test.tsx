// @vitest-environment jsdom
/**
 * MidPageCutOverlay 测试（jsdom）。
 *
 * 守三件事：
 * 1. 千分比 → 百分比：y=620 必须落在页面 62% 处（少除 1000 会画到页外）；
 * 2. 标签显示机器给的标题（没有标题也要有可点的把手），悬停 title 是判断依据；
 * 3. 点标签只弹说明框，框里必须有「第 62% 处」「标题」「请人工确认」三样，
 *    且**不出现**任何「切开」动作按钮（后端还不能按 y 切，摆了就是假功能）。
 */
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { MidPageCutOverlay } from './MidPageCutOverlay'
import type { MidPageCut } from '../../types'

function line(style: string): HTMLElement | null {
  return document.querySelector(`[style*="${style}"]`)
}

describe('MidPageCutOverlay：页卡上的页内切点', () => {
  it('y 是千分比：620 → 页面 62% 处的横线，标签是标题、title 是 reason', () => {
    const cuts: MidPageCut[] = [{ y: 620, title: '催收通知书', reason: '标题块 + 上方有正文' }]
    render(<MidPageCutOverlay cuts={cuts} />)

    expect(line('top: 62%')).not.toBeNull()
    const label = screen.getByRole('button', { name: /催收通知书/ })
    expect(label.getAttribute('title')).toBe('标题块 + 上方有正文')
  })

  it('没判出标题也留一个可点的把手（裸横线没法解释自己是什么）', () => {
    render(<MidPageCutOverlay cuts={[{ y: 700 }]} />)
    expect(screen.getByRole('button', { name: /页内另起一份材料/ })).toBeTruthy()
  })

  it('页旋转 90° 时横线变竖线（沿用 rotateNormRect 的同一条映射）', () => {
    render(<MidPageCutOverlay cuts={[{ y: 600, title: '起诉状' }]} rotation={90} />)
    // (1 - 0.6) * 100 = 40：转 90° 后 y 变成 x
    expect(line('left: 40%')).not.toBeNull()
  })

  it('点标签弹说明框：给出第几%、标题与依据，并明确请人工确认', () => {
    render(<MidPageCutOverlay cuts={[{ y: 620, title: '催收通知书', reason: '标题块 + 上方有正文' }]} />)
    fireEvent.click(screen.getByRole('button', { name: /催收通知书/ }))

    const dialog = document.querySelector('[role="alertdialog"]')
    expect(dialog).not.toBeNull()
    const text = dialog?.textContent ?? ''
    expect(text).toContain('机器判断：本页第 62% 处另起一份材料')
    expect(text).toContain('标题：催收通知书')
    expect(text).toContain('标题块 + 上方有正文')
    expect(text).toContain('请人工确认')
    // 只做可视化：框里不许出现「切开 / 拆分」这类动作按钮
    expect(screen.queryByRole('button', { name: /切开|拆分/ })).toBeNull()
  })
})
