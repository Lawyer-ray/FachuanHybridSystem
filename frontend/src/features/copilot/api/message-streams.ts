/**
 * 两条 **SSE 流入口**：发消息与重生成/续写。
 *
 * 从 `api.ts` 拆出（那里已到软红线）。两个端点落在**同一个**文件里（拆出时没有
 * 再拆开）的理由：它们必须**同形**——同一份流消费链路（`streaming.consumeAgentStream`
 * + `turn-handlers`）吃它们的返回值，形状一旦分家（比如一边改成先 `.json()`），
 * 消费侧就得为两条路径各写一份。`api.ts` 仍 re-export 这两个符号，import 路径不变。
 */

import { api } from '@/lib/api'

import type { AgentSpec } from '../types'

/**
 * 重生成 / 续写（`POST /agent/sessions/{id}/regenerate`，返回未消费的 SSE Response）。
 *
 * 与 {@link openMessageStream} 同形，所以复用同一条流消费链路；区别只在语义：
 * **不新落用户消息**（复用原提问）、轮次号不增、开流前服务端把这一轮同栏的旧回答
 * 标成 `metadata.superseded`（列表接口据此隐藏，行不删）。
 *
 * `from_message_id` 传的是**被操作那条消息的库主键**（`parseMessageId` 的结果）。
 */
export function openRegenerateStream(
  sessionId: string,
  body: {
    from_message_id: number
    mode: 'regenerate' | 'continue'
    agents?: string[]
    /** 「打回重写」带上的该栏未通过评审意见（仅 regenerate 生效） */
    review_feedback?: string
  },
  signal?: AbortSignal,
): Promise<Response> {
  return api.post(`agent/sessions/${sessionId}/regenerate`, { json: body, signal })
}

/**
 * 发消息并返回未消费的 SSE Response（body 是 ReadableStream）。
 * ky 的 ResponsePromise 本身就是 Promise<Response>，await 即得原生 Response
 * （body 未消费，交给 store 读流）；非 2xx 会抛 HTTPError（SSE 端点恒 200，
 * 鉴权 401 由 ky 的 401 刷新钩子先行处理）。
 * `signal` 用于「停止生成」：中断即客户端断开，服务端会把已流出的
 * 部分回答落库（metadata.truncated），前端随后重拉历史即可对齐。
 *
 * `agents`：本轮跑哪几个 agent、各用哪个模型（顺序 = 栏的左右顺序）。契约见
 * 后端 `MessageIn.agents: list[AgentSpecIn | str] | None`——两种形状都收（老前端
 * 发纯字符串），前端**统一发对象** `{kind, model?}`：只留一种写法，`model` 缺省
 * 即平台默认，与发纯字符串等价。
 *
 * 下发规则（**空数组一律不发**）：
 * - 0 个：不传字段，后端用会话自己的 `agent_kind` 单跑——后端契约默认值
 *   （`None` → 单栏）就是它，多传一个空数组只会让「默认」出现两个真相；
 * - 1 个：只发 `agents`（单跑指定后端）；
 * - 2~4 个：多答，事件靠 `agent` 字段分流到各自的栏。
 *
 * **不发 `dual`**：那是个布尔，只能表达「两个」。后端保留它只为兼容老客户端；
 * 新前端只用 `agents`，避免「dual=true 同时 agents=[a,b,c]」这种需要猜优先级的
 * 请求（虽然后端口径是「显式 > 隐式」，但前端不该依赖两条路径的一致性）。
 *
 * 上限 `MAX_ANSWERS = 4` 由 store 在调用前截断（见 store/turn.ts），后端超限
 * 直接回一条 `error` 事件（不静默截断），所以前端必须先截——用户敲回车之后
 * 才被告知「选多了」是很差的体验。
 *
 * `idempotencyKey`：本次**用户操作**的幂等键（生成与复用规则见 `idempotency.ts`）。
 * 后端按 `(会话, role, 键)` 去重：同键第二次到达时不建轮、不跑后端，只回一条
 * `duplicate_message`。空串**不发**该字段——那是「不去重」（老客户端行为），
 * 与后端归一化非法值后的口径一致，同一件事只留一种表示法。
 */
export function openMessageStream(
  sessionId: string,
  message: string,
  signal: AbortSignal,
  agents: AgentSpec[] = [],
  idempotencyKey = '',
): Promise<Response> {
  const json = {
    message,
    ...(agents.length > 0 ? { agents } : {}),
    ...(idempotencyKey ? { idempotency_key: idempotencyKey } : {}),
  }
  return api.post(`agent/sessions/${sessionId}/messages`, { json, signal })
}
