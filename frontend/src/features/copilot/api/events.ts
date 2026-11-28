/**
 * 断线重连的事件回放（`GET agent/sessions/{id}/events/replay`）。
 *
 * 从 `api.ts` 拆出（那里已到软红线，且这属于「上行应答/补帧」一族，与会话 CRUD
 * 不是同一件事）。`api.ts` 仍 re-export 本文件的符号。
 *
 * 后端只把**控制帧**写进 Redis Stream（token 级增量不入库——那会把内存撑爆），
 * 所以这里拿回来的是审批请求 / 反问 / 引用 / 水位 / done 这一族；正文靠
 * `done.message_id` 与历史恢复补，不靠回放。
 */

import { api } from '@/lib/api'

import type { AgentStreamEvent } from '../types'

/**
 * 取 `last_event_id` **之后**的事件（后端 `XRANGE min=(seq` 排他：只回严格更大的帧，
 * 所以已经见过的那一帧不会被再发一遍）。
 *
 * 失败语义（后端已定，调用方按「没东西可补」处理）：
 * - Redis 未启用 / Stream 已过期（TTL 5 分钟）→ 空数组；
 * - 会话不属于当前用户 / 不存在 → 404（不泄露会话是否存在）；
 * - 未登录 → 401（由 ky 的刷新钩子先行处理）。
 */
export function fetchReplayEvents(sessionId: string, lastEventId: number): Promise<AgentStreamEvent[]> {
  return api
    .get(`agent/sessions/${sessionId}/events/replay`, { searchParams: { last_event_id: lastEventId } })
    .json<AgentStreamEvent[]>()
}
