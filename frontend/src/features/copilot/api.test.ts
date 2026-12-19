// @vitest-environment jsdom
/**
 * Copilot API 客户端：**端点形状**与**查询参数口径**。
 *
 * 这一层是最便宜的错源——路径少一段就是 404，`limit` 写成字符串就是后端 422，
 * `beforeId` 传 0 会被当成「有游标」无限往前翻。所以逐条钉 request 形状，
 * 不钉返回值（返回值是后端契约的事，生成物在 `types.ts`）。
 */
import { describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => {
  interface Call {
    method: string
    path: string
    opts?: Record<string, unknown>
  }
  const calls: Call[] = []
  let payload: unknown = {}
  const rec = (method: string) => (path: string, opts?: Record<string, unknown>) => {
    calls.push({ method, path, opts })
    return { json: async () => payload }
  }
  return {
    calls,
    fake: { get: rec('get'), post: rec('post'), patch: rec('patch'), put: rec('put'), delete: rec('delete') },
    setPayload: (v: unknown) => {
      payload = v
    },
  }
})

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  api: h.fake,
}))

import {
  answerQuestion,
  cancelAgentTask,
  clearSessionQueue,
  compactSession,
  createFolderRef,
  createSession,
  decideApproval,
  deleteQoderByok,
  deleteSession,
  fetchBackends,
  fetchHistory,
  fetchPendingApprovals,
  fetchPendingQuestions,
  fetchQoderAuth,
  fetchQoderByok,
  fetchQoderLoginStatus,
  fetchSessionStats,
  fetchUiActionHistory,
  followUpSession,
  getUsageSummary,
  listSessions,
  rateMessage,
  registerQoderByok,
  renameSession,
  startQoderLogin,
  steerSession,
  submitAgentTask,
  submitUiActionResult,
  uploadAttachment,
} from './api'

const last = () => h.calls[h.calls.length - 1]!

describe('会话 CRUD', () => {
  it('列表默认 limit=50；带 scope 时按合同/案件二选一', async () => {
    await listSessions()
    expect(last()).toMatchObject({ method: 'get', path: 'agent/sessions' })
    expect((last().opts as { searchParams: unknown }).searchParams).toEqual({ limit: 50 })

    await listSessions(10, { origin: 'case', refId: 488 })
    expect((last().opts as { searchParams: unknown }).searchParams).toEqual({
      limit: 10,
      origin: 'case',
      case_id: 488,
    })

    await listSessions(10, { origin: 'contract', refId: 448 })
    expect((last().opts as { searchParams: unknown }).searchParams).toEqual({
      limit: 10,
      origin: 'contract',
      contract_id: 448,
    })
  })

  it('建会话：空标题 + 默认 agent 不发多余字段', async () => {
    await createSession()
    expect(last()).toMatchObject({ method: 'post', path: 'agent/sessions' })
    // 空串 agent_kind 不下发（由后端取默认值），契约里也不该出现这个键
    expect((last().opts as { json: unknown }).json).toEqual({ title: '' })

    await createSession('新会话', { origin: 'case', refId: 488 }, 'pydantic-ai')
    expect((last().opts as { json: unknown }).json).toEqual({
      title: '新会话',
      agent_kind: 'pydantic-ai',
      origin: 'case',
      case_id: 488,
    })
  })

  it('删除 / 改名', async () => {
    await deleteSession('s1')
    expect(last()).toMatchObject({ method: 'delete', path: 'agent/sessions/s1' })

    await renameSession('s1', '改名后')
    expect(last()).toMatchObject({ method: 'patch', path: 'agent/sessions/s1' })
    expect((last().opts as { json: unknown }).json).toEqual({ title: '改名后' })
  })

  it('历史：beforeId 只有真值才带上（0 不能被当成游标）', async () => {
    await fetchHistory('s1')
    expect((last().opts as { searchParams: unknown }).searchParams).toEqual({ limit: 200 })

    await fetchHistory('s1', 50, 0)
    expect((last().opts as { searchParams: unknown }).searchParams).toEqual({ limit: 50 })

    await fetchHistory('s1', 50, 900)
    expect((last().opts as { searchParams: unknown }).searchParams).toEqual({ limit: 50, before_id: 900 })
  })

  it('后端清单显式声明 15s 超时（ky 默认 10s 会误杀冷启动）', async () => {
    await fetchBackends()
    expect(last()).toMatchObject({ path: 'agent/backends' })
    expect((last().opts as { timeout: number }).timeout).toBe(15_000)
  })
})

