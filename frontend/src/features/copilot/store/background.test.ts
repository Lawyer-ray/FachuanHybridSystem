/**
 * 后台清单的 store 口径（node 环境）。
 *
 * 清单是**增强信息**：它的全部风险都在「拉不到时会不会拖累主流程」，所以这里断言
 * 的都是降级行为，而不是成功路径的样子：
 * - 失败静默（不抛、不写 lastError）；
 * - 流式中不拉（本轮的事归 SSE 帧）；
 * - 换会话清空 + 迟到的结果丢弃（A 会话的「还有 2 个在跑」不得挂到 B 会话上）。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../api', () => ({
  createSession: vi.fn(),
  fetchHistory: vi.fn(),
  fetchSessionStats: vi.fn(),
  fetchBackground: vi.fn(),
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
import { useCopilot } from './index'

const SNAPSHOT = {
  session_id: 's-1',
  running: 2,
  items: [
    { kind: 'turn' as const, id: 'r-1', label: 'pi 第 3 轮（断线续跑）', status: 'running', agent: 'pi', started_at: '' },
    { kind: 'subtask' as const, id: 't-1', label: '整理证据目录', status: 'queued', agent: '', started_at: '' },
  ],
}

beforeEach(() => {
  vi.clearAllMocks()
  useCopilot.getState().reset()
  vi.mocked(copilotApi.fetchHistory).mockResolvedValue([])
  vi.mocked(copilotApi.fetchSessionStats).mockRejectedValue(new Error('不关心'))
})

describe('refreshBackground', () => {
  it('拉到清单写进 store', async () => {
    useCopilot.setState({ sessionId: 's-1' })
    vi.mocked(copilotApi.fetchBackground).mockResolvedValue(SNAPSHOT)

    await useCopilot.getState().refreshBackground()

    expect(copilotApi.fetchBackground).toHaveBeenCalledWith('s-1')
    expect(useCopilot.getState().background).toEqual(SNAPSHOT.items)
  })

  it('失败静默：不抛、不写 lastError、清单保持原样', async () => {
    useCopilot.setState({ sessionId: 's-1', background: SNAPSHOT.items })
    vi.mocked(copilotApi.fetchBackground).mockRejectedValue(new Error('404 / 网络错'))

    await expect(useCopilot.getState().refreshBackground()).resolves.toBeUndefined()

    expect(useCopilot.getState().lastError).toBeNull()
    expect(useCopilot.getState().background).toEqual(SNAPSHOT.items)
  })

  it('流式中不拉（本轮的事归 SSE 帧）', async () => {
    useCopilot.setState({ sessionId: 's-1', streaming: true })

    await useCopilot.getState().refreshBackground()

    expect(copilotApi.fetchBackground).not.toHaveBeenCalled()
  })

  it('没有当前会话时不拉（清单是会话的事实）', async () => {
    useCopilot.setState({ sessionId: null })

    await useCopilot.getState().refreshBackground()

    expect(copilotApi.fetchBackground).not.toHaveBeenCalled()
  })

  it('等待期间切走：迟到的清单不写进当前会话', async () => {
    useCopilot.setState({ sessionId: 's-1' })
    let release!: (value: typeof SNAPSHOT) => void
    vi.mocked(copilotApi.fetchBackground).mockReturnValue(
      new Promise((resolve) => {
        release = resolve
      }),
    )

    const pending = useCopilot.getState().refreshBackground()
    // 请求在途时切到另一个会话
    useCopilot.setState({ sessionId: 's-2' })
    release(SNAPSHOT)
    await pending

    expect(useCopilot.getState().background).toEqual([])
  })

  it('换会话清空上一份清单', async () => {
    useCopilot.setState({ sessionId: 's-1', background: SNAPSHOT.items })

    await useCopilot.getState().switchSession('s-2')

    expect(useCopilot.getState().background).toEqual([])
  })
})
