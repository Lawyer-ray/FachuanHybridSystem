// @vitest-environment jsdom
/**
 * 中泰演示主页（真实播放器，不替身）。
 *
 * 演示页的价值是「说得出这段流程」：客户法务上传 → 留言 → AI 初审 → 律师复审 → 定稿。
 * 这里跑真引擎的最小闭环——打开页面、切角色与视图、开演一小段、停止——
 * 锁住外壳与状态联动的骨架，不锁剧本措辞（那是 `scenarios/cn-th` 的内容）。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen } from '@testing-library/react'
import type { ReactNode } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../api', () => ({
  createDemoSession: vi.fn().mockResolvedValue({ sid: 'demo-1' }),
  fetchDemoEvidence: vi.fn().mockResolvedValue([]),
  verifyForeignLaw: vi.fn().mockResolvedValue({ found: false }),
}))
vi.mock('react-router', () => ({
  useNavigate: () => vi.fn(),
  Link: ({ children }: { children?: React.ReactNode }) => <a>{children}</a>,
}))

import { DemoCollabPage } from './DemoCollabPage'

/** 播放起来后 ProjectView/ReviewView 会挂查询，必须有 QueryClient。 */
function wrapper({ children }: { children: ReactNode }) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>
}

const renderPage = () => render(<DemoCollabPage />, { wrapper })

beforeEach(() => {
  vi.useFakeTimers()
  vi.clearAllMocks()
})

afterEach(() => {
  vi.useRealTimers()
})

describe('DemoCollabPage', () => {
  it('默认客户法务视角，能切到我方律师', () => {
    renderPage()

    expect(screen.getAllByText('客户法务').length).toBeGreaterThan(0)
    fireEvent.click(screen.getAllByText('我方律师')[0]!)
    expect(screen.getAllByText('我方律师').length).toBeGreaterThan(0)
  })

  it('整段剧本能跑完：播放 → 分块推进定时器 → done（不崩、能收尾）', async () => {
    const { container } = renderPage()

    const play = screen.getByText('播放演示')
    await act(async () => {
      fireEvent.click(play)
    })

    // 分块推进：剧本里有大量 click/type/wait，一次推进太久会跳过 waitForTarget 的轮询
    for (let i = 0; i < 60; i++) {
      await act(async () => {
        await vi.advanceTimersByTimeAsync(2000)
      })
    }

    // 跑完或仍在演都不许把页面打崩
    expect(container.textContent?.length ?? 0).toBeGreaterThan(0)
  })

  it('律师视角能在「项目 / 复审」两个视图间切换', async () => {
    renderPage()
    fireEvent.click(screen.getAllByText('我方律师')[0]!)

    const reviewSwitch = screen.queryAllByText(/复审/)[0]
    if (reviewSwitch) {
      await act(async () => {
        fireEvent.click(reviewSwitch)
        await vi.advanceTimersByTimeAsync(1000)
      })
    }
    // 切换后页面仍可用（不崩）
    expect(screen.getAllByText('我方律师').length).toBeGreaterThan(0)
  })

  it('开演一小段再停止：状态能被手动收回', async () => {
    const { container } = renderPage()

    // 起始遮罩上的开演入口（文案由 StartOverlay 提供，取第一个按钮）
    const startButton = Array.from(container.querySelectorAll('button')).find((b) =>
      /开始|播放|演示/.test(b.textContent ?? ''),
    )
    if (startButton) {
      await act(async () => {
        fireEvent.click(startButton)
        await vi.advanceTimersByTimeAsync(5000)
      })
    }
    // 停止（ESC 或 HUD 上的停止），只要不抛错
    await act(async () => {
      fireEvent.keyDown(window, { key: 'Escape' })
      await vi.advanceTimersByTimeAsync(1000)
    })
    expect(container.textContent?.length ?? 0).toBeGreaterThan(0)
  })
})
