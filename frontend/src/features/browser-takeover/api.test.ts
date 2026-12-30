/**
 * 远程浏览器接管 API 层单测（node 环境）。
 *
 * 路径与后端 router 逐字对齐（前缀 `/api/v1/browser-takeover`、能力探测前缀
 * `/api/v1/browser-capabilities`）：
 * - GET  `""` → 能力探测
 * - POST `sessions` json `{ url }`
 * - GET  `sessions` → `{ sessions: [...] }` 解包成数组
 * - GET  `sessions/{id}`
 * - GET  `sessions/{id}/frame?after=N`（ky 默认超时 10s 撞后端长轮询 10s → 必须带 timeout）
 * - POST `sessions/{id}/input` json 原样透传
 * - POST `sessions/{id}/close`
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => {
  interface Call {
    method: string
    prefix: string
    path: string
    opts?: Record<string, unknown>
  }
  const calls: Call[] = []
  let nextJson: unknown = {}
  const make = (method: string, prefix: string) => (path: string, opts?: Record<string, unknown>) => {
    calls.push({ method, prefix, path, opts })
    return { json: async () => nextJson }
  }
  const factory = (options?: { prefix?: string }) => {
    const prefix = options?.prefix ?? ''
    return {
      get: make('GET', prefix),
      post: make('POST', prefix),
      put: make('PUT', prefix),
      delete: make('DELETE', prefix),
    }
  }
  return {
    calls,
    factory,
    setJson: (v: unknown) => {
      nextJson = v
    },
  }
})

vi.mock('@/lib/api', () => ({ createApiClient: h.factory }))

import {
  closeTakeoverSession,
  getBrowserCapabilities,
  getTakeoverSession,
  listTakeoverSessions,
  pollTakeoverFrame,
  sendTakeoverInput,
  startTakeoverSession,
} from './api'

beforeEach(() => {
  h.calls.length = 0
})

describe('browser-takeover api 前缀与能力探测', () => {
  it('能力探测与接管各用各的前缀：/api/v1/browser-capabilities 与 /api/v1/browser-takeover', () => {
    expect(h.calls).toHaveLength(0)
    expect(typeof getBrowserCapabilities).toBe('function')
    expect(typeof startTakeoverSession).toBe('function')
  })

  it('getBrowserCapabilities：GET "" 且透传能力字段', async () => {
    const caps = {
      headed_available: false,
      headless_only: true,
      browser_installed: true,
      playwright_headed_config: 'xvfb',
      takeover_available: true,
      platform: 'linux',
    }
    h.setJson(caps)
    await expect(getBrowserCapabilities()).resolves.toEqual(caps)
    expect(h.calls[0]?.method).toBe('GET')
    expect(h.calls[0]?.prefix).toBe('/api/v1/browser-capabilities')
    expect(h.calls[0]?.path).toBe('')
  })

  it('startTakeoverSession：POST sessions，json 为 {url}，透传 {session_id,status,url}', async () => {
    h.setJson({ session_id: 'abc', status: 'running', url: 'https://gsxt.gov.cn/' })
    await expect(startTakeoverSession('https://gsxt.gov.cn/')).resolves.toEqual({
      session_id: 'abc',
      status: 'running',
      url: 'https://gsxt.gov.cn/',
    })
    expect(h.calls[0]).toMatchObject({
      method: 'POST',
      prefix: '/api/v1/browser-takeover',
      path: 'sessions',
    })
    expect(h.calls[0]?.opts).toEqual({ json: { url: 'https://gsxt.gov.cn/' } })
  })

  it('listTakeoverSessions：GET sessions 并把 {sessions:[...]} 解包成数组', async () => {
    h.setJson({ sessions: [{ session_id: 's1' }, { session_id: 's2' }] })
    await expect(listTakeoverSessions()).resolves.toEqual([
      { session_id: 's1' },
      { session_id: 's2' },
    ])
    expect(h.calls[0]?.method).toBe('GET')
    expect(h.calls[0]?.path).toBe('sessions')
  })

  it('listTakeoverSessions：sessions 缺失时兜底空数组', async () => {
    h.setJson({})
    await expect(listTakeoverSessions()).resolves.toEqual([])
  })

  it('getTakeoverSession：GET sessions/{id}', async () => {
    h.setJson({ session_id: 'sid-1', status: 'running' })
    await expect(getTakeoverSession('sid-1')).resolves.toEqual({
      session_id: 'sid-1',
      status: 'running',
    })
    expect(h.calls[0]?.method).toBe('GET')
    expect(h.calls[0]?.path).toBe('sessions/sid-1')
  })
})

describe('browser-takeover api 帧轮询与输入注入', () => {
  it('pollTakeoverFrame：GET sessions/{id}/frame，searchParams 的 after 转字符串，默认 timeout 15000', async () => {
    h.setJson({ session_id: 'sid-1', status: 'running', frame_seq: 5, frame_jpeg_base64: null })
    await pollTakeoverFrame('sid-1', 5)
    expect(h.calls[0]?.method).toBe('GET')
    expect(h.calls[0]?.path).toBe('sessions/sid-1/frame')
    expect(h.calls[0]?.opts).toEqual({
      searchParams: { after: '5' },
      timeout: 15000,
    })
  })

  it('pollTakeoverFrame：显式 timeoutMs 透传', async () => {
    h.setJson({ session_id: 'sid-1' })
    await pollTakeoverFrame('sid-1', 0, 3000)
    expect(h.calls[0]?.opts).toEqual({
      searchParams: { after: '0' },
      timeout: 3000,
    })
  })

  it('sendTakeoverInput：POST sessions/{id}/input，json 原样透传，透传响应', async () => {
    h.setJson({ ok: true, frame_seq: 7 })
    const input = { action: 'click' as const, x: 640, y: 400, button: 'left' }
    await expect(sendTakeoverInput('sid-1', input)).resolves.toEqual({ ok: true, frame_seq: 7 })
    expect(h.calls[0]).toMatchObject({
      method: 'POST',
      path: 'sessions/sid-1/input',
    })
    expect(h.calls[0]?.opts).toEqual({ json: input })
  })

  it('sendTakeoverInput：text 输入原样透传', async () => {
    h.setJson({ ok: true, frame_seq: 8 })
    await sendTakeoverInput('sid-1', { action: 'text', text: '你好' })
    expect(h.calls[0]?.opts).toEqual({ json: { action: 'text', text: '你好' } })
  })

  it('closeTakeoverSession：POST sessions/{id}/close，无请求体', async () => {
    h.setJson({ ok: true })
    await expect(closeTakeoverSession('sid-1')).resolves.toEqual({ ok: true })
    expect(h.calls[0]?.method).toBe('POST')
    expect(h.calls[0]?.path).toBe('sessions/sid-1/close')
    expect(h.calls[0]?.opts).toBeUndefined()
  })
})