describe('审批 / 界面动作 / 提问', () => {
  it('审批决定带 agent 前缀', async () => {
    await decideApproval('a1', true)
    expect(last()).toMatchObject({ method: 'post', path: 'agent/approval/a1/decide' })
    expect((last().opts as { json: unknown }).json).toEqual({ approved: true, reason: '' })

    await decideApproval('a1', false, '误删风险')
    expect((last().opts as { json: unknown }).json).toEqual({ approved: false, reason: '误删风险' })
  })

  it('界面动作回执原样透传（含 observed/outcome）', async () => {
    const ack = { call_id: 'c1', ok: false, code: 'not_allowed', observed: true } as unknown as Parameters<
      typeof submitUiActionResult
    >[0]
    await submitUiActionResult(ack)
    expect(last()).toMatchObject({ method: 'post', path: 'agent/ui-action-results' })
    expect((last().opts as { json: unknown }).json).toBe(ack)
  })

  it('审计历史：只取 items，limit 默认 50', async () => {
    h.setPayload({ items: [{ id: 1 }], total: 1 })
    await expect(fetchUiActionHistory()).resolves.toEqual([{ id: 1 }])
    expect((last().opts as { searchParams: unknown }).searchParams).toEqual({ limit: 50 })
  })

  it('插话 / 追问 / 撤回队列 三条端点不能混', async () => {
    await steerSession('s1', '先看证据')
    expect(last()).toMatchObject({ method: 'post', path: 'agent/sessions/s1/steer' })

    await followUpSession('s1', '再补一份')
    expect(last()).toMatchObject({ method: 'post', path: 'agent/sessions/s1/follow-up' })

    await clearSessionQueue('s1')
    expect(last()).toMatchObject({ method: 'delete', path: 'agent/sessions/s1/queue' })
  })

  it('提问回答走 agent/question/{id}/answer', async () => {
    const payload = { answers: [{ selections: [], text: '是', comment: '' }], skipped: false }
    await answerQuestion('q1', payload as unknown as Parameters<typeof answerQuestion>[1])
    expect(last()).toMatchObject({ method: 'post', path: 'agent/question/q1/answer' })
    expect((last().opts as { json: unknown }).json).toBe(payload)

    await fetchPendingQuestions()
    expect(last()).toMatchObject({ path: 'agent/questions/pending' })

    await fetchPendingApprovals()
    expect(last()).toMatchObject({ path: 'agent/approvals/pending' })
  })
})

describe('任务 / 用量 / 附件', () => {
  it('后台任务：scope 展开进请求体', async () => {
    await submitAgentTask('跑个调研')
    expect(last()).toMatchObject({ method: 'post', path: 'agent/tasks' })
    expect((last().opts as { json: unknown }).json).toEqual({ message: '跑个调研', title: '' })

    await submitAgentTask('核对材料', '', undefined, 'custom')
    expect((last().opts as { json: unknown }).json).toEqual({ message: '核对材料', title: '', bot_id: 'custom' })

    await submitAgentTask('跑个调研', '标题', { origin: 'contract', refId: 448 })
    expect((last().opts as { json: unknown }).json).toEqual({
      message: '跑个调研',
      title: '标题',
      origin: 'contract',
      contract_id: 448,
    })

    await cancelAgentTask('t1')
    expect(last()).toMatchObject({ method: 'delete', path: 'agent/tasks/t1' })
  })

  it('用量汇总：all=true 才带 all（字符串而不是布尔）', async () => {
    await getUsageSummary()
    expect((last().opts as { searchParams: unknown }).searchParams).toEqual({ days: 30 })

    await getUsageSummary(7, true)
    expect((last().opts as { searchParams: unknown }).searchParams).toEqual({ days: 7, all: 'true' })
  })

  it('上传附件走 multipart 并放宽超时；文件夹引用只传引用不传字节', async () => {
    await uploadAttachment('s1', new File(['x'], '证据.pdf'))
    const call = last()
    expect(call).toMatchObject({ method: 'post', path: 'agent/sessions/s1/attachments' })
    expect((call.opts as { body: FormData }).body).toBeInstanceOf(FormData)
    expect((call.opts as { timeout: number }).timeout).toBe(300_000)

    await createFolderRef('s1', 'case', 488, '证据/一审')
    expect(last()).toMatchObject({ method: 'post', path: 'agent/sessions/s1/folder-refs' })
    expect((last().opts as { json: unknown }).json).toEqual({ kind: 'case', owner_id: 488, subpath: '证据/一审' })
  })

  it('点赞点踩：none 是撤销，也必须发请求', async () => {
    await rateMessage(12, 'none')
    expect(last()).toMatchObject({ method: 'post', path: 'agent/messages/12/rating' })
    expect((last().opts as { json: unknown }).json).toEqual({ rating: 'none' })
  })
})

describe('上下文水位 / qoder 登录与 BYOK', () => {
  it('会话统计与手动压缩', async () => {
    await fetchSessionStats('s1')
    expect(last()).toMatchObject({ method: 'get', path: 'agent/sessions/s1/stats' })

    await compactSession('s1')
    expect(last()).toMatchObject({ method: 'post', path: 'agent/sessions/s1/compact' })
  })

  it('登录态是独立端点，不复用清单接口', async () => {
    await fetchQoderAuth()
    expect(last()).toMatchObject({ method: 'get', path: 'agent/qoder/auth' })
  })

  it('发起授权：accountId 空 = 加账号，非空 = 换令牌', async () => {
    await startQoderLogin()
    expect((last().opts as { json: unknown }).json).toEqual({ account_id: '' })

    await startQoderLogin('acc-1')
    expect((last().opts as { json: unknown }).json).toEqual({ account_id: 'acc-1' })

    await fetchQoderLoginStatus('login-1')
    expect(last()).toMatchObject({ method: 'get', path: 'agent/qoder/login/login-1' })
  })

  it('BYOK 三件：查 / 注册 / 删除', async () => {
    await fetchQoderByok()
    expect(last()).toMatchObject({ method: 'get', path: 'agent/qoder/byok' })

    // 注册 / 取消接的都只是「平台 provider」那一条，不是整个 byok 资源
    await registerQoderByok()
    expect(last()).toMatchObject({ method: 'post', path: 'agent/qoder/byok/platform' })

    await deleteQoderByok()
    expect(last()).toMatchObject({ method: 'delete', path: 'agent/qoder/byok/platform' })
  })
})
