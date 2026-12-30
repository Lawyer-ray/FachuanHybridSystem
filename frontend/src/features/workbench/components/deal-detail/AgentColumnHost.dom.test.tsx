// @vitest-environment jsdom
/**
 * AgentColumnHost：容器净宽 → AgentRailColumn 三态的接线，及开合偏好落 localStorage。
 */
import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'

import { AgentColumnHost } from './AgentColumnHost'
import { AGENT_COLUMN_OPEN_STORAGE_KEY, AGENT_COLUMN_RAIL_WIDTH } from './detail/agent-column-budget'

function renderHost(containerWidth: number) {
  return render(
    <MemoryRouter initialEntries={['/cases/1']}>
      <AgentColumnHost containerWidth={containerWidth}>
        <div data-testid="page-body">案件主体</div>
      </AgentColumnHost>
    </MemoryRouter>,
  )
}

beforeEach(() => {
  localStorage.clear()
})

afterEach(() => {
  localStorage.clear()
})

describe('AgentColumnHost', () => {
  it('宽容器（1600）直接 docked：aside 宽 480，主体仍在左侧', () => {
    renderHost(1600)
    const aside = screen.getByRole('complementary', { name: '案件 Agent' })
    expect(aside.getAttribute('style')).toContain('width: 480px')
    expect(screen.getByTestId('page-body').textContent).toBe('案件主体')
    expect(screen.getByRole('button', { name: '收起 Agent' })).toBeTruthy()
  })

  it('中间宽度（1024）默认 32px 竖轨；点「展开」写偏好但 <900 仍不 docked，到 1000 才 docked 并记住', () => {
    const { rerender } = renderHost(1024)
    let aside = screen.getByRole('complementary', { name: '案件 Agent' })
    expect(aside.getAttribute('style')).toContain(`width: ${AGENT_COLUMN_RAIL_WIDTH}px`)

    fireEvent.click(screen.getByRole('button', { name: '展开 Agent' }))
    expect(localStorage.getItem(AGENT_COLUMN_OPEN_STORAGE_KEY)).toBe('1')
    // 1024 虽已 userOpen，但 <1100 且 ≥900 → docked（用户手动打开在 ≥900 生效）
    aside = screen.getByRole('complementary', { name: '案件 Agent' })
    expect(aside.getAttribute('style')).toContain('width: 336px')

    rerender(
      <MemoryRouter initialEntries={['/cases/1']}>
        <AgentColumnHost containerWidth={800}>
          <div data-testid="page-body">案件主体</div>
        </AgentColumnHost>
      </MemoryRouter>,
    )
    aside = screen.getByRole('complementary', { name: '案件 Agent' })
    expect(aside.getAttribute('style')).toContain(`width: ${AGENT_COLUMN_RAIL_WIDTH}px`)

    rerender(
      <MemoryRouter initialEntries={['/cases/1']}>
        <AgentColumnHost containerWidth={1000}>
          <div data-testid="page-body">案件主体</div>
        </AgentColumnHost>
      </MemoryRouter>,
    )
    aside = screen.getByRole('complementary', { name: '案件 Agent' })
    expect(aside.getAttribute('style')).toContain('width: 336px')
  })

  it('窄容器（500）整列隐藏：没有 Agent aside，主体照常渲染', () => {
    renderHost(500)
    expect(screen.queryByRole('complementary', { name: '案件 Agent' })).toBeNull()
    expect(screen.getByTestId('page-body').textContent).toBe('案件主体')
  })

  it('传 agentPanel 时渲染到 docked 侧栏里；其 collapse 可把侧栏收回 32px 竖轨', () => {
    localStorage.setItem(AGENT_COLUMN_OPEN_STORAGE_KEY, '1')
    render(
      <MemoryRouter initialEntries={['/cases/1']}>
        <AgentColumnHost
          containerWidth={1600}
          agentPanel={({ collapse }) => (
            <button type="button" onClick={collapse}>
              面板内容
            </button>
          )}
        >
          <div data-testid="page-body">案件主体</div>
        </AgentColumnHost>
      </MemoryRouter>,
    )
    expect(screen.getByRole('button', { name: '面板内容' })).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '面板内容' }))
    expect(localStorage.getItem(AGENT_COLUMN_OPEN_STORAGE_KEY)).toBe('0')
    // 1600 宽仍 ≥1100 恒 docked（预算规则），但开合偏好已落 0
    expect(screen.getByRole('complementary', { name: '案件 Agent' })).toBeTruthy()
  })
})
