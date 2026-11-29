/**
 * 流的**收尾账**：帧序号（`id:` → `lastEventId`）、error code、done 上的落库主键。
 *
 * 这三样都是「流读完之后才知道」的事实，store 靠它们决定收尾怎么做：
 * - `lastEventId` → 断线重连的游标（回放从哪之后补）；
 * - `errorCodes` → 幂等键命中（`duplicate_message`）要**另走**收尾路径，不能当断流；
 * - `done.message_id` → 实时气泡的 `serverId`（评分/续写不必等刷新）。
 *
 * 它们必须由**流层**统计而不是 handler：handler 只看到单帧，判不出「这一整条流
 * 有没有等到 done / 有没有发生去重」。
 */

import { describe, expect, it, vi } from 'vitest'

import { consumeAgentStream } from './streaming'
import type { StreamHandlers } from './streaming'

const encoder = new TextEncoder()

/** 把若干 SSE 帧拼成一个一次性 Response（服务端就是这么发的） */
function sseResponse(frames: string[]): Response {
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const frame of frames) controller.enqueue(encoder.encode(frame))
      controller.close()
    },
  })
  return new Response(body)
}

/** 最小 handlers：只实现被断言的那几个，其余给空实现 */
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

describe('lastEventId：SSE id 行就是断线重连的游标', () => {
  it('取见过的最大序号（控制帧带 id，delta 不带）', async () => {
    const outcome = await consumeAgentStream(
      sseResponse([
        'id: 3\ndata: {"type":"meta","session_id":"s-1"}\n\n',
        'data: {"type":"delta","content":"半"}\n\n',
        'id: 4\ndata: {"type":"approval_request","approval_id":"a-1","tool_name":"x"}\n\n',
      ]),
      handlers(),
    )
    expect(outcome.lastEventId).toBe(4)
  })

  it('一条 id 都没有 → 0（旧后端 / Redis 未启用：调用方据此不回放）', async () => {
    const outcome = await consumeAgentStream(
      sseResponse(['data: {"type":"delta","content":"答"}\n\n', 'data: {"type":"done","session_id":"s-1"}\n\n']),
      handlers(),
    )
    expect(outcome.lastEventId).toBe(0)
  })

  it('乱序到达时仍取最大（不能盲目用最后一条）', async () => {
    const outcome = await consumeAgentStream(
      sseResponse(['id: 9\ndata: {"type":"compaction","phase":"end"}\n\n', 'id: 5\ndata: {"type":"compaction","phase":"start"}\n\n']),
      handlers(),
    )
    expect(outcome.lastEventId).toBe(9)
  })
})

describe('errorCodes：哪些 code 出现过（幂等键命中靠它分辨）', () => {
  it('收集 error 帧的 code 并去重', async () => {
    const outcome = await consumeAgentStream(
      sseResponse([
        'data: {"type":"error","message":"额度用尽","code":"quota_exhausted"}\n\n',
        'data: {"type":"error","message":"额度用尽","code":"quota_exhausted"}\n\n',
      ]),
      handlers(),
    )
    expect(outcome.errorCodes).toEqual(['quota_exhausted'])
  })

  it('duplicate_message 也在这里（后端因幂等键去重时只发一条 error、不发 done）', async () => {
    const outcome = await consumeAgentStream(
      sseResponse([
        'data: {"type":"error","message":"这条消息已经提交过了，不会重复执行","code":"duplicate_message","scope":"request"}\n\n',
      ]),
      handlers(),
    )
    expect(outcome.errorCodes).toEqual(['duplicate_message'])
    expect(outcome.sawDone).toBe(false)
  })

  it('没有 code 的 error 帧不塞空串（旧后端只给 message）', async () => {
    const outcome = await consumeAgentStream(
      sseResponse(['data: {"type":"error","message":"服务端拒绝"}\n\n']),
      handlers(),
    )
    expect(outcome.errorCodes).toEqual([])
  })
})

