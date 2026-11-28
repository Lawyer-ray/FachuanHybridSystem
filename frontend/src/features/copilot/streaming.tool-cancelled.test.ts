/**
 * `tool_cancelled` 帧的分发 + `tool_call.status === 'paused'` 的落库（node 环境）。
 *
 * ## 为什么这个小文件必须存在
 *
 * 与 `streaming.ui-snapshot.test.ts` 同一个来历（2026-11-27 红队评审 P0-1）：只加了
 * handler 工厂、忘了 `streaming.ts` 里 `switch (event.type)` 的 case，帧就落进
 * `default: break` 被**静默丢弃**，而编译期不报错（`turn-handlers.ts` 用展开合并，
 * TS 的 excess-property 检查对 spread 不生效）。
 *
 * 三条口径都在这里钉死：
 * 1. 取消帧走 `onToolCancelled`，**不走** `onToolResult`——它不携带结果，模型随后才会
 *    收到那条「已按用户要求取消」（转成 tool_result 会把那一行记成「失败」）；
 * 2. 取消只把**那一行**结算成 `stopped` 并补 `toolEndedAt`（耗时停止），同轮别的工具照跑；
 * 3. `tool_call` 帧带 `status: 'paused'`（等外部资源）→ 行就是 `paused`，不是 `running`。
 */

import { beforeEach, describe, expect, it, vi } from 'vitest'

import { consumeAgentStream, dispatchAgentEvent } from './streaming'
import type { StreamHandlers } from './streaming'
import { useCopilot } from './store'
import { createTurnHandlers } from './turn-handlers'
import type { AgentStreamEvent } from './types'

/** 把若干 SSE 帧拼成一个一次性 Response（服务端就是这么发的） */
function sseResponse(frames: string[]): Response {
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      const encoder = new TextEncoder()
      for (const frame of frames) controller.enqueue(encoder.encode(frame))
      controller.close()
    },
  })
  return new Response(body)
}

/** 最小 handlers：只需要实现被断言的那几个，其余给空实现 */
function handlers(overrides: Partial<StreamHandlers> = {}): StreamHandlers {
  return {
    onThinking: vi.fn(),
    onDelta: vi.fn(),
    onToolCall: vi.fn(),
    onToolResult: vi.fn(),
    onUsage: vi.fn(),
    onApproval: vi.fn(),
    onQueued: vi.fn(),
    onCompaction: vi.fn(),
    onProgress: vi.fn(),
    onError: vi.fn(),
    onDone: vi.fn(),
    ...overrides,
  } as StreamHandlers
}

const CANCELLED_FRAME = {
  type: 'tool_cancelled',
  tool_call_id: 'c1',
  name: 'mcp__fachuan__legal_research',
  reason: '用户点了停止',
} as const

/** 真实 handler 链：store 的写入与 UI 读的是同一份状态 */
function storeHandlers() {
  return createTurnHandlers('a1', useCopilot.setState, useCopilot.getState).handlers
}

/** store 里那一行工具 */
function toolRow(toolCallId = 'c1') {
  const row = useCopilot.getState().messages.find((m) => m.role === 'tool' && m.toolCallId === toolCallId)
  if (!row) throw new Error(`store 里没有 tool_call_id=${toolCallId} 的工具行`)
  return row
}

beforeEach(() => {
  vi.clearAllMocks()
  useCopilot.getState().reset()
})

describe('tool_cancelled 帧必须真的分发到 onToolCancelled', () => {
  it('载荷原样到达、origin 回落 pi，且不会落到 onToolResult（那不是失败结果）', async () => {
    const onToolCancelled = vi.fn()
    const h = handlers({ onToolCancelled })

    await consumeAgentStream(
      sseResponse([
        `data: ${JSON.stringify(CANCELLED_FRAME)}\n\n`,
        'data: {"type":"done","session_id":"s-1"}\n\n',
      ]),
      h,
    )

    expect(onToolCancelled).toHaveBeenCalledTimes(1)
    const [event, origin] = onToolCancelled.mock.calls[0] as [Record<string, unknown>, { kind: string }]
    expect(event).toMatchObject(CANCELLED_FRAME)
    expect(origin.kind).toBe('pi')
    expect(h.onToolResult).not.toHaveBeenCalled()
  })

  it('不实现 onToolCancelled 时不炸、流照常收尾（旧调用方兼容）', async () => {
    const outcome = await consumeAgentStream(
      sseResponse([`data: ${JSON.stringify(CANCELLED_FRAME)}\n\n`, 'data: {"type":"done","session_id":"s-1"}\n\n']),
      handlers(),
    )

    expect(outcome.sawDone).toBe(true)
  })
})

describe('取消落到 store：只结算那一行', () => {
  it('被取消的行变 stopped 且补上 toolEndedAt（耗时停止），同轮另一个工具照旧 running', () => {
    const h = storeHandlers()
    // 两次并行调用（律师停的是第一个）
    dispatchAgentEvent(
      { type: 'tool_call', tool_call_id: 'c1', name: 'mcp__fachuan__legal_research' } as AgentStreamEvent,
      h,
    )
    dispatchAgentEvent(
      { type: 'tool_call', tool_call_id: 'c2', name: 'mcp__fachuan__list_cases' } as AgentStreamEvent,
      h,
    )
    // 先让 c1 有个开始时刻（真实链路里由 tool_call 打点，这里直接确认它存在）
    expect(typeof toolRow('c1').toolStartedAt).toBe('number')

    dispatchAgentEvent(CANCELLED_FRAME as unknown as AgentStreamEvent, h)

    expect(toolRow('c1').toolState).toBe('stopped')
    expect(typeof toolRow('c1').toolEndedAt).toBe('number')
    expect(toolRow('c2').toolState).toBe('running')
    expect(toolRow('c2').toolEndedAt).toBeUndefined()
  })

  it('取消帧早于 tool_call 到达（不同的总线）：什么都不写，也不炸', () => {
    const h = storeHandlers()

    dispatchAgentEvent(CANCELLED_FRAME as unknown as AgentStreamEvent, h)

    expect(useCopilot.getState().messages).toEqual([])
  })
})

describe('tool_call.status 决定行是 running 还是 paused', () => {
  it("status: 'paused' → 行是 paused（等外部资源），不是 running", () => {
    const h = storeHandlers()

    dispatchAgentEvent(
      {
        type: 'tool_call',
        tool_call_id: 'c1',
        name: 'mcp__fachuan__approve_contract',
        status: 'paused',
      } as AgentStreamEvent,
      h,
    )

    expect(toolRow('c1').toolState).toBe('paused')
  })

  it("status 缺省 / 空串 / 'running' → 仍按 running 起（缺省口径不变）", () => {
    const h = storeHandlers()

    dispatchAgentEvent({ type: 'tool_call', tool_call_id: 'c1', name: 'a' } as AgentStreamEvent, h)
    dispatchAgentEvent({ type: 'tool_call', tool_call_id: 'c2', name: 'b', status: '' } as AgentStreamEvent, h)
    dispatchAgentEvent({ type: 'tool_call', tool_call_id: 'c3', name: 'c', status: 'running' } as AgentStreamEvent, h)

    expect(toolRow('c1').toolState).toBe('running')
    expect(toolRow('c2').toolState).toBe('running')
    expect(toolRow('c3').toolState).toBe('running')
  })
})
