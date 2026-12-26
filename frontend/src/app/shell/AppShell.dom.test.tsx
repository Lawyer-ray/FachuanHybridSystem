// @vitest-environment jsdom
/**
 * AppShell 手机端壳层契约（jsdom）：不再渲染底部常驻 AI 问答悬浮条，
 * 也不为它额外保留 76px 底部留白。
 */
import { render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const shell = vi.hoisted(() => ({ copilotOpen: false, toggleCopilot: vi.fn() }))

vi.mock('@/components/shared/AppNavbar', () => ({ AppNavbar: () => null }))
vi.mock('../preload', () => ({
  CopilotPanelLazy: () => null,
  preloadAllRoutes: vi.fn(),
  preloadRoute: vi.fn(),
  whenIdle: () => () => {},
}))
vi.mock('./use-copilot-shell', () => ({
  useCopilotShell: () => ({
    copilotOpen: shell.copilotOpen,
    copilotMounted: shell.copilotOpen,
    effectiveDocked: false,
    isXlUp: false,
    toggleCopilot: shell.toggleCopilot,
    toggleCopilotDock: vi.fn(),
    searchOpen: false,
    setSearchOpen: vi.fn(),
  }),
}))
vi.mock('@/features/copilot/store', () => ({
  useCopilot: { getState: () => ({ setPageHint: vi.fn() }) },
}))
vi.mock('@/features/copilot/domain', () => ({ describeLocation: () => '首页' }))

import { AppShell } from './AppShell'

function setup(route = '/') {
  render(
    <MemoryRouter initialEntries={[route]}>
      <Routes>
        <Route path="/" element={<AppShell />}>
          <Route index element={<div>home-content</div>} />
          <Route path="bot" element={<div>bot-content</div>} />
        </Route>
      </Routes>
    </MemoryRouter>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  shell.copilotOpen = false
})

describe('AppShell 手机端壳层', () => {
  it('不再渲染底部常驻 AI 问答悬浮入口', () => {
    setup()
    expect(screen.queryByRole('button', { name: '打开 Bot' })).toBeNull()
    expect(screen.queryByText('问 AI…')).toBeNull()
  })

  it('内容区不再为底部悬浮条预留 76px 底部 padding', () => {
    setup()
    const wrapper = screen.getByText('home-content').parentElement
    expect(wrapper?.className).not.toContain('76px')
  })
})
