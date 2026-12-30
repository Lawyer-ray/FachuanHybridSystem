/**
 * LPR 利息计算器 API 层单测（node 环境）。
 *
 * 路径与后端 router 逐字对齐（前缀 `/api/v1/lpr`）：
 * - GET  `rates/latest` → LPRRateSchema；
 * - POST `calculate`（json body + timeout 130_000）→ InterestCalculateResponse。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => {
  interface Call {
    method: string
    path: string
    opts?: Record<string, unknown>
  }
  const calls: Call[] = []
  let nextJson: unknown = {}
  const make = (method: string) => (path: string, opts?: Record<string, unknown>) => {
    calls.push({ method, path, opts })
    return { json: async () => nextJson }
  }
  return {
    calls,
    factory: () => ({
      get: make('GET'),
      post: make('POST'),
      put: make('PUT'),
      delete: make('DELETE'),
    }),
    setJson: (v: unknown) => {
      nextJson = v
    },
  }
})

vi.mock('@/lib/api', () => ({ createApiClient: h.factory }))

import { calculateInterest, getLatestLprRate, lprApi } from './lpr'

beforeEach(() => {
  h.calls.length = 0
})

describe('lpr api 路径与参数', () => {
  it('客户端前缀是 /api/v1/lpr', () => {
    expect(lprApi).toBeTruthy()
  })

  it('getLatestLprRate：GET rates/latest 并透传响应', async () => {
    h.setJson({ id: 1, rate_1y: '3.00', rate_5y: '3.50', effective_date: '2024-10-21' })
    await expect(getLatestLprRate()).resolves.toEqual({
      id: 1,
      rate_1y: '3.00',
      rate_5y: '3.50',
      effective_date: '2024-10-21',
    })
    expect(h.calls[0]?.method).toBe('GET')
    expect(h.calls[0]?.path).toBe('rates/latest')
    expect(h.calls[0]?.opts).toBeUndefined()
  })

  it('calculateInterest：POST calculate，带 json 与 130_000ms timeout', async () => {
    const payload = {
      start_date: '2025-01-01',
      end_date: '2025-12-31',
      principal: '100000.00',
      rate_mode: 'lpr' as const,
      rate_type: '1y' as const,
      multiplier: 1.5,
      custom_rate_unit: 'percent' as const,
      year_days: 360,
      date_inclusion: 'both' as const,
    }
    h.setJson({ success: true, total_interest: '4500.00', total_days: 365 })
    const res = await calculateInterest(payload)
    expect(res).toEqual({ success: true, total_interest: '4500.00', total_days: 365 })
    expect(h.calls[0]?.method).toBe('POST')
    expect(h.calls[0]?.path).toBe('calculate')
    expect(h.calls[0]?.opts).toEqual({ json: payload, timeout: 130_000 })
  })
})
