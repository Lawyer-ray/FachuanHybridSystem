// @vitest-environment jsdom
/**
 * `useActiveSession` 的待审列表补拉（jsdom + fake timers）。
 *
 * 补的是真机手测踩到的静默缺口：律师**没在跟**某个会话时（面板开着、但那一栏不在
 * 流式输出），新弹的审批卡不会自己浮出来——只在 sessionId / streaming 变化时拉一次的
 * 那版实现里，卡要等到他切会话或发下一句才出现。而服务端闸门等满 150 秒就按拒绝处理，
 * 于是律师看到的是「AI 的动作被拒绝了」，那张卡他一次都没见过。
 *
 * 五条不变量（外加「切会话不叠定时器」）：
 * - 非流式时按固定间隔反复拉，不是只拉一次；
 * - 流式中不拉（本轮的卡走 SSE 帧），从非流式转进去时定时器立刻停；
 * - 没有当前会话时不拉（没有该收的卡）；
 * - 标签页切到后台时跳过这一次，切回前台恢复；
 * - 卸载（宿主关闭）后不再拉——留着一个后台打接口的定时器是最常见的那种漏。
 *
 * 用**真实 store**：被测的就是「真实 store 的装配 + 真实定时器节奏」，把 store mock 掉
 * 等于自己跟自己演。只 mock 网络层（`../api`），用「有没有打 `/approvals/pending`」
 * （`fetchPendingApprovals`）当观测点——它是补拉唯一的可观测副作用。
 */
import type { ReactNode } from 'react'

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const apiMock = vi.hoisted(() => ({
  listSessions: vi.fn(),
  fetchBackends: vi.fn(),
  fetchHistory: vi.fn(),
  fetchSessionStats: vi.fn(),
  fetchPendingApprovals: vi.fn(),
  fetchPendingQuestions: vi.fn(),
  // 后台清单搭同一条定时器的车（见文件末的用例），这里一并 mock 掉
  fetchBackground: vi.fn(),
}))

vi.mock('../api', () => apiMock)

import type { BackgroundItem } from '../api/background'
import { useCopilot } from '../store'
import { APPROVAL_POLL_INTERVAL_MS, useActiveSession } from './use-active-session'

/** 打了多少次 `/approvals/pending`（补拉的唯一可观测副作用） */
function approvalPulls(): number {
  return apiMock.fetchPendingApprovals.mock.calls.length
}

/** 打了多少次 `/sessions/{id}/background`（同一条定时器顺带拉的那一下） */
function backgroundPulls(): number {
  return apiMock.fetchBackground.mock.calls.length
}

/** 挂载 hook（宿主侧只需要一个 QueryClient：会话列表查询要用） */
function renderActiveSession() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } })
  return renderHook(() => useActiveSession(), {
    wrapper: ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    ),
  })
}

/** 冲掉挂载时那批 async 装配（switchSession / loadBackends / 首次补拉）的微任务 */
async function flush(): Promise<void> {
  await act(async () => {})
}

/** 推进假时钟并把期间产生的微任务/状态更新一起冲干净 */
async function advance(ms: number): Promise<void> {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms)
  })
}

/** 覆盖 jsdom 的 `document.visibilityState`（原型上是只读 getter，只能在实例上盖） */
function setVisibility(state: DocumentVisibilityState): void {
  Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => state })
}

/** 删掉实例上的覆盖，露出 jsdom 原型默认的 `visible` */
function restoreVisibility(): void {
  Reflect.deleteProperty(document, 'visibilityState')
}

beforeEach(() => {
  vi.useFakeTimers()
  vi.clearAllMocks()
  useCopilot.getState().reset()
  apiMock.listSessions.mockResolvedValue([])
  apiMock.fetchBackends.mockResolvedValue([])
  apiMock.fetchHistory.mockResolvedValue([])
  // 水位是增强信息（store 内部静默），这里让它失败即可
  apiMock.fetchSessionStats.mockRejectedValue(new Error('不关心'))
  apiMock.fetchPendingApprovals.mockResolvedValue([])
  apiMock.fetchPendingQuestions.mockResolvedValue([])
  apiMock.fetchBackground.mockResolvedValue({ session_id: 's-1', items: [], running: 0 })
})

afterEach(() => {
  restoreVisibility()
  vi.useRealTimers()
})

