// @vitest-environment jsdom
/**
 * 非诉区两块视觉原语的取舍。
 *
 * `SectionHead` 的 hint / action 都是**可选衬托**：没有就不占位（不是留一格空）。
 * `StatStrip` 没有底、没有外框，只有格与格之间一条竖线——铺在白卡上的 `bg-secondary/30`
 * 约等于 `#fcfcfc`，既读不出「另一层」又凭空多一个框。
 */

import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { SectionHead, StatCell, StatStrip } from './nonlit-stat'

describe('nonlit-stat：非诉区的分区标题与统计条', () => {
  it('SectionHead 只给标题也能渲染，不塞空位', () => {
    const { container } = render(<SectionHead title="顾问工作台" />)
    expect(screen.getByRole('heading', { name: '顾问工作台' })).toBeTruthy()
    // 只有 h3 一个子元素：hint / action 都不在时不多出空 span / 空 div
    expect(container.firstElementChild?.childElementCount).toBe(1)
  })

  it('SectionHead 带 hint 与 action 时各占一位', () => {
    render(
      <SectionHead title="顾问工作台" hint="服务期 · 事项量" action={<span>数据口径</span>} />,
    )
    expect(screen.getByText('服务期 · 事项量')).toBeTruthy()
    expect(screen.getByText('数据口径')).toBeTruthy()
  })

  it('StatStrip 只有分隔线没有底盒；StatCell 的标签一律灰、数字才带语气色', () => {
    const { container } = render(
      <StatStrip className="grid-cols-2">
        <StatCell label="合同剩余" value="120 天" tone="green" />
        <StatCell label="待交付" value="3 项" />
      </StatStrip>,
    )
    const strip = container.firstElementChild as HTMLElement
    expect(strip.className).not.toContain('bg-secondary')
    // 只认「整圈边框」那个 token；`divide-border` 是格间竖线，本来就该在
    expect(strip.className).not.toMatch(/(^|\s)border(\s|$)/)
    expect(strip.className).toContain('divide-x')
    expect(screen.getByText('120 天').className).toContain('text-status-green-fg')
    expect(screen.getByText('合同剩余').className).toContain('text-muted-foreground')
  })
})