describe('done.message_id → onDoneMessageId', () => {
  it('带合法主键时回调（origin 跟着帧走，多答不会填错栏）', async () => {
    const onDoneMessageId = vi.fn()
    await consumeAgentStream(
      sseResponse(['data: {"type":"done","session_id":"s-1","agent":"dsh","message_id":42}\n\n']),
      handlers({ onDoneMessageId }),
    )
    expect(onDoneMessageId).toHaveBeenCalledWith(42, { kind: 'dsh', runId: '' })
  })

  it('缺 message_id（旧后端）不回调：拿不到主键就不该写 serverId', async () => {
    const onDoneMessageId = vi.fn()
    await consumeAgentStream(
      sseResponse(['data: {"type":"done","session_id":"s-1"}\n\n']),
      handlers({ onDoneMessageId }),
    )
    expect(onDoneMessageId).not.toHaveBeenCalled()
  })

  it('非法主键（0 / 负数）不回调', async () => {
    const onDoneMessageId = vi.fn()
    await consumeAgentStream(
      sseResponse([
        'data: {"type":"done","session_id":"s-1","message_id":0}\n\n',
        'data: {"type":"done","session_id":"s-1","message_id":-1}\n\n',
      ]),
      handlers({ onDoneMessageId }),
    )
    expect(onDoneMessageId).not.toHaveBeenCalled()
  })

  it('回归：done 的收尾账语义不变（无 agent = 会话级 done；带 agent = 该栏 done）', async () => {
    const outcome = await consumeAgentStream(
      sseResponse([
        'data: {"type":"done","session_id":"s-1","agent":"pi","message_id":7}\n\n',
        'data: {"type":"done","session_id":"s-1","message_id":8}\n\n',
      ]),
      handlers(),
    )
    expect(outcome.sawDone).toBe(true)
    expect(outcome.doneKinds).toEqual(['pi'])
    expect(outcome.sessionLevelDone).toBe(true)
  })
})

/**
 * `done.finish_reason`：这一轮怎么结束的（**轮级**结论）。
 *
 * `sawDone` 只回答「有没有收到收尾信号」，答不了「跑成没有」：一栏可以先跑出半段、
 * 出错、再发 done。所以它必须单独记账，并交给 handler（分栏账）与收尾判定
 * （domain/stream-guard）——否则这个契约字段前端一个字都不消费。
 */
describe('finish_reason：轮级结论 + 出过 error 的栏', () => {
  it('done 上的 finish_reason 记进收尾账（去重）并交给 onDone', async () => {
    const onDone = vi.fn()
    const outcome = await consumeAgentStream(
      sseResponse([
        'data: {"type":"done","session_id":"s-1","agent":"pi","finish_reason":"degraded"}\n\n',
        'data: {"type":"done","session_id":"s-1","agent":"dsh","finish_reason":"degraded"}\n\n',
      ]),
      handlers({ onDone }),
    )
    expect(outcome.finishReasons).toEqual(['degraded'])
    // 后端把轮级结论盖在每一栏的 done 上：handler 收到的也是同一个值
    expect(onDone).toHaveBeenCalledWith(undefined, { kind: 'pi', runId: '' }, 'degraded')
    expect(onDone).toHaveBeenCalledWith(undefined, { kind: 'dsh', runId: '' }, 'degraded')
  })

  it('旧后端不带这个字段：缺省按 ok（不能因此把每一轮都记成「没跑成」）', async () => {
    const outcome = await consumeAgentStream(
      sseResponse(['data: {"type":"done","session_id":"s-1","agent":"pi"}\n\n']),
      handlers(),
    )
    expect(outcome.finishReasons).toEqual(['ok'])
  })

  it('error 帧按帧里的 agent 归栏（「哪一栏没跑成」的唯一归属）', async () => {
    const outcome = await consumeAgentStream(
      sseResponse([
        'data: {"type":"error","message":"次答炸了","agent":"dsh"}\n\n',
        'data: {"type":"error","message":"次答又炸了","agent":"dsh"}\n\n',
        // 没有 agent 的 error 帧不塞空串：归不到栏就是整轮（见 classifyStreamEnd）
        'data: {"type":"error","message":"服务端拒绝"}\n\n',
      ]),
      handlers(),
    )
    expect(outcome.errorKinds).toEqual(['dsh'])
  })
})