describe('useActiveSession：待审列表补拉', () => {
  it('非流式时每 8 秒补拉一次（不是只在切会话时拉过一次）', async () => {
    useCopilot.setState({ sessionId: 's-1', streaming: false })
    renderActiveSession()
    await flush()
    const mounted = approvalPulls()
    expect(mounted).toBe(1)

    // 差 1 毫秒不算到点：间隔就是常量写的那个值，不是「大约」
    await advance(APPROVAL_POLL_INTERVAL_MS - 1)
    expect(approvalPulls()).toBe(mounted)

    await advance(1)
    expect(approvalPulls()).toBe(mounted + 1)

    // 而且是**持续**轮：再过一个间隔又拉一次（一次性的补救挡不住「律师一直没动」）
    await advance(APPROVAL_POLL_INTERVAL_MS)
    expect(approvalPulls()).toBe(mounted + 2)
  })

  it('流式中不补拉（本轮的卡走 SSE 帧）', async () => {
    useCopilot.setState({ sessionId: 's-1', streaming: true })
    renderActiveSession()
    await flush()

    // 流式时连挂载那一次也不拉（既有口径：帧会送到，重复拉是浪费）
    expect(approvalPulls()).toBe(0)
    await advance(APPROVAL_POLL_INTERVAL_MS * 3)
    expect(approvalPulls()).toBe(0)
  })

  it('从非流式转成流式：定时器立刻停，之后不再补拉', async () => {
    useCopilot.setState({ sessionId: 's-1', streaming: false })
    renderActiveSession()
    await flush()
    const mounted = approvalPulls()

    await act(async () => {
      useCopilot.setState({ streaming: true })
    })
    await advance(APPROVAL_POLL_INTERVAL_MS * 3)
    expect(approvalPulls()).toBe(mounted)
  })

  it('没有当前会话时不补拉（没有该收的卡）', async () => {
    useCopilot.setState({ sessionId: null, streaming: false })
    renderActiveSession()
    await flush()
    // 挂载时那一次仍会发生（store 内部按 sessionId 过滤），但之后不该再有
    const mounted = approvalPulls()

    await advance(APPROVAL_POLL_INTERVAL_MS * 3)
    expect(approvalPulls()).toBe(mounted)
  })

  it('标签页切到后台时跳过这一次，切回前台恢复', async () => {
    useCopilot.setState({ sessionId: 's-1', streaming: false })
    renderActiveSession()
    await flush()
    const mounted = approvalPulls()

    setVisibility('hidden')
    await advance(APPROVAL_POLL_INTERVAL_MS * 2)
    expect(approvalPulls()).toBe(mounted)

    setVisibility('visible')
    await advance(APPROVAL_POLL_INTERVAL_MS)
    expect(approvalPulls()).toBe(mounted + 1)
  })

  it('切会话不叠出第二个定时器（cleanup 在 sessionId 变化时生效）', async () => {
    useCopilot.setState({ sessionId: 's-1', streaming: false })
    renderActiveSession()
    await flush()

    await act(async () => {
      useCopilot.setState({ sessionId: 's-2' })
    })
    await flush()
    const switched = approvalPulls()

    // 一个间隔只有一次：漏了 cleanup 的话旧会话的定时器还在跳，这里会拿到 +2
    await advance(APPROVAL_POLL_INTERVAL_MS)
    expect(approvalPulls()).toBe(switched + 1)
  })

  it('同一个 tick 里顺带拉一次后台清单（不新起第二条定时器）', async () => {
    useCopilot.setState({ sessionId: 's-1', streaming: false })
    renderActiveSession()
    await flush()
    const mountedApprovals = approvalPulls()
    const mountedBackground = backgroundPulls()
    // 挂载即拉一次（每轮流结束 / 切会话同一个口径）
    expect(mountedBackground).toBe(1)

    await advance(APPROVAL_POLL_INTERVAL_MS)

    // 两条请求在同一个 tick 里各多一次：漏接的那一条会停在 mounted 上
    expect(approvalPulls()).toBe(mountedApprovals + 1)
    expect(backgroundPulls()).toBe(mountedBackground + 1)
  })

  it('卸载后不再补拉（宿主关闭不留后台打接口的定时器）', async () => {
    useCopilot.setState({ sessionId: 's-1', streaming: false })
    const { unmount } = renderActiveSession()
    await flush()
    const mounted = approvalPulls()

    unmount()
    await advance(APPROVAL_POLL_INTERVAL_MS * 3)
    expect(approvalPulls()).toBe(mounted)
  })
})

/** 一条后台运行项（断线续跑的轮次）——清单非空就是「还有东西在替我干活」 */
const runningTurn: BackgroundItem = {
  kind: 'turn',
  id: 'run-1',
  label: '断线续跑的轮次',
  status: 'running',
  agent: 'pi',
  started_at: '',
}

/** 打了几次 `/sessions/{id}/messages`（历史刷新唯一的可观测副作用） */
function historyPulls(): number {
  return apiMock.fetchHistory.mock.calls.length
}

