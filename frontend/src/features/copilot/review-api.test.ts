// @vitest-environment jsdom
/**
 * 评审 / 综合结论 / 采纳的 API 层。
 *
 * 三条值得钉住的规则（错了都是「界面说错话」而不是报错）：
 * ① **轮询只停轮询，不取消后端任务**：组件卸载或切轮次时 abort，后端照常跑完，
 *    律师回到这一轮还能看到结论；
 * ② **单次轮询失败要重试**，连续 3 次才放弃——网络抖一下就报「生成失败」比等更糟；
 * ③ `failed` / `cancelled` 的文案取后端给的人话原因，缺了才用本地兜底。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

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
    fake: { get: rec('get'), post: rec('post'), put: rec('put'), patch: rec('patch'), delete: rec('delete') },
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
  REVIEW_TIMEOUT_MS,
  SYNTHESIS_MAX_WAIT_MS,
  SYNTHESIS_POLL_INTERVAL_MS,
  SynthesisWaitTimeoutError,
  adoptReview,
  cancelSynthesisJob,
  fetchLatestSynthesisJob,
  fetchReview,
  fetchReviewAdoption,
  fetchReviewOptions,
  fetchSynthesis,
  fetchSynthesisJob,
  isSynthesisJobActive,
  runReview,
  runSynthesis,
  startSynthesisJob,
  waitForSynthesisJob,
} from './review-api'

const last = () => h.calls[h.calls.length - 1]!
const job = (status: string, extra: Record<string, unknown> = {}) =>
  ({ job_id: 'j1', status, ...extra }) as unknown as Parameters<typeof waitForSynthesisJob>[1]

beforeEach(() => h.calls.length = 0)
afterEach(() => vi.useRealTimers())

describe('评审批次', () => {
  it('取某一轮评审：turn 走查询参数', async () => {
    await fetchReview('s1', 3)
    expect(last()).toMatchObject({ method: 'get', path: 'agent/sessions/s1/review' })
    expect((last().opts as { searchParams: unknown }).searchParams).toEqual({ turn: 3 })
  })

  it('可选项来自平台真实模型清单（前端不许自己猜模型名）', async () => {
    h.setPayload({ rubric_ids: ['r1'], judge_models: [], max_lanes: 3 })
    await expect(fetchReviewOptions()).resolves.toMatchObject({ judge_models: [] })
    expect(last()).toMatchObject({ path: 'agent/review/options' })
  })

  it('触发评审：字段转 snake_case 且显式给 3 分钟超时（N×M 次 judge）', async () => {
    await runReview('s1', { turn: 2, agents: ['pi', 'qoder'], rubricId: 'r1', judgeModels: ['m1'] })
    expect(last()).toMatchObject({ method: 'post', path: 'agent/sessions/s1/review' })
    expect((last().opts as { json: unknown }).json).toEqual({
      turn: 2,
      agents: ['pi', 'qoder'],
      rubric_id: 'r1',
      judge_models: ['m1'],
    })
    expect((last().opts as { timeout: number }).timeout).toBe(REVIEW_TIMEOUT_MS)
  })
})

describe('综合结论任务', () => {
  it('提交任务：kind/review 缺省补上，credential_id 缺省为 null', async () => {
    await startSynthesisJob('s1', { turn: 1, agents: ['pi'], model: 'm1' } as never)
    expect((last().opts as { json: unknown }).json).toEqual({
      turn: 1,
      agents: ['pi'],
      model: 'm1',
      kind: 'pi',
      review: true,
      credential_id: null,
    })

    await startSynthesisJob('s1', {
      turn: 1,
      agents: [],
      model: 'm1',
      kind: 'pydantic-ai',
      review: false,
      credentialId: 7,
    } as never)
    expect((last().opts as { json: unknown }).json).toMatchObject({
      kind: 'pydantic-ai',
      review: false,
      credential_id: 7,
    })
  })

  it('读任务 / 读最近一次 / 取消', async () => {
    await fetchSynthesisJob('s1', 'j1')
    expect(last()).toMatchObject({ method: 'get', path: 'agent/sessions/s1/synthesis/jobs/j1' })

    await fetchLatestSynthesisJob('s1', 5)
    expect((last().opts as { searchParams: unknown }).searchParams).toEqual({ turn: 5 })

    await cancelSynthesisJob('s1', 'j1')
    expect(last()).toMatchObject({ method: 'post', path: 'agent/sessions/s1/synthesis/jobs/j1/cancel' })
  })

  it('取某一轮已落库的综合结论', async () => {
    await fetchSynthesis('s1', 4)
    expect((last().opts as { searchParams: unknown }).searchParams).toEqual({ turn: 4 })
  })

  it('queued / running 算进行中，其余都是终态', () => {
    expect(isSynthesisJobActive({ status: 'queued' } as never)).toBe(true)
    expect(isSynthesisJobActive({ status: 'running' } as never)).toBe(true)
    expect(isSynthesisJobActive({ status: 'succeeded' } as never)).toBe(false)
    expect(isSynthesisJobActive({ status: 'failed' } as never)).toBe(false)
    expect(isSynthesisJobActive({ status: 'cancelled' } as never)).toBe(false)
  })
})

describe('waitForSynthesisJob：轮询到终态', () => {
  it('已经是终态就不发请求', async () => {
    await expect(waitForSynthesisJob('s1', job('succeeded'))).resolves.toMatchObject({ status: 'succeeded' })
    expect(h.calls).toHaveLength(0)
  })

  it('排队 → 成功：每轮把最新任务回调出去', async () => {
    const updates: string[] = []
    h.setPayload(job('succeeded', { synthesis: { id: 'x' } }))
    const out = await waitForSynthesisJob('s1', job('queued'), {
      intervalMs: 0,
      onUpdate: (j) => updates.push(j.status),
    })
    expect(out.status).toBe('succeeded')
    expect(updates).toEqual(['succeeded'])
  })

  it('单次轮询失败会重试（成功即清零计数）', async () => {
    let n = 0
    const spy = vi.spyOn(h.fake, 'get').mockImplementation((() => {
      n += 1
      if (n === 1) return { json: async () => Promise.reject(new Error('网络抖')) }
      return { json: async () => job('succeeded') }
    }) as never)
    await expect(waitForSynthesisJob('s1', job('running'), { intervalMs: 0 })).resolves.toMatchObject({
      status: 'succeeded',
    })
    expect(n).toBe(2)
    spy.mockRestore()
  })

  it('连续 3 次失败才放弃，并抛最后一次的错误', async () => {
    let n = 0
    const spy = vi.spyOn(h.fake, 'get').mockImplementation((() => {
      n += 1
      return { json: async () => Promise.reject(new Error(`第 ${n} 次`)) }
    }) as never)
    await expect(waitForSynthesisJob('s1', job('running'), { intervalMs: 0 })).rejects.toThrow('第 3 次')
    expect(n).toBe(3)
    spy.mockRestore()
  })

  it('abort 只停轮询（抛 AbortError），不取消后端任务', async () => {
    const ctl = new AbortController()
    const spy = vi.spyOn(h.fake, 'get').mockImplementation((() => {
      ctl.abort()
      return { json: async () => job('running') }
    }) as never)
    await expect(
      waitForSynthesisJob('s1', job('running'), { intervalMs: 0, signal: ctl.signal }),
    ).rejects.toMatchObject({ name: 'AbortError' })
    expect(h.calls.every((c) => !c.path.includes('/cancel'))).toBe(true)
    spy.mockRestore()
  })

  it('超时抛 SynthesisWaitTimeoutError（后端任务照常在跑）', async () => {
    await expect(
      waitForSynthesisJob('s1', job('running'), { intervalMs: 0, maxWaitMs: 0 }),
    ).rejects.toBeInstanceOf(SynthesisWaitTimeoutError)
    expect(SYNTHESIS_MAX_WAIT_MS).toBeGreaterThan(SYNTHESIS_POLL_INTERVAL_MS)
  })
})

describe('runSynthesis：提交 + 轮询的便捷封装', () => {
  it('成功返回结论', async () => {
    const spy = vi.spyOn(h.fake, 'post').mockImplementation((() => ({
      json: async () => job('succeeded', { synthesis: { id: 'syn' } }),
    })) as never)
    await expect(runSynthesis('s1', { turn: 1, agents: [], model: 'm1' } as never)).resolves.toEqual({ id: 'syn' })
    spy.mockRestore()
  })

  it('取消 / 失败各自给人话文案，缺了才用兜底', async () => {
    const cancelled = vi.spyOn(h.fake, 'post').mockImplementation((() => ({
      json: async () => job('cancelled'),
    })) as never)
    await expect(runSynthesis('s1', { turn: 1, agents: [], model: 'm1' } as never)).rejects.toThrow('综合结论已取消')
    cancelled.mockRestore()

    const failed = vi.spyOn(h.fake, 'post').mockImplementation((() => ({
      json: async () => job('failed', { error: '模型额度用尽' }),
    })) as never)
    await expect(runSynthesis('s1', { turn: 1, agents: [], model: 'm1' } as never)).rejects.toThrow('模型额度用尽')
    failed.mockRestore()

    const bare = vi.spyOn(h.fake, 'post').mockImplementation((() => ({
      json: async () => job('failed'),
    })) as never)
    await expect(runSynthesis('s1', { turn: 1, agents: [], model: 'm1' } as never)).rejects.toThrow(
      '综合结论生成失败，请稍后重试',
    )
    bare.mockRestore()
  })
})

describe('采纳记录', () => {
  it('提交采纳只落决定、不改写内容', async () => {
    await adoptReview('r1', { lane: null, merged: true, reason: '取两者之长' } as never)
    expect(last()).toMatchObject({ method: 'post', path: 'agent/reviews/r1/adopt' })

    await fetchReviewAdoption('r1')
    expect(last()).toMatchObject({ method: 'get', path: 'agent/reviews/r1/adoption' })
  })
})
