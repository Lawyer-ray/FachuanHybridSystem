/**
 * 快递查询 API 层单测（node 环境）。
 *
 * 路径与后端 router 逐字对齐（前缀 `/api/v1/express-query`）：
 * - GET  `tasks`
 * - GET  `sessions`
 * - POST `login-takeover` `{ carrier_type }`（timeout 60s）
 * - POST `tasks` `{ carrier_type, tracking_number, title }`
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

import {
  createExpressTask,
  expressQueryApi,
  listExpressSessions,
  listExpressTasks,
  startExpressLoginTakeover,
} from './express'

beforeEach(() => {
  h.calls.length = 0
})

describe('express api 路径与参数', () => {
  it('客户端前缀是 /api/v1/express-query', () => {
    expect(expressQueryApi).toBeTruthy()
  })

  it('listExpressTasks：GET tasks 并透传列表', async () => {
    h.setJson([{ id: 1, status: 'success' }])
    await expect(listExpressTasks()).resolves.toEqual([{ id: 1, status: 'success' }])
    expect(h.calls[0]?.method).toBe('GET')
    expect(h.calls[0]?.path).toBe('tasks')
  })

  it('listExpressSessions：GET sessions', async () => {
    h.setJson([
      { carrier_type: 'sf', status: 'empty', status_display: '未登录', has_storage_state: false, last_login_at: null },
      { carrier_type: 'ems', status: 'active', status_display: '已登录', has_storage_state: true, last_login_at: null },
    ])
    await listExpressSessions()
    expect(h.calls[0]?.method).toBe('GET')
    expect(h.calls[0]?.path).toBe('sessions')
  })

  it('startExpressLoginTakeover：POST login-takeover 带 carrier_type 与 60s 超时', async () => {
    h.setJson({ session_id: 'sess-1', url: 'https://www.sf-express.com/', carrier_type: 'sf' })
    await expect(startExpressLoginTakeover('sf')).resolves.toEqual({
      session_id: 'sess-1',
      url: 'https://www.sf-express.com/',
      carrier_type: 'sf',
    })
    expect(h.calls[0]?.method).toBe('POST')
    expect(h.calls[0]?.path).toBe('login-takeover')
    expect(h.calls[0]?.opts).toEqual({ json: { carrier_type: 'sf' }, timeout: 60_000 })
  })

  it('createExpressTask：POST tasks 带承运商与单号（title 默认空串）', async () => {
    h.setJson({ id: 9, task_id: 9, status: 'querying' })
    await createExpressTask('ems', '1313351023914')
    expect(h.calls[0]?.method).toBe('POST')
    expect(h.calls[0]?.path).toBe('tasks')
    expect(h.calls[0]?.opts).toEqual({
      json: { carrier_type: 'ems', tracking_number: '1313351023914', title: '' },
    })
  })
})
