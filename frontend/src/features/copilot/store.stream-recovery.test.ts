/**
 * 三件「发了消息之后才看出问题」的事，从帧一直验到 store：
 *
 * 1. **幂等键**（C4）：每次用户操作一个键、随请求体下发；后端因同键去重时回
 *    `duplicate_message`——那不是失败、也不是断流，要提示 + 收尾 + 拉一次历史；
 * 2. **`done.message_id` 回填**（C3）：本轮回答在**刷新前**就有落库主键，
 *    点赞/续写不再灰着；
 * 3. **断线自愈**（C6）：`sawDone=false` 时先用 `id:` 游标回放控制帧、再按历史
 *    对账；回放 401/404/空全部降级，绝不抛、绝不卡流。
 *
 * 为什么必须走 `send()` 全链路而不是只测单个函数：这三条的失败都发生在「若干
 * 模块的接缝」上（帧 → 收尾账 → 收尾路径 → store 状态），单测任一模块都绿。
 */

import { beforeEach, describe, expect, it, vi } from 'vitest'

import * as copilotApi from './api'
import { classifyError, ratableMessageId } from './domain'
import { useCopilot } from './store'
import type { AgentSession } from './types'

vi.mock('./api', () => ({
  createSession: vi.fn(),
  fetchHistory: vi.fn(),
  fetchReplayEvents: vi.fn(),
  openMessageStream: vi.fn(),
  decideApproval: vi.fn(),
  listSessions: vi.fn(),
  deleteSession: vi.fn(),
  steerSession: vi.fn(),
  clearSessionQueue: vi.fn(),
  submitAgentTask: vi.fn(),
  fetchPendingApprovals: vi.fn(),
  uploadAttachment: vi.fn(),
  fetchSessionStats: vi.fn(),
  compactSession: vi.fn(),
}))

const encoder = new TextEncoder()

/** 把一组 SSE 帧包成真实 Response（body 为 ReadableStream） */
function sseResponse(frames: string[]): Response {
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const frame of frames) controller.enqueue(encoder.encode(frame))
      controller.close()
    },
  })
  return new Response(body, { status: 200 })
}

/**
 * 先是正常帧，随后 `read()` **reject**（不是 EOF）——真机上断网的形状。
 *
 * `pull` 的第一拍把帧放进队列（第二拍之前不会被调用，默认 HWM=1），消费者读走
 * 那一拍之后 `controller.error()` 才把错误排进去，于是帧全都分发了、读取才抛。
 */
