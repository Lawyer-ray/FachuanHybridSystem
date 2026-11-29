/**
 * 工具行结算：停止 / 断线后，本轮还在等结果的工具行必须落下 `stopped`。
 *
 * 用户看到的 bug 很具体：点了停止，正文停了、气泡灰了，可那几行工具还在转圈——
 * `toolState` 早就定义了 `'stopped'`，却**全仓没有一个写入点**。转圈的工具行读起来
 * 就是「停止没生效」，于是律师会再点几次、或者干脆刷新页面。
 *
 * 两条路径都必须结算（`runAnswerStream` 的 catch → 主动停止；
 * `settleAfterStream` 的「没等到 done」与 aborted 分支 → 断线/停止），且**只动本轮**：
 * 「停止后马上又发一句」时下一轮的工具行已经在同一个 messages 数组里，扫全场会把
 * 它们一起标成中止（与 markInterrupted 踩过的是同一个坑）。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../api', () => ({
  createSession: vi.fn(),
  fetchHistory: vi.fn(),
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
import type { ChatMessage } from '../types'
import { useCopilot } from './index'
import { settleRunningTools } from './turn-settle'

const encoder = new TextEncoder()

/** 把一组 SSE 帧包成真实 Response（body 为 ReadableStream，读完即 EOF） */
function sseResponse(frames: string[]): Response {
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const frame of frames) controller.enqueue(encoder.encode(frame))
      controller.close()
    },
  })
  return new Response(body, { status: 200 })
}

/** 同一组帧，但**不关流**：等 `stop()` 把连接掐断（真实 fetch 中断会让 read() reject） */
function abortableResponse(frames: string[], signal: AbortSignal): Response {
  let controller!: ReadableStreamDefaultController<Uint8Array>
  const abort = () => controller.error(new DOMException('Aborted', 'AbortError'))
  const body = new ReadableStream<Uint8Array>({
    start(c) {
      controller = c
      for (const frame of frames) c.enqueue(encoder.encode(frame))
      if (signal.aborted) abort()
      else signal.addEventListener('abort', abort)
    },
  })
  return new Response(body, { status: 200 })
}

const TOOL_CALL_FRAME = 'data: {"type":"tool_call","tool_call_id":"c1","name":"get_case","arguments":{}}\n\n'

/** 转录里的工具行（本文件的观测点；每轮只有一条） */
function toolRows(): ChatMessage[] {
  return useCopilot.getState().messages.filter((m) => m.role === 'tool')
}

beforeEach(() => {
  vi.clearAllMocks()
  useCopilot.getState().reset()
  vi.mocked(copilotApi.fetchHistory).mockResolvedValue([])
})

describe('settleRunningTools：只结算本轮的工具行', () => {
  it('本轮 running / preparing → stopped，已结算的与别的轮次一律不动', () => {
    useCopilot.setState({
      messages: [
        { id: 'u1', role: 'user', content: '第一轮' },
        { id: 'a1', role: 'assistant', content: '第一轮的回答' },
        // 上一轮遗留的运行中工具行：不属于本轮（本轮的气泡 id 在它后面）
        { id: 't-prev', role: 'tool', content: '', toolName: 'get_client', toolState: 'running' },
        { id: 'u2', role: 'user', content: '这一轮' },
        { id: 'a2', role: 'assistant', content: '', streaming: true },
        { id: 't-run', role: 'tool', content: '', toolName: 'get_case', toolState: 'running', toolStartedAt: 1_000 },
        { id: 't-prep', role: 'tool', content: '', toolName: 'read_folder_file', toolState: 'preparing' },
        { id: 't-ok', role: 'tool', content: '结果', toolName: 'list_cases', toolState: 'ok' },
        { id: 't-err', role: 'tool', content: '失败', toolName: 'bash', toolState: 'error' },
      ],
    })

    settleRunningTools(useCopilot.setState, new Set(['a2']))

    const byId = new Map(useCopilot.getState().messages.map((m) => [m.id, m]))
    expect(byId.get('t-run')?.toolState).toBe('stopped')
    expect(byId.get('t-prep')?.toolState).toBe('stopped')
    // 结算时刻补上：状态已终结，耗时不该继续跟着时钟涨
    expect(byId.get('t-run')?.toolEndedAt).toBeTypeOf('number')
    // 已结算的不改写（ok / error 是后端给的结论）
    expect(byId.get('t-ok')?.toolState).toBe('ok')
    expect(byId.get('t-err')?.toolState).toBe('error')
    // 别的轮次：停止这一轮不该顺手改上一轮的账
    expect(byId.get('t-prev')?.toolState).toBe('running')
  })

  it('停止后马上又发一句：下一轮（user 已在转录里）的工具行不受影响', () => {
    useCopilot.setState({
      messages: [
        { id: 'u1', role: 'user', content: '这一轮' },
        { id: 'a1', role: 'assistant', content: '', streaming: true },
        { id: 't-1', role: 'tool', content: '', toolName: 'get_case', toolState: 'running' },
        // 下一轮：user 一入列，本轮的结算区域就到它为止
        { id: 'u2', role: 'user', content: '下一轮' },
        { id: 'a2', role: 'assistant', content: '', streaming: true },
        { id: 't-2', role: 'tool', content: '', toolName: 'get_client', toolState: 'running' },
      ],
    })

    settleRunningTools(useCopilot.setState, new Set(['a1']))

    const byId = new Map(useCopilot.getState().messages.map((m) => [m.id, m]))
    expect(byId.get('t-1')?.toolState).toBe('stopped')
    expect(byId.get('t-2')?.toolState).toBe('running')
  })

  it('本轮气泡不在转录里（已切会话 / 已被历史替换）：什么都不改，也不抛', () => {
    const messages: ChatMessage[] = [
      { id: 'u1', role: 'user', content: 'x' },
      { id: 't-1', role: 'tool', content: '', toolName: 'get_case', toolState: 'running' },
    ]
    useCopilot.setState({ messages })

    expect(() => settleRunningTools(useCopilot.setState, new Set(['没这条']))).not.toThrow()
    expect(useCopilot.getState().messages).toEqual(messages)
  })
})

describe('settleRunningTools：接在两条真实路径上', () => {
  it('点停止：本轮工具行 running → stopped（正文与气泡照旧保留）', async () => {
    useCopilot.setState({ sessionId: 's-1' })
    vi.mocked(copilotApi.openMessageStream).mockImplementation(async (_sessionId, _message, signal) =>
      abortableResponse([TOOL_CALL_FRAME], signal),
    )

    const sending = useCopilot.getState().send('查一下这个案子')
    await vi.waitFor(() => expect(toolRows()[0]?.toolState).toBe('running'))

    useCopilot.getState().stop()
    await sending

    expect(toolRows()[0]?.toolState).toBe('stopped')
    // 停止的既有口径不变：正文保留、只标截断
    expect(useCopilot.getState().messages[1]?.truncated).toBe(true)
    expect(useCopilot.getState().streaming).toBe(false)
  })

  it('断线（没等到 done）：本轮工具行同样结算成 stopped', async () => {
    useCopilot.setState({ sessionId: 's-1' })
    vi.mocked(copilotApi.openMessageStream).mockResolvedValue(sseResponse([TOOL_CALL_FRAME]))

    await useCopilot.getState().send('查一下这个案子')

    expect(toolRows()[0]?.toolState).toBe('stopped')
  })
})
