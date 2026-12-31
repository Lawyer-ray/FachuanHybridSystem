/**
 * store：`activeRuns`（本轮还在跑的栏）与 `streaming` 的同步。
 *
 * 契约是 `streaming === activeRuns.length > 0`：写 `streaming` 的每一处都在
 * `store/index.ts` 的 set 收口里同一个 patch 内算出 `activeRuns`（见 withActiveRuns）。
 * 这里验的正是「每一处」——开流（beginAnswerTurn）、轮末收尾（runAnswerStream 的
 * finally），以及用户按停止 / 开流失败这两条必须把两者一起归零的路径。
 *
 * 为什么它值得单独钉：`activeRuns` 是后续「栏级停止 / 哪一栏还在转」的唯一数据源，
 * 一旦某条退出路径漏清，界面就会挂着一个永远不结束的「还在跑」，而 `streaming`
 * 看着是对的——这种不一致不会有任何报错。
 */

import { beforeEach, describe, expect, it, vi } from 'vitest'

import * as copilotApi from './api'
import { useCopilot } from './store'
import type { AgentBackendOption, AgentSession } from './types'

vi.mock('./api', () => ({
  createSession: vi.fn(),
  fetchHistory: vi.fn(),
  openMessageStream: vi.fn(),
  openRegenerateStream: vi.fn(),
  decideApproval: vi.fn(),
  listSessions: vi.fn(),
  deleteSession: vi.fn(),
  steerSession: vi.fn(),
  clearSessionQueue: vi.fn(),
  submitAgentTask: vi.fn(),
  fetchPendingApprovals: vi.fn(),
  uploadAttachment: vi.fn(),
}))

const encoder = new TextEncoder()

function sseResponse(frames: string[]): Response {
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const frame of frames) controller.enqueue(encoder.encode(frame))
      controller.close()
    },
  })
  return new Response(body, { status: 200 })
}

const session: AgentSession = {
  session_id: 's-1',
  title: '',
  status: 'active',
  llm_model: '',
  agent_kind: 'pi',
  created_at: '',
  updated_at: '',
}

function option(kind: string): AgentBackendOption {
  return {
    kind,
    label: kind,
    description: '',
    available: true,
    reason: '',
    capabilities: {
      streaming: true,
      tool_calls: true,
      approval: true,
      compaction: true,
      steer: true,
      concurrent_in_session: false,
    },
  }
}

/** 不变量：`streaming` 就是 `activeRuns.length > 0`，两个方向都要成立 */
function expectSynced(): void {
  const { streaming, activeRuns } = useCopilot.getState()
  expect(streaming).toBe(activeRuns.length > 0)
}

/**
 * 一条**不会自己结束**的流：先推几帧，再由测试决定 close()。
 *
 * 用它才能在「流式进行中」观察 `activeRuns`——`send` 的 Promise 要等整流读完才
 * resolve，用普通 sseResponse 只能看到收尾后的状态。
 */
function holdingStream(frames: string[], doneFrame: string): { close: () => void } {
  let close = () => {}
  vi.mocked(copilotApi.openMessageStream).mockImplementation(() => {
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        for (const frame of frames) controller.enqueue(encoder.encode(frame))
        close = () => {
          controller.enqueue(encoder.encode(doneFrame))
          controller.close()
        }
      },
    })
    return Promise.resolve(new Response(body, { status: 200 }))
  })
  return { close: () => close() }
}

/** 一条响应 abort 的流（真实 fetch 中断时 read() 会 reject，这里 controller.error 等价） */
function abortableStream(firstFrame: string): void {
  vi.mocked(copilotApi.openMessageStream).mockImplementation(async (_s, _m, signal) => {
    let controller!: ReadableStreamDefaultController<Uint8Array>
    const abort = () => controller.error(new DOMException('Aborted', 'AbortError'))
    const body = new ReadableStream<Uint8Array>({
      start(c) {
        controller = c
        c.enqueue(encoder.encode(firstFrame))
        if (signal.aborted) abort()
        else signal.addEventListener('abort', abort)
      },
    })
    return new Response(body, { status: 200 })
  })
}

beforeEach(() => {
  vi.clearAllMocks()
  useCopilot.getState().reset()
})

