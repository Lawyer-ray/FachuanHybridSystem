// @vitest-environment jsdom
/**
 * 输入区上方的「后台还有 N 个在跑」胶囊（jsdom）。
 *
 * 四件事必须成立，缺一件这一行就会从「有用」变成「噪音」：
 * - 清单为空时**什么都不渲染**（连占位都不留）；
 * - 非空时给出条数，而不是把 N 条横着一排塞进输入区；
 * - 点击展开才列出每条的 label / status / 已跑时长，且 `aria-expanded` 与
 *   `aria-controls` 指向真实存在的展开区（读屏软件靠这两个属性找到内容）；
 * - 「刷新」失败不许抛：清单是增强信息，一个 404 不该在输入区冒出一行红字。
 */
import { act, fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../api', () => ({
  fetchBackground: vi.fn(),
  createSession: vi.fn(),
  fetchHistory: vi.fn(),
  fetchSessionStats: vi.fn(),
  openMessageStream: vi.fn(),
  decideApproval: vi.fn(),
  listSessions: vi.fn(),
  deleteSession: vi.fn(),
  steerSession: vi.fn(),
  clearSessionQueue: vi.fn(),
  submitAgentTask: vi.fn(),
  fetchPendingApprovals: vi.fn(),
  uploadAttachment: vi.fn(),
}))

import * as copilotApi from '../api'
import { useCopilot } from '../store'
import type { BackgroundItem } from '../types'
import { BackgroundRuns } from './BackgroundRuns'

/** 固定「现在」：已跑时长要断言具体数字，不能让用例自己跑掉几秒 */
const NOW = new Date('2026-01-01T00:00:00Z')

const ITEMS: BackgroundItem[] = [
  {
    kind: 'turn',
    id: 'r-1',
    label: 'pi 第 3 轮（断线续跑）',
    status: 'running',
    agent: 'pi',
    // 65 秒前开始 → 已跑时长显示 1m05s
    started_at: '2025-12-31T23:58:55Z',
  },
  { kind: 'subtask', id: 't-1', label: '整理证据目录', status: 'queued', agent: '', started_at: '' },
]

/** 时间旅行到位再挂载：组件挂载时读一次 Date.now() 作为「现在」 */
function renderAt(withItems: BackgroundItem[]): ReturnType<typeof render> {
  useCopilot.setState({ sessionId: 's-1', background: withItems })
  return render(<BackgroundRuns />)
}

beforeEach(() => {
  vi.clearAllMocks()
  vi.useFakeTimers({ now: NOW })
  useCopilot.getState().reset()
  vi.mocked(copilotApi.fetchBackground).mockResolvedValue({ session_id: 's-1', items: [], running: 0 })
})

describe('BackgroundRuns：后台清单胶囊', () => {
  it('清单为空：什么都不渲染（不占位）', () => {
    const { container } = renderAt([])

    expect(container.firstChild).toBeNull()
    container.remove()
  })

  it('非空：一条胶囊写明「后台还有 2 个在跑」，默认收起', () => {
    const { container } = renderAt(ITEMS)

    const toggle = screen.getByRole('button', { name: '后台还有 2 个在跑' })
    expect(toggle.getAttribute('aria-expanded')).toBe('false')
    // aria-controls 始终指向展开区（收起时区域用 hidden 藏起，id 仍然存在）
    expect(toggle.getAttribute('aria-controls')).toBeTruthy()
    expect(screen.queryByRole('region', { name: '后台运行清单' })).toBeNull()
    container.remove()
  })

  it('点击展开：列出 label / status / 已跑时长，aria 指向同一个区域', () => {
    const { container } = renderAt(ITEMS)
    const toggle = screen.getByRole('button', { name: '后台还有 2 个在跑' })

    fireEvent.click(toggle)

    expect(toggle.getAttribute('aria-expanded')).toBe('true')
    const region = screen.getByRole('region', { name: '后台运行清单' })
    expect(region.id).toBe(toggle.getAttribute('aria-controls'))
    expect(region.textContent).toContain('pi 第 3 轮（断线续跑）')
    expect(region.textContent).toContain('运行中')
    expect(region.textContent).toContain('整理证据目录')
    expect(region.textContent).toContain('排队中')
    // 已跑时长：65 秒 → 1m05s；`started_at` 缺值的那条不编时长（不显示 0.0s）
    expect(region.textContent).toContain('1m05s')
    expect(region.textContent).not.toContain('0.0s')

    // 再点一次收起（律师点开看完就收，不该只能靠刷新页面收）
    fireEvent.click(toggle)
    expect(toggle.getAttribute('aria-expanded')).toBe('false')
    expect(screen.queryByRole('region', { name: '后台运行清单' })).toBeNull()
    container.remove()
  })

  it('「刷新」失败不抛：不冒出错误、清单保持原样', async () => {
    vi.mocked(copilotApi.fetchBackground).mockRejectedValue(new Error('404 会话没了'))
    const { container } = renderAt(ITEMS)
    fireEvent.click(screen.getByRole('button', { name: '后台还有 2 个在跑' }))

    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: '刷新' }))
    })

    expect(copilotApi.fetchBackground).toHaveBeenCalledWith('s-1')
    // 失败静默：胶囊还在，条数照旧，也没有多出一句错误
    expect(screen.getByRole('button', { name: '后台还有 2 个在跑' })).toBeTruthy()
    expect(screen.getByRole('region', { name: '后台运行清单' }).textContent).toContain('整理证据目录')
    expect(useCopilot.getState().lastError).toBeNull()
    container.remove()
  })
})
