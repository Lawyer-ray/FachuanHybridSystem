/**
 * 办案洞察 API 客户端（`features/insight/api.ts`）的口径。
 *
 * 1. **空批次不打网络**：2s 节流下队列常常是空的，空批次也发一次请求等于把「探针」
 *    变成后台流量。
 * 2. **上报失败一律静默返回 0**：这是挂在壳层上的后台上报，绝不能因为后端抖动就抛到
 *    React 错误边界、弹窗打断办案；并且显式 `retry: 0`，避免重试风暴。
 * 3. **查询参数只带调用方给了的**：`undefined` 不能变成 `"undefined"` 传给后端。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({ post: vi.fn(), get: vi.fn() }))

vi.mock('@/lib/api', () => ({ default: { post: mocks.post, get: mocks.get } }))

import { fetchInsightEvents, fetchInsightSummary, reportClientEvents } from './api'

type CallArgs = [string, { retry?: number; timeout?: number; json?: { events?: unknown[] }; searchParams?: unknown }]

/** 取第 n 次调用的实参（`noUncheckedIndexedAccess` 下索引结果是 `| undefined`）。 */
function callArgs(mock: { mock: { calls: unknown[][] } }, index = 0): CallArgs {
  const call = mock.mock.calls[index]
  if (!call) throw new Error(`未发生第 ${index} 次调用`)
  return call as CallArgs
}

function postReturns(payload: unknown) {
  mocks.post.mockReturnValue({ json: () => Promise.resolve(payload) })
}

function getReturns(payload: unknown) {
  mocks.get.mockReturnValue({ json: () => Promise.resolve(payload) })
}

beforeEach(() => {
  mocks.post.mockReset()
  mocks.get.mockReset()
})

describe('reportClientEvents', () => {
  it('空批次不发请求，直接返回 0', async () => {
    await expect(reportClientEvents([])).resolves.toBe(0)
    expect(mocks.post).not.toHaveBeenCalled()
  })

  it('按 /insight/events 上报，并显式禁用重试与设置短超时', async () => {
    postReturns({ accepted: 2 })

    await expect(reportClientEvents([{ kind: 'nav' } as never, { kind: 'dwell' } as never])).resolves.toBe(2)

    const [url, options] = callArgs(mocks.post)
    expect(url).toBe('insight/events')
    expect(options.retry).toBe(0)
    expect(options.timeout).toBe(4_000)
    expect(options.json?.events).toHaveLength(2)
  })

  it('上报失败静默返回 0（后台探针不许打断主流程）', async () => {
    mocks.post.mockReturnValue({ json: () => Promise.reject(new Error('boom')) })

    await expect(reportClientEvents([{ kind: 'nav' } as never])).resolves.toBe(0)
  })
})

describe('fetchInsightEvents', () => {
  it('只把调用方给了的参数放进去', async () => {
    const payload = { items: [], total: 0, page: 1, page_size: 0, total_pages: 1 }
    getReturns(payload)

    await expect(fetchInsightEvents({ case_id: 7, contract_id: 9, source: 'server', limit: 20 })).resolves.toBe(payload)

    const [url, options] = callArgs(mocks.get)
    expect(url).toBe('insight/events')
    expect(options.searchParams).toEqual({ case_id: 7, contract_id: 9, source: 'server', limit: 20 })
  })

  it('不传参数时不带任何查询串', async () => {
    getReturns({ items: [] })

    await fetchInsightEvents()

    expect(callArgs(mocks.get)[1].searchParams).toEqual({})
  })

  it('ascending=false 也要带上（不能被真值判断吞掉）', async () => {
    getReturns({ items: [] })

    await fetchInsightEvents({ ascending: false })

    expect(callArgs(mocks.get)[1].searchParams).toEqual({ ascending: false })
  })
})

describe('fetchInsightSummary', () => {
  it('默认查最近 24 小时', async () => {
    const payload = { hours: 24, by_source: [], totals: {} }
    getReturns(payload)

    await expect(fetchInsightSummary()).resolves.toBe(payload)

    expect(callArgs(mocks.get)[0]).toBe('insight/summary')
    expect(callArgs(mocks.get)[1].searchParams).toEqual({ hours: 24 })
  })

  it('可指定小时数', async () => {
    getReturns({ hours: 6 })

    await fetchInsightSummary(6)

    expect(callArgs(mocks.get)[1].searchParams).toEqual({ hours: 6 })
  })
})