describe('activeRuns：开流时记下本轮在跑的栏', () => {
  it('单栏：开流即非空，轮末归零（streaming 与它同步）', async () => {
    vi.mocked(copilotApi.createSession).mockResolvedValue(session)
    vi.mocked(copilotApi.fetchHistory).mockResolvedValue([])
    const stream = holdingStream(
      ['data: {"type":"delta","content":"半","agent":"pi"}\n\n'],
      'data: {"type":"done","session_id":"s-1","agent":"pi"}\n\n',
    )

    const sending = useCopilot.getState().send('合同有效吗')
    await vi.waitFor(() => expect(useCopilot.getState().messages).toHaveLength(2))

    // 单栏气泡没有 agentKind（与多答前一致），laneKey 按旧口径回落到 pi
    expect(useCopilot.getState().activeRuns).toEqual(['pi'])
    expect(useCopilot.getState().streaming).toBe(true)
    expectSynced()

    stream.close()
    await sending

    expect(useCopilot.getState().activeRuns).toEqual([])
    expect(useCopilot.getState().streaming).toBe(false)
    expectSynced()
  })

  it('多栏：activeRuns 是所有栏的 laneKey，顺序 = 栏序', async () => {
    useCopilot.setState({ backends: [option('pi'), option('dsh')], answerAgents: ['pi', 'dsh'] })
    vi.mocked(copilotApi.createSession).mockResolvedValue(session)
    vi.mocked(copilotApi.fetchHistory).mockResolvedValue([])
    const stream = holdingStream(
      [
        'data: {"type":"delta","content":"主","agent":"pi"}\n\n',
        'data: {"type":"delta","content":"次","agent":"dsh"}\n\n',
      ],
      'data: {"type":"done","session_id":"s-1","agents":["pi","dsh"]}\n\n',
    )

    const sending = useCopilot.getState().send('合同有效吗')
    await vi.waitFor(() => expect(useCopilot.getState().messages).toHaveLength(3))

    expect(useCopilot.getState().activeRuns).toEqual(['pi', 'dsh'])
    expectSynced()

    stream.close()
    await sending
    expect(useCopilot.getState().activeRuns).toEqual([])
    expectSynced()
  })
})

describe('activeRuns：重生成（regenerate）走同一收口', () => {
  it('开流即非空，收尾归零（与 send 同一条路径，不另写一份）', async () => {
    useCopilot.setState({
      sessionId: 's-1',
      messages: [{ id: 'db-42', role: 'assistant', content: '旧答', serverId: 42 }],
    })
    vi.mocked(copilotApi.fetchHistory).mockResolvedValue([])
    let close = () => {}
    vi.mocked(copilotApi.openRegenerateStream).mockImplementation(async () => {
      const body = new ReadableStream<Uint8Array>({
        start(controller) {
          controller.enqueue(encoder.encode('data: {"type":"delta","content":"新","agent":"pi"}\n\n'))
          close = () => {
            controller.enqueue(encoder.encode('data: {"type":"done","session_id":"s-1","agent":"pi"}\n\n'))
            controller.close()
          }
        },
      })
      return new Response(body, { status: 200 })
    })

    const regen = useCopilot.getState().regenerate(42, 'regenerate')
    await vi.waitFor(() => expect(useCopilot.getState().streaming).toBe(true))

    expect(useCopilot.getState().activeRuns.length).toBeGreaterThan(0)
    expectSynced()

    close()
    await regen

    expect(useCopilot.getState().activeRuns).toEqual([])
    expect(useCopilot.getState().streaming).toBe(false)
    expectSynced()
  })
})

