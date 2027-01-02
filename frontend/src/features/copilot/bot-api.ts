/**
 * Bot API 客户端（存下来的「agent + 模型 + 范围 + 审批档位」）。
 *
 * 端点前缀 `agent/bots`：GET / POST 打在集合上，PATCH / DELETE 打在单条上。
 * 四个动词都直接回形状（DELETE 回 `{ ok: true }`），没有 `api.ts` 那种「先写后
 * 再拉一遍」的二次请求——服务端已经把 `scope_title` 注水好了。
 *
 * `fetchBots` 不带任何参数：契约里没有过滤/分页，Bot 是「一个人手上的几份预设」，
 * 量级本来就小，按范围过滤是界面上的事。
 *
 * 域类型住在 `bot-types.ts`（与 `memory-types.ts` / `skill-types.ts` 同构），
 * `types.ts` 统一 re-export，消费方从 `../types` 引。
 */

import { api } from '@/lib/api'

import type { BotIn, BotOut, ScopeOptionOut } from './bot-types'

export function fetchBots(): Promise<BotOut[]> {
  return api.get('agent/bots').json<BotOut[]>()
}

export function fetchBotScopeOptions(origin: 'case' | 'contract', q = ''): Promise<ScopeOptionOut[]> {
  return api.get('agent/bots/scope-options', { searchParams: { origin, q } }).json<ScopeOptionOut[]>()
}

export function createBot(input: BotIn): Promise<BotOut> {
  return api.post('agent/bots', { json: input }).json<BotOut>()
}

/**
 * 局部更新：只发传进来的字段（PATCH 语义，不是整体替换）。
 *
 * 想「清空某个可选字段」不靠这里——传空串/空数组是「明确设成空」，与省略
 * （保持原值）是两件事，别把二者混成一种写法。
 */
export function updateBot(botId: string, patch: Partial<BotIn>): Promise<BotOut> {
  return api.patch(`agent/bots/${botId}`, { json: patch }).json<BotOut>()
}

/** 删除（回执 `{ ok: true }`，与 `forgetMemory` 同形） */
export function deleteBot(botId: string): Promise<{ ok: boolean }> {
  return api.delete(`agent/bots/${botId}`).json<{ ok: boolean }>()
}
