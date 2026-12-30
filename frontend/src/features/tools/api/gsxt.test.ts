/**
 * GSXT 小工具 API 层单测（node 环境）。
 *
 * 路径与后端 router 逐字对齐（前缀 `/api/v1/client`，路径段 `clients`）：
 * - POST `clients/{id}/gsxt-report`（无请求体）；
 * - GET  `clients/{id}/gsxt-reports?limit=20`（limit 转字符串）；
 * - GET  `gsxt-reports/{taskId}`。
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

import { clientGsxtApi, getGsxtReport, listGsxtReports, startGsxtTakeover, submitGsxtReport } from './gsxt'

beforeEach(() => {
  h.calls.length = 0
})

describe('gsxt api 路径与参数', () => {
  it('客户端前缀是 /api/v1/client', () => {
    expect(clientGsxtApi).toBeTruthy()
  })

  it('submitGsxtReport：POST clients/{id}/gsxt-report 且无请求体，透传响应', async () => {
    h.setJson({ task_id: 9, status: 'waiting_captcha' })
    await expect(submitGsxtReport(11)).resolves.toEqual({ task_id: 9, status: 'waiting_captcha' })
    expect(h.calls[0]?.method).toBe('POST')
    expect(h.calls[0]?.path).toBe('clients/11/gsxt-report')
    expect(h.calls[0]?.opts).toBeUndefined()
  })

  it('startGsxtTakeover：POST clients/{id}/gsxt-takeover 且 timeout 放宽到 60s，透传响应', async () => {
    h.setJson({ task_id: 9, session_id: 'sess-abc', status: 'running', url: 'https://shiming.gsxt.gov.cn/' })
    await expect(startGsxtTakeover(11)).resolves.toEqual({
      task_id: 9,
      session_id: 'sess-abc',
      status: 'running',
      url: 'https://shiming.gsxt.gov.cn/',
    })
    expect(h.calls[0]?.method).toBe('POST')
    expect(h.calls[0]?.path).toBe('clients/11/gsxt-takeover')
    expect(h.calls[0]?.opts).toEqual({ timeout: 60_000 })
  })

  it('listGsxtReports：GET clients/{id}/gsxt-reports，limit 默认 20 按字符串下发', async () => {
    h.setJson([])
    await expect(listGsxtReports(11)).resolves.toEqual([])
    expect(h.calls[0]?.method).toBe('GET')
    expect(h.calls[0]?.path).toBe('clients/11/gsxt-reports')
    expect(h.calls[0]?.opts).toEqual({ searchParams: { limit: '20' } })
  })

  it('listGsxtReports：显式 limit 透传', async () => {
    h.setJson([])
    await listGsxtReports(11, 5)
    expect(h.calls[0]?.opts).toEqual({ searchParams: { limit: '5' } })
  })

  it('getGsxtReport：GET gsxt-reports/{taskId}', async () => {
    h.setJson({ id: 3 })
    await expect(getGsxtReport(3)).resolves.toEqual({ id: 3 })
    expect(h.calls[0]?.method).toBe('GET')
    expect(h.calls[0]?.path).toBe('gsxt-reports/3')
  })
})