describe('regenerate：review_feedback 只在该带时进请求体', () => {
  function stubOkStream(): void {
    vi.mocked(copilotApi.fetchHistory).mockResolvedValue([])
    vi.mocked(copilotApi.openRegenerateStream).mockResolvedValue(
      sseResponse(['data: {"type":"done","session_id":"s-1","agent":"dsh"}\n\n']),
    )
  }

  beforeEach(() => {
    useCopilot.setState({
      sessionId: 's-1',
      messages: [{ id: 'db-42', role: 'assistant', content: '旧答', serverId: 42, agentKind: 'dsh' }],
    })
  })

  it('「打回重写」带上 review_feedback，agents 只跑该栏', async () => {
    stubOkStream()

    await useCopilot.getState().regenerate(42, 'regenerate', '[r2] 未引用法条依据')

    const body = vi.mocked(copilotApi.openRegenerateStream).mock.calls[0]![1]
    expect(body).toEqual({
      from_message_id: 42,
      mode: 'regenerate',
      agents: ['dsh'],
      review_feedback: '[r2] 未引用法条依据',
    })
  })

  it('不传 / 空白 review_feedback → 请求体没有这个字段（普通重生成逐字不变）', async () => {
    stubOkStream()

    await useCopilot.getState().regenerate(42, 'regenerate')
    const plain = vi.mocked(copilotApi.openRegenerateStream).mock.calls[0]![1]
    expect(plain).toEqual({ from_message_id: 42, mode: 'regenerate', agents: ['dsh'] })
    expect('review_feedback' in plain).toBe(false)

    // 上一次收尾的 refreshHistory 把转录换成了空页（fetchHistory 桩返回 []）：
    // 恢复消息行才能再点一次
    useCopilot.setState({
      messages: [{ id: 'db-42', role: 'assistant', content: '旧答', serverId: 42, agentKind: 'dsh' }],
    })
    await useCopilot.getState().regenerate(42, 'regenerate', '   ')
    const blank = vi.mocked(copilotApi.openRegenerateStream).mock.calls[1]![1]
    expect('review_feedback' in blank).toBe(false)
  })
})

describe('activeRuns：退出路径必须与 streaming 一起归零', () => {
  it('用户按停止：不留「还在跑」的栏', async () => {
    vi.mocked(copilotApi.createSession).mockResolvedValue(session)
    vi.mocked(copilotApi.fetchHistory).mockResolvedValue([])
    abortableStream('data: {"type":"delta","content":"半","agent":"pi"}\n\n')

    const sending = useCopilot.getState().send('x')
    await vi.waitFor(() => expect(useCopilot.getState().streaming).toBe(true))
    expect(useCopilot.getState().activeRuns.length).toBeGreaterThan(0)

    useCopilot.getState().stop()
    await sending

    expect(useCopilot.getState().streaming).toBe(false)
    expect(useCopilot.getState().activeRuns).toEqual([])
    expectSynced()
  })

  it('开流失败（HTTP 非 2xx）：同样归零', async () => {
    vi.mocked(copilotApi.createSession).mockResolvedValue(session)
    vi.mocked(copilotApi.fetchHistory).mockResolvedValue([])
    vi.mocked(copilotApi.openMessageStream).mockResolvedValue(new Response(null, { status: 500 }))

    await useCopilot.getState().send('x')

    expect(useCopilot.getState().streaming).toBe(false)
    expect(useCopilot.getState().activeRuns).toEqual([])
    expectSynced()
  })

  it('流读到一半断掉（sawDone=false 的收尾路径）：同样归零', async () => {
    vi.mocked(copilotApi.createSession).mockResolvedValue(session)
    vi.mocked(copilotApi.fetchHistory).mockResolvedValue([])
    // 没有 done 帧就 EOF = 断流
    vi.mocked(copilotApi.openMessageStream).mockResolvedValue(
      sseResponse(['data: {"type":"delta","content":"半","agent":"pi"}\n\n']),
    )

    await useCopilot.getState().send('x')

    expect(useCopilot.getState().streaming).toBe(false)
    expect(useCopilot.getState().activeRuns).toEqual([])
    expectSynced()
  })

  it('登出清理（reset）：即使正在流式也一并归零', async () => {
    vi.mocked(copilotApi.createSession).mockResolvedValue(session)
    vi.mocked(copilotApi.fetchHistory).mockResolvedValue([])
    abortableStream('data: {"type":"delta","content":"半","agent":"pi"}\n\n')

    const sending = useCopilot.getState().send('x')
    await vi.waitFor(() => expect(useCopilot.getState().streaming).toBe(true))

    useCopilot.getState().reset()
    expect(useCopilot.getState().activeRuns).toEqual([])
    expect(useCopilot.getState().streaming).toBe(false)
    expectSynced()

    await sending
    expect(useCopilot.getState().activeRuns).toEqual([])
    expectSynced()
  })
})
