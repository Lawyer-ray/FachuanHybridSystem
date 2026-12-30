/**
 * 远程浏览器接管 API 客户端（PR #1148 后端）。
 *
 * 对接后端 `apps/core/api/browser_takeover_api.py` 与 `browser_capabilities_api.py`：
 * - `GET  /api/v1/browser-capabilities` → `BrowserCapabilities`
 * - `POST /api/v1/browser-takeover/sessions` body `{ url }` → `{ session_id, status, url }`
 * - `GET  /api/v1/browser-takeover/sessions` → `{ sessions: BrowserTakeoverSessionOut[] }`
 * - `GET  /api/v1/browser-takeover/sessions/{id}` → `BrowserTakeoverSessionOut`
 * - `GET  /api/v1/browser-takeover/sessions/{id}/frame?after=N` → `BrowserTakeoverSessionOut`
 *   （长轮询最长 10s，超时返回 `frame_jpeg_base64=null` 且 seq 不变）
 * - `POST /api/v1/browser-takeover/sessions/{id}/input` body `BrowserTakeoverInputIn` → `{ ok, frame_seq }`
 * - `POST /api/v1/browser-takeover/sessions/{id}/close` → `{ ok }`
 *
 * 字段口径与 `@/types/api-schema.d.ts` 的 `BrowserTakeoverSessionOut` /
 * `BrowserCapabilitiesOut` 保持一致（手写等价 interface，便于在本文件内读到完整字段与
 * 联合类型 `action`）。
 */

import { createApiClient } from '@/lib/api'

export const browserCapabilitiesApi = createApiClient({ prefix: '/api/v1/browser-capabilities' })
export const browserTakeoverApi = createApiClient({ prefix: '/api/v1/browser-takeover' })

/** 浏览器能力探测结果（对应后端 `BrowserCapabilitiesOut`） */
export interface BrowserCapabilities {
  headed_available: boolean
  headless_only: boolean
  browser_installed: boolean
  playwright_headed_config: string
  takeover_available: boolean
  platform: string
}

/** 接管会话快照（对应后端 `BrowserTakeoverSessionOut`） */
export interface TakeoverSession {
  session_id: string
  status: string
  url: string
  title: string
  frame_seq: number
  frame_jpeg_base64?: string | null
  width?: number | null
  height?: number | null
  created_at?: string | null
  updated_at?: string | null
}

/** 启动接管会话的返回（对应后端 `BrowserTakeoverStartOut`） */
export interface TakeoverStartResult {
  session_id: string
  status: string
  url: string
}

/** 输入注入的 action 联合（后端只做字符串校验，前端收窄） */
export type TakeoverInputAction = 'click' | 'move' | 'wheel' | 'key' | 'text'

/** 输入注入 payload（对应后端 `BrowserTakeoverInputIn`） */
export interface TakeoverInput {
  action: TakeoverInputAction
  x?: number
  y?: number
  button?: string
  delta_y?: number
  key?: string
  text?: string
}

/** 输入注入返回（对应后端 `BrowserTakeoverInputOut`） */
export interface TakeoverInputResult {
  ok: boolean
  frame_seq: number
}

/** 探测本机浏览器能力（有头/无头/Chromium/接管开关） */
export function getBrowserCapabilities(): Promise<BrowserCapabilities> {
  return browserCapabilitiesApi.get('').json<BrowserCapabilities>()
}

/** 启动接管会话；同一用户已有旧会话时后端会先关闭旧会话 */
export function startTakeoverSession(url: string): Promise<TakeoverStartResult> {
  return browserTakeoverApi.post('sessions', { json: { url } }).json<TakeoverStartResult>()
}

/** 列出当前用户的活跃接管会话（不含帧数据） */
export function listTakeoverSessions(): Promise<TakeoverSession[]> {
  return browserTakeoverApi
    .get('sessions')
    .json<{ sessions: TakeoverSession[] }>()
    .then((res) => res.sessions ?? [])
}

/** 获取单个会话当前快照（含最新 JPEG 帧） */
export function getTakeoverSession(sessionId: string): Promise<TakeoverSession> {
  return browserTakeoverApi.get(`sessions/${sessionId}`).json<TakeoverSession>()
}

/**
 * 长轮询下一帧。
 *
 * 后端长轮询最长 10s，ky 默认请求超时也是 10s——不显式放宽会在长轮询刚满 10s
 * （甚至还没返回）时被 ky 判超时，所以统一给 `timeout: 15000`。
 */
export function pollTakeoverFrame(
  sessionId: string,
  after: number,
  timeoutMs = 15000,
): Promise<TakeoverSession> {
  return browserTakeoverApi
    .get(`sessions/${sessionId}/frame`, {
      searchParams: { after: String(after) },
      timeout: timeoutMs,
    })
    .json<TakeoverSession>()
}

/** 向接管会话注入鼠标/键盘输入 */
export function sendTakeoverInput(
  sessionId: string,
  input: TakeoverInput,
): Promise<TakeoverInputResult> {
  return browserTakeoverApi
    .post(`sessions/${sessionId}/input`, { json: input })
    .json<TakeoverInputResult>()
}

/** 关闭接管会话（幂等） */
export function closeTakeoverSession(sessionId: string): Promise<{ ok: boolean }> {
  return browserTakeoverApi.post(`sessions/${sessionId}/close`).json<{ ok: boolean }>()
}
