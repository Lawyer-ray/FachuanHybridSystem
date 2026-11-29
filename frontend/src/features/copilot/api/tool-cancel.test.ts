/**
 * 单点取消的请求构造（node 环境）。
 *
 * 只断言「请求怎么构造」与「回执怎么收窄」——两处错了都不会报错，只会让界面说错话：
 * - 路径段拼错 → 后端 404，按钮上出现一句读不懂的报错；
 * - 回执里的 `ok` 不认真值 / 少字段时不降级 → 「没取消」被显示成「已取消」，
 *   而律师会以为工具真的停了。
 */

import { beforeEach, describe, expect, it, vi } from 'vitest'

const { post } = vi.hoisted(() => ({ post: vi.fn() }))

vi.mock('@/lib/api', () => ({ api: { post } }))

import { cancelTool, TOOL_CANCEL_TIMEOUT_MS } from './tool-cancel'

const reply = <T,>(value: T) => ({ json: () => Promise.resolve(value) })

beforeEach(() => {
  vi.clearAllMocks()
})

describe('cancelTool', () => {
  it('POST agent/sessions/{id}/tools/{tool_call_id}/cancel，带 3 秒硬超时', async () => {
    post.mockReturnValue(reply({ ok: true, reason: '', tool_call_id: 'c1' }))

    await expect(cancelTool('s-1', 'c1')).resolves.toEqual({ ok: true, reason: '', tool_call_id: 'c1' })
    expect(post).toHaveBeenCalledWith('agent/sessions/s-1/tools/c1/cancel', { timeout: TOOL_CANCEL_TIMEOUT_MS })
    // 3 秒是「按钮最多转多久」的一部分（见 ToolStopButton）：改了这里必须同步那句话
    expect(TOOL_CANCEL_TIMEOUT_MS).toBe(3_000)
  })

  it('ok=false：原因原样透传（要显示给律师的就是后端这句话）', async () => {
    post.mockReturnValue(reply({ ok: false, reason: '这个工具已经结束了', tool_call_id: 'c1' }))

    await expect(cancelTool('s-1', 'c1')).resolves.toEqual({
      ok: false,
      reason: '这个工具已经结束了',
      tool_call_id: 'c1',
    })
  })

  it('回执缺字段：ok 只认真 true，reason 缺省空串（不许把没取消说成已取消）', async () => {
    post.mockReturnValue(reply({}))

    await expect(cancelTool('s-1', 'c1')).resolves.toEqual({ ok: false, reason: '', tool_call_id: 'c1' })
  })

  it('ok 是字符串 "true" 也不算成功（网关异常页可能这么回）', async () => {
    post.mockReturnValue(reply({ ok: 'true', reason: 'x' }))

    await expect(cancelTool('s-1', 'c1')).resolves.toMatchObject({ ok: false })
  })

  it('缺会话或工具标识：不发请求，直接回一句可读原因', async () => {
    await expect(cancelTool('', 'c1')).resolves.toEqual({
      ok: false,
      reason: '缺少会话或工具标识，无法取消',
      tool_call_id: 'c1',
    })
    await expect(cancelTool('s-1', '')).resolves.toMatchObject({ ok: false })
    expect(post).not.toHaveBeenCalled()
  })
})
