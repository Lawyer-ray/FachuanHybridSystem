/**
 * copilot bot-api 单测（node 环境）。
 *
 * 只断言「请求怎么构造」：路径、动词、请求体字段名。Bot 的请求体是 snake_case
 * 原样透传（`BotIn` 就按后端字段名定义），所以这里同时守住「别在客户端偷偷改名」
 * 与「可选字段省略时不要补 null / 空数组」（PATCH 时补默认值等于清掉服务端的值）。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'

const { get, post, patch, del } = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  patch: vi.fn(),
  del: vi.fn(),
}))

vi.mock('@/lib/api', () => ({ api: { get, post, patch, delete: del } }))

import { createBot, deleteBot, fetchBots, updateBot } from './bot-api'

const reply = <T,>(value: T) => ({ json: () => Promise.resolve(value) })

const BOT = {
  bot_id: 'bot-1',
  name: '阅卷助手',
  agent_kind: 'pi',
  model: 'claude-sonnet-4',
  scope_origin: 'case' as const,
  scope_ref_id: 812,
  scope_title: '张三诉李四',
  approval_tier: 'ask_risky' as const,
  skills: ['builtin:web-research'],
  instructions: '先读起诉状，再列证据目录',
  is_builtin: false,
  created_at: '2026-12-01T09:00:00Z',
}

beforeEach(() => {
  vi.clearAllMocks()
})

describe('fetchBots', () => {
  it('GET agent/bots（不带参数：契约里没有过滤/分页）', async () => {
    get.mockReturnValue(reply([BOT]))
    await expect(fetchBots()).resolves.toEqual([BOT])
    expect(get).toHaveBeenCalledWith('agent/bots')
  })
})

describe('createBot', () => {
  it('POST agent/bots，请求体 snake_case 原样透传', async () => {
    post.mockReturnValue(reply(BOT))
    await expect(
      createBot({
        name: '阅卷助手',
        agent_kind: 'pi',
        model: 'claude-sonnet-4',
        scope_origin: 'case',
        scope_ref_id: 812,
        approval_tier: 'ask_risky',
        skills: ['builtin:web-research'],
        instructions: '先读起诉状，再列证据目录',
      }),
    ).resolves.toEqual(BOT)
    expect(post).toHaveBeenCalledWith('agent/bots', {
      json: {
        name: '阅卷助手',
        agent_kind: 'pi',
        model: 'claude-sonnet-4',
        scope_origin: 'case',
        scope_ref_id: 812,
        approval_tier: 'ask_risky',
        skills: ['builtin:web-research'],
        instructions: '先读起诉状，再列证据目录',
      },
    })
  })

  it('可选字段省略时请求体里不出现（不补 null / 空数组）', async () => {
    post.mockReturnValue(reply({ ...BOT, scope_origin: 'global', scope_ref_id: null }))
    await createBot({ name: '全局小助手', agent_kind: 'dsh', scope_origin: 'global', approval_tier: 'observe_only' })
    expect(post).toHaveBeenCalledWith('agent/bots', {
      json: { name: '全局小助手', agent_kind: 'dsh', scope_origin: 'global', approval_tier: 'observe_only' },
    })
  })
})

describe('updateBot', () => {
  it('PATCH agent/bots/:id，只发改动字段', async () => {
    patch.mockReturnValue(reply(BOT))
    await expect(updateBot('bot-1', { name: '改个名' })).resolves.toEqual(BOT)
    expect(patch).toHaveBeenCalledWith('agent/bots/bot-1', { json: { name: '改个名' } })
  })

  it('档位与范围可单独改（未传字段不出现）', async () => {
    patch.mockReturnValue(reply(BOT))
    await updateBot('bot-1', { approval_tier: 'ask_all', scope_origin: 'contract', scope_ref_id: 448 })
    expect(patch).toHaveBeenCalledWith('agent/bots/bot-1', {
      json: { approval_tier: 'ask_all', scope_origin: 'contract', scope_ref_id: 448 },
    })
  })
})

describe('deleteBot', () => {
  it('DELETE agent/bots/:id', async () => {
    del.mockReturnValue(reply({ ok: true }))
    await expect(deleteBot('bot-1')).resolves.toEqual({ ok: true })
    expect(del).toHaveBeenCalledWith('agent/bots/bot-1')
  })
})