describe('useActiveSession：后台清单由有到无 → 补一次历史刷新', () => {
  it('后台跑完（清单非空 → 空）时刷新一次转录：结果不靠律师手动刷新才出现', async () => {
    useCopilot.setState({ sessionId: 's-1', streaming: false })
    renderActiveSession()
    await flush()
    const mounted = historyPulls()

    // 后台有东西在跑：此刻刷转录没有意义，不刷
    await act(async () => {
      useCopilot.setState({ background: [runningTurn] })
    })
    expect(historyPulls()).toBe(mounted)

    // 跑完了（清单变空）：这一次刷新就是「结果稍后自动出现」的兑现点
    await act(async () => {
      useCopilot.setState({ background: [] })
    })
    await flush()
    expect(historyPulls()).toBe(mounted + 1)

    // 只刷一次：之后每拍空清单都不该再打历史接口
    await advance(APPROVAL_POLL_INTERVAL_MS)
    expect(historyPulls()).toBe(mounted + 1)
  })

  it('清单一直为空不刷（没有后台任务时多打一次历史接口是纯浪费）', async () => {
    useCopilot.setState({ sessionId: 's-1', streaming: false })
    renderActiveSession()
    await flush()
    const mounted = historyPulls()

    await advance(APPROVAL_POLL_INTERVAL_MS * 3)
    expect(historyPulls()).toBe(mounted)
  })

  it('流式中不刷（这一轮归 SSE 帧，且 refreshHistory 自己也会被 streaming 拦住）', async () => {
    useCopilot.setState({ sessionId: 's-1', streaming: false })
    renderActiveSession()
    await flush()
    const mounted = historyPulls()

    await act(async () => {
      useCopilot.setState({ streaming: true, background: [runningTurn] })
    })
    await act(async () => {
      useCopilot.setState({ background: [] })
    })
    await flush()
    expect(historyPulls()).toBe(mounted)
  })

  it('切会话清空清单不当作「后台跑完了」（切换本身已拉过一次历史）', async () => {
    useCopilot.setState({ sessionId: 's-1', streaming: false, background: [runningTurn] })
    renderActiveSession()
    await flush()
    const mounted = historyPulls()

    // switchSession 会把清单清空（它是**会话的**事实），那不是「后台跑完」
    await act(async () => {
      useCopilot.setState({ sessionId: 's-2', background: [] })
    })
    await flush()
    expect(historyPulls()).toBe(mounted)
  })
})

describe('useActiveSession：首轮能力推导', () => {
  it('新对话 / 首轮列表未回来时，优先按本轮勾选的第一个可用后端推导能力（不回落到 selectedAgentKind）', async () => {
    const backends = [
      {
        kind: 'qoder',
        label: 'Qoder',
        description: '',
        available: true,
        reason: '',
        capabilities: { streaming: true, steer: false, compaction: false },
      },
      {
        kind: 'pydantic-ai',
        label: 'Pydantic AI',
        description: '',
        available: true,
        reason: '',
        capabilities: { streaming: true, steer: true, compaction: true },
      },
    ]
    apiMock.fetchBackends.mockResolvedValue(backends)
    useCopilot.setState({
      sessionId: null,
      streaming: false,
      backends,
      selectedAgentKind: 'qoder',
    })
    // 走真实勾选路径（同时写入新对话持久化，不被挂载期 hydrateAnswerSelection 冲回空数组）
    useCopilot.getState().toggleAnswerAgent('pydantic-ai')

    const { result } = renderActiveSession()
    await flush()

    expect(result.current.currentAgentKind).toBeNull()
    expect(result.current.currentCapabilities.steer).toBe(true)
    expect(result.current.currentCapabilities.compaction).toBe(true)
  })

  it('未勾选本轮后端时，新对话回落到 selectedAgentKind 的能力声明', async () => {
    const backends = [
      {
        kind: 'qoder',
        label: 'Qoder',
        description: '',
        available: true,
        reason: '',
        capabilities: { streaming: true, steer: false, compaction: false },
      },
      {
        kind: 'pydantic-ai',
        label: 'Pydantic AI',
        description: '',
        available: true,
        reason: '',
        capabilities: { streaming: true, steer: true, compaction: true },
      },
    ]
    apiMock.fetchBackends.mockResolvedValue(backends)
    useCopilot.setState({
      sessionId: null,
      streaming: false,
      backends,
      selectedAgentKind: 'qoder',
      answerAgents: [],
    })

    const { result } = renderActiveSession()
    await flush()

    expect(result.current.currentCapabilities.steer).toBe(false)
    expect(result.current.currentCapabilities.compaction).toBe(false)
  })
})