function responseRejectingMidStream(frames: string[]): Response {
  let sent = false
  const body = new ReadableStream<Uint8Array>({
    pull(controller) {
      if (!sent) {
        sent = true
        for (const frame of frames) controller.enqueue(encoder.encode(frame))
        return
      }
      controller.error(new TypeError('network error'))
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

/** 服务端落库的一轮（历史对账拿回来的就是它） */
const storedTurn = [
  { message_id: 11, role: 'user' as const, content: 'x', tool_name: '', created_at: '', metadata: {} },
  {
    message_id: 12,
    role: 'assistant' as const,
    content: '服务端落库的完整回答',
    tool_name: '',
    created_at: '',
    metadata: {},
  },
]

beforeEach(() => {
  vi.clearAllMocks()
  // 实现也要清：`clearAllMocks` 只清调用记录，不清 mockResolvedValue
  vi.mocked(copilotApi.fetchHistory).mockReset()
  vi.mocked(copilotApi.fetchReplayEvents).mockReset()
  vi.mocked(copilotApi.openMessageStream).mockReset()
  useCopilot.getState().reset()
})

describe('幂等键：一次用户操作一个，随请求体下发', () => {
  it('两次发送用两个不同的键（同键会被后端判成重复提交，第二句话直接不执行）', async () => {
    vi.mocked(copilotApi.createSession).mockResolvedValue(session)
    vi.mocked(copilotApi.openMessageStream).mockResolvedValue(
      sseResponse(['data: {"type":"done","session_id":"s-1"}\n\n']),
    )

    await useCopilot.getState().send('第一句')
    await useCopilot.getState().send('第二句')

    const keys = vi.mocked(copilotApi.openMessageStream).mock.calls.map((call) => call[4])
    expect(keys).toHaveLength(2)
    expect(keys[0]).toBeTruthy()
    expect(keys[1]).toBeTruthy()
    expect(keys[1]).not.toBe(keys[0])
  })
})

describe('done.message_id 回填：刷新前就能评分/续写', () => {
  it('done 带 message_id → 该栏气泡拿到 serverId，ratableMessageId 立即可用', async () => {
    vi.mocked(copilotApi.createSession).mockResolvedValue(session)
    vi.mocked(copilotApi.openMessageStream).mockResolvedValue(
      sseResponse([
        'data: {"type":"delta","content":"答","agent":"pi"}\n\n',
        'data: {"type":"done","session_id":"s-1","agent":"pi","message_id":4242}\n\n',
      ]),
    )

    await useCopilot.getState().send('x')

    const assistant = useCopilot.getState().messages.find((m) => m.role === 'assistant')!
    expect(assistant.serverId).toBe(4242)
    // 用户看到的变化：点赞/续写按钮不再是灰的（判据就是 ratableMessageId）
    expect(ratableMessageId(assistant)).toBe(4242)
  })

  it('done 不带 message_id（旧后端）：不写 serverId，仍按「未落库」处理', async () => {
    vi.mocked(copilotApi.createSession).mockResolvedValue(session)
    vi.mocked(copilotApi.openMessageStream).mockResolvedValue(
      sseResponse(['data: {"type":"delta","content":"答"}\n\n', 'data: {"type":"done","session_id":"s-1"}\n\n']),
    )

    await useCopilot.getState().send('x')

    const assistant = useCopilot.getState().messages.find((m) => m.role === 'assistant')!
    expect(assistant.serverId).toBeUndefined()
    expect(ratableMessageId(assistant)).toBeNull()
  })
})

describe('duplicate_message：不是失败，也不是断流', () => {
  it('提示 + 收尾 + 拉一次历史；不标截断、不回放', async () => {
    vi.mocked(copilotApi.createSession).mockResolvedValue(session)
    const fetchHistory = vi.mocked(copilotApi.fetchHistory).mockResolvedValue(storedTurn)
    const fetchReplayEvents = vi.mocked(copilotApi.fetchReplayEvents).mockResolvedValue([])
    vi.mocked(copilotApi.openMessageStream).mockResolvedValue(
      // 后端因幂等键命中去重：只回一条 error（带 code），既不建轮也不发 done
      sseResponse([
        'id: 5\ndata: {"type":"error","message":"这条消息已经提交过了，不会重复执行","code":"duplicate_message","scope":"request"}\n\n',
      ]),
    )

    await useCopilot.getState().send('x')

    // ① 提示：分类到 duplicate_message（信息档、不给「重试」按钮）
    const lastError = useCopilot.getState().lastError!
    expect(lastError).toContain('已经提交过了')
    const classified = classifyError(lastError)!
    expect(classified.code).toBe('duplicate_message')
    expect(classified.severity).toBe('info')

    // ② 收尾：本轮不再转圈
    expect(useCopilot.getState().streaming).toBe(false)

    // ③ 对账：拉**一次**历史，转录按服务端结果对齐（不是一排空的「已中断」栏）
    expect(fetchHistory).toHaveBeenCalledTimes(1)
    expect(fetchHistory).toHaveBeenCalledWith('s-1')
    expect(useCopilot.getState().messages.map((m) => m.content)).toEqual(['x', '服务端落库的完整回答'])
    expect(useCopilot.getState().messages.some((m) => m.truncated)).toBe(false)

    // 它不是断线：不走回放（回放会把别的控制帧再演一遍）
    expect(fetchReplayEvents).not.toHaveBeenCalled()
  })
})

describe('断线自愈：先回放补控制帧，再按历史对账', () => {
  it('用最后一条 id 作游标回放，回放帧走现有 handler（审批卡落进 store），随后拉历史', async () => {
    vi.mocked(copilotApi.createSession).mockResolvedValue(session)
    const order: string[] = []
    const fetchReplayEvents = vi.mocked(copilotApi.fetchReplayEvents).mockImplementation(async () => {
      order.push('replay')
      // 断连期间服务端替我们收下的一张审批卡：不回放就永远看不到它
      return [{ type: 'approval_request', approval_id: 'a-9', tool_name: 'delete_file', message: '要删一张表' }]
    })
    const fetchHistory = vi.mocked(copilotApi.fetchHistory).mockImplementation(async () => {
      order.push('history')
      return storedTurn
    })
    vi.mocked(copilotApi.openMessageStream).mockResolvedValue(
      sseResponse([
        'id: 11\ndata: {"type":"meta","session_id":"s-1"}\n\n',
        'id: 12\ndata: {"type":"delta","content":"半截"}\n\n',
        // 没有 done：连接在收尾前被掐断（反代超时 / 服务重启）
      ]),
    )

    await useCopilot.getState().send('x')

    // 游标 = 见过的最大 id（后端 XRANGE 排他：只补它之后的）
    expect(fetchReplayEvents).toHaveBeenCalledWith('s-1', 12)
    // 顺序有硬约束：先补控制帧、再对账（反了等于把刚补上的卡冲掉）
    expect(order).toEqual(['replay', 'history'])
    expect(fetchHistory).toHaveBeenCalledWith('s-1')
    // 回放帧确实走的是现有分派（审批卡进 store），不是另写一份
    expect(useCopilot.getState().approvals.map((a) => a.approvalId)).toEqual(['a-9'])
    // 正文按服务端对齐
    expect(useCopilot.getState().messages.map((m) => m.content)).toEqual(['x', '服务端落库的完整回答'])
    // 提示说的是「可能还在服务端继续」，而不是「请重试」
    expect(useCopilot.getState().lastError).toBe(
      '与本轮的连接提前结束，本轮可能仍在服务端继续，结果稍后自动出现',
    )
    expect(useCopilot.getState().streaming).toBe(false)
  })

  it('回放失败（404 / 网络）：全程降级，不抛、不卡流，仍按历史对账', async () => {
    vi.mocked(copilotApi.createSession).mockResolvedValue(session)
    vi.mocked(copilotApi.fetchReplayEvents).mockRejectedValue(new Error('404 会话不存在'))
    const fetchHistory = vi.mocked(copilotApi.fetchHistory).mockResolvedValue(storedTurn)
    vi.mocked(copilotApi.openMessageStream).mockResolvedValue(
      sseResponse(['id: 7\ndata: {"type":"delta","content":"半截"}\n\n']),
    )

    await expect(useCopilot.getState().send('x')).resolves.toBeUndefined()

    expect(fetchHistory).toHaveBeenCalledWith('s-1')
    expect(useCopilot.getState().messages.map((m) => m.content)).toEqual(['x', '服务端落库的完整回答'])
    expect(useCopilot.getState().streaming).toBe(false)
  })

  it('回放返回空数组（Redis 未启用）：照样走到历史对账', async () => {
    vi.mocked(copilotApi.createSession).mockResolvedValue(session)
    vi.mocked(copilotApi.fetchReplayEvents).mockResolvedValue([])
    const fetchHistory = vi.mocked(copilotApi.fetchHistory).mockResolvedValue(storedTurn)
    vi.mocked(copilotApi.openMessageStream).mockResolvedValue(
      sseResponse(['id: 7\ndata: {"type":"delta","content":"半截"}\n\n']),
    )

    await useCopilot.getState().send('x')

    expect(fetchHistory).toHaveBeenCalledTimes(1)
    expect(useCopilot.getState().messages[1]?.content).toBe('服务端落库的完整回答')
  })

  it('没有 id 的流（旧后端）不回放：游标 0 表示「从头」，会补发上一轮的 done', async () => {
    vi.mocked(copilotApi.createSession).mockResolvedValue(session)
    const fetchReplayEvents = vi.mocked(copilotApi.fetchReplayEvents).mockResolvedValue([])
    vi.mocked(copilotApi.fetchHistory).mockResolvedValue(storedTurn)
    vi.mocked(copilotApi.openMessageStream).mockResolvedValue(
      sseResponse(['data: {"type":"delta","content":"半截"}\n\n']),
    )

    await useCopilot.getState().send('x')

    expect(fetchReplayEvents).not.toHaveBeenCalled()
  })

  it('服务端还没落库本轮回答（长工具中途被掐）：不整段替换，保留本地正文 + 截断标记', async () => {
    vi.mocked(copilotApi.createSession).mockResolvedValue(session)
    vi.mocked(copilotApi.fetchReplayEvents).mockResolvedValue([])
    // 历史里**只有提问**：断线那一刻本轮还在服务端跑，助手行还没落库。
    // 无脑 `refreshHistory()` 会把已经流出的半截正文连截断标记一起冲掉。
    const fetchHistory = vi.mocked(copilotApi.fetchHistory).mockResolvedValue([storedTurn[0]!])
    vi.mocked(copilotApi.openMessageStream).mockResolvedValue(
      sseResponse(['id: 9\ndata: {"type":"delta","content":"已经流出的半截"}\n\n']),
    )

    await useCopilot.getState().send('x')

    // 只拉了一次（判据那一次）；没有覆盖就不替换，所以不会走第二次 `refreshHistory`
    expect(fetchHistory).toHaveBeenCalledTimes(1)
    const messages = useCopilot.getState().messages
    expect(messages.map((m) => m.content)).toEqual(['x', '已经流出的半截'])
    expect(messages.at(-1)?.truncated).toBe(true)
  })

  it('用户主动停止：不回放、不对账——屏幕上已经流出的正文必须留着', async () => {
    vi.mocked(copilotApi.createSession).mockResolvedValue(session)
    const fetchReplayEvents = vi.mocked(copilotApi.fetchReplayEvents).mockResolvedValue([])
    const fetchHistory = vi.mocked(copilotApi.fetchHistory).mockResolvedValue(storedTurn)
    // 反代掐断时 `reader.read()` 是**正常返回 done** 的（不抛）：所以「停止」也可能
    // 以 EOF 收场，收尾路径必须靠 `signal.aborted` 分辨，不能只看 sawDone
    vi.mocked(copilotApi.openMessageStream).mockImplementation(async (_s, _m, signal) => {
      let ctrl!: ReadableStreamDefaultController<Uint8Array>
      const finish = () => {
        try {
          ctrl.close()
        } catch {
          /* 已经关了 */
        }
      }
      const body = new ReadableStream<Uint8Array>({
        start(c) {
          ctrl = c
          c.enqueue(encoder.encode('id: 21\ndata: {"type":"delta","content":"半"}\n\n'))
          signal.addEventListener('abort', finish)
        },
      })
      return new Response(body, { status: 200 })
    })

    const sending = useCopilot.getState().send('x')
    await vi.waitFor(() => expect(useCopilot.getState().streaming).toBe(true))
    useCopilot.getState().stop()
    await sending

    expect(fetchReplayEvents).not.toHaveBeenCalled()
    expect(fetchHistory).not.toHaveBeenCalled()
    const assistant = useCopilot.getState().messages.find((m) => m.role === 'assistant')!
    expect(assistant.content).toBe('半')
    expect(assistant.truncated).toBe(true)
    expect(useCopilot.getState().streaming).toBe(false)
    // 自己按的停止不是错误，不弹提示
    expect(useCopilot.getState().lastError).toBeNull()
  })
})

/**
 * 浏览器里的**真断线**：连接被掐断时 `reader.read()` 是 reject
 * （`TypeError: network error`），不是 EOF 的 `done: true`。
 *
 * 这一条走的是 `store/turn-send.ts` 的 `catch` 分支，而不是上面的 EOF 收尾。它曾经
 * 完全绕过断线自愈：`outcome` 为 null → 回放/对账全跳过，还先 `switchSession(同一个
 * id)`（先清空再灌历史）——长工具中途断线时，屏幕上已经流出的正文连同 `truncated`
 * 一起消失；提示却劝「重试」，而重发带的是新幂等键（后端真的多跑一轮）。
 */
describe('断线自愈：read() 直接 reject（浏览器里的真断线）', () => {
  it('保住本地正文 + 标截断 + 工具行 stopped + 走保守对账 + 文案不劝重发', async () => {
    vi.mocked(copilotApi.createSession).mockResolvedValue(session)
    // 服务端**还没**落库本轮助手行（长工具调用中途被掐）：历史里只有提问
    const fetchHistory = vi.mocked(copilotApi.fetchHistory).mockResolvedValue([storedTurn[0]!])
    vi.mocked(copilotApi.fetchReplayEvents).mockResolvedValue([])
    vi.mocked(copilotApi.openMessageStream).mockResolvedValue(
      responseRejectingMidStream([
        'id: 21\ndata: {"type":"tool_call","tool_call_id":"c1","name":"get_case","arguments":{}}\n\n',
        'id: 22\ndata: {"type":"delta","content":"已经流出的半截","agent":"pi"}\n\n',
      ]),
    )

    await useCopilot.getState().send('x')

    const messages = useCopilot.getState().messages
    const assistant = messages.find((m) => m.role === 'assistant')!
    // ① 本地已流出的正文仍在（没有被历史整段替换掉）
    expect(assistant.content).toBe('已经流出的半截')
    // ② 标了截断，且不再转圈
    expect(assistant.truncated).toBe(true)
    expect(assistant.streaming).toBe(false)
    // ③ 本轮的工具行结算成 stopped（`tool_result` 不会再来）
    expect(messages.find((m) => m.role === 'tool')?.toolState).toBe('stopped')
    // ⑤ 保守对账确实跑了：只拉**一次**历史（覆盖不上就不替换，也不会走第二次）
    expect(fetchHistory).toHaveBeenCalledTimes(1)
    expect(fetchHistory).toHaveBeenCalledWith('s-1')
    // ④ 文案不撒谎：不劝「原样再发」（重发 = 新幂等键 = 后端真的多跑一轮），
    //    也不谎称「已生成的部分回答仍在会话里」这种没兑现的话
    const lastError = useCopilot.getState().lastError!
    expect(lastError).toBe('连接中断，已保留当前内容')
    const { hint } = classifyError(lastError)!
    expect(hint).not.toContain('原样再发')
    expect(hint).not.toContain('部分回答仍在会话里')
    expect(useCopilot.getState().streaming).toBe(false)
  })
})
