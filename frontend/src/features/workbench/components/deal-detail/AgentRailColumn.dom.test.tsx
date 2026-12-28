// @vitest-environment jsdom
/**
 * AgentRailColumn（案件独立页右侧 Agent 栏）渲染单测。
 *
 * 覆盖：docked（aria-label / 宽度 / 顶栏与收起 / 全屏入口 / children 与空态占位）、
 * rail（32px 竖轨 / aria-label 含未读数 / aria-expanded / 点击 onToggle / 未读徽标 /
 * 99+ 封顶）、hidden（整列不渲染）。
 */
import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { describe, expect, it, vi } from 'vitest'

import { AgentRailColumn } from './AgentRailColumn'
import { AGENT_COLUMN_RAIL_WIDTH } from './detail/agent-column-budget'

function renderWithRouter(ui: React.ReactElement) {
  return render(<MemoryRouter initialEntries={['/cases/1']}>{ui}</MemoryRouter>)
}

describe('AgentRailColumn · docked', () => {
  it('渲染 aside（aria-label=案件 Agent）与传入的 style width；顶栏有收起按钮、全屏入口与 children', () => {
    const onToggle = vi.fn()
    const { container } = renderWithRouter(
      <AgentRailColumn mode="docked" width={360} unreadCount={0} expanded onToggle={onToggle}>
        <div data-testid="agent-chat">对话内容</div>
      </AgentRailColumn>,
    )
    const aside = screen.getByRole('complementary', { name: '案件 Agent' })
    expect(aside.getAttribute('style')).toContain('width: 360px')
    expect(container.querySelector('aside')).toBe(aside)
    expect(screen.getByText('案件 Agent')).toBeTruthy()
    expect(screen.getByTestId('agent-chat').textContent).toBe('对话内容')

    const collapse = screen.getByRole('button', { name: '收起 Agent' })
    fireEvent.click(collapse)
    expect(onToggle).toHaveBeenCalledTimes(1)

    const full = screen.getByRole('link', { name: /全屏/ })
    expect(full.getAttribute('href')).toBe('/bot')
  })

  it('children 缺省时给空态占位文案', () => {
    renderWithRouter(
      <AgentRailColumn mode="docked" width={336} unreadCount={2} expanded={false} onToggle={vi.fn()} />,
    )
    expect(screen.getByText('在当前会话里继续提问…')).toBeTruthy()
  })
})

describe('AgentRailColumn · rail', () => {
  it('32px 竖轨：展开按钮 aria-label 带未读数、aria-expanded=false、点击调 onToggle、徽标显示 3', () => {
    const onToggle = vi.fn()
    renderWithRouter(
      <AgentRailColumn mode="rail" width={AGENT_COLUMN_RAIL_WIDTH} unreadCount={3} expanded={false} onToggle={onToggle} />,
    )
    const aside = screen.getByRole('complementary', { name: '案件 Agent' })
    expect(aside.getAttribute('style')).toContain(`width: ${AGENT_COLUMN_RAIL_WIDTH}px`)

    const btn = screen.getByRole('button', { name: '展开 Agent，3 条未读留言' })
    expect(btn.getAttribute('aria-expanded')).toBe('false')
    expect(btn.getAttribute('title')).toBe('展开 Agent，3 条未读留言')
    expect(screen.getByText('3')).toBeTruthy()

    fireEvent.click(btn)
    expect(onToggle).toHaveBeenCalledTimes(1)
  })

  it('unreadCount=0 → aria-label 只有「展开 Agent」不带数字，也没有未读徽标', () => {
    renderWithRouter(
      <AgentRailColumn mode="rail" width={AGENT_COLUMN_RAIL_WIDTH} unreadCount={0} expanded={false} onToggle={vi.fn()} />,
    )
    const btn = screen.getByRole('button', { name: '展开 Agent' })
    expect(btn.getAttribute('aria-label')).toBe('展开 Agent')
    expect(btn.getAttribute('aria-expanded')).toBe('false')
    expect(btn.querySelector('span')).toBeNull()
  })

  it('expanded=true → aria-label 改为「收起 Agent」且 aria-expanded=true', () => {
    renderWithRouter(
      <AgentRailColumn mode="rail" width={AGENT_COLUMN_RAIL_WIDTH} unreadCount={3} expanded onToggle={vi.fn()} />,
    )
    const btn = screen.getByRole('button', { name: '收起 Agent' })
    expect(btn.getAttribute('aria-expanded')).toBe('true')
  })

  it('未读数超过 99 时徽标封顶显示 99+', () => {
    renderWithRouter(
      <AgentRailColumn
        mode="rail"
        width={AGENT_COLUMN_RAIL_WIDTH}
        unreadCount={120}
        expanded={false}
        onToggle={vi.fn()}
      />,
    )
    expect(screen.getByText('99+')).toBeTruthy()
  })
})

describe('AgentRailColumn · hidden', () => {
  it('hidden 模式返回 null，container 为空', () => {
    const { container } = renderWithRouter(
      <AgentRailColumn mode="hidden" width={0} unreadCount={3} expanded={false} onToggle={vi.fn()}>
        <div>不应出现</div>
      </AgentRailColumn>,
    )
    expect(container.firstChild).toBeNull()
    expect(screen.queryByRole('complementary', { name: '案件 Agent' })).toBeNull()
  })
})
