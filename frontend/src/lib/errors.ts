import { HTTPError } from 'ky'

/**
 * 原始文档 / 堆栈类文本只配进日志，绝不能当文案给用户看。
 *
 * 典型现场（2026-12-19）：后端 DEBUG 下 DB 连接池打满，Django 对未捕获的
 * OperationalError 返回整页 HTML 调试页（text/html），ky 把整页文本塞进
 * HTTPError.data，旧实现 `typeof data === 'string' && data` 直接原样透出，
 * 页面上出现一大段 `OperationalError … Installed Applications: […]`。
 */
const RAW_DOCUMENT_PATTERNS = [
  /<!doctype\s+html|<\/?(?:html|head|body|pre|h1)[\s>]/i,
  /Exception (?:Value|Type):|Traceback \(most recent call last\)/i,
  /Django Version:|Installed (?:Applications|Middleware):/i,
  /\b(?:OperationalError|InterfaceError|DatabaseError|ProgrammingError)\b/,
  /connection to server at|FATAL:\s|too many clients already/i,
]

/** 形如原始 HTML / 调试页 / 堆栈的文本，或明显过长的非人话？ */
function looksLikeRawDump(text: string): boolean {
  const trimmed = text.trim()
  if (!trimmed) return false
  if (RAW_DOCUMENT_PATTERNS.some((p) => p.test(trimmed))) return true
  if (trimmed.length > 500 || trimmed.split('\n').length > 6) return true
  return false
}

/** ky / 浏览器传输层拼出来的英文请求串（含方法、URL、端口），对用户没有信息量 */
const TRANSPORT_NOISE = /^(?:Request failed|Failed to fetch|fetch failed|Load failed|NetworkError)\b/i

function usableText(value: unknown): string {
  if (typeof value !== 'string') return ''
  const text = value.trim()
  if (!text || looksLikeRawDump(text) || TRANSPORT_NOISE.test(text)) return ''
  return text
}

/**
 * 从 ky 的错误里取后端可读文案（跨 feature 通用，auth / home 共用）。
 *
 * ky v2 会把 4xx/5xx 响应体预解析进 HTTPError.data（JSON 按 Content-Type 解析，
 * 见 ky HTTPError.js 的 TSDoc；真实往返契约见 errors.test.ts）。后端错误体统一
 * { code, message, error, errors } 或 Django/DRF 的 { detail }，依次取。
 * 超时单独认（ky 抛 TimeoutError，没有 data），否则用户只会看到一句笼统失败。
 *
 * 非 JSON 的 HTML 调试页（DEBUG=False 时 Django 也会回技术 500 页）、堆栈摘要、
 * 带 URL 的 ky 英文请求串一律丢弃并回落 fallback——错误块是给律师看的，
 * 不是给开发看的。
 */
export function errMessage(e: unknown, fallback: string, timeoutMessage = '请求超时，请稍后重试'): string {
  if (!e || typeof e !== 'object') return fallback
  const name = (e as { name?: unknown }).name
  if (name === 'TimeoutError') return timeoutMessage
  if (name === 'NetworkError') return fallback
  const data = (e as { data?: unknown }).data
  if (data && typeof data === 'object') {
    const d = data as { message?: unknown; error?: unknown; detail?: unknown }
    for (const field of [d.message, d.error, d.detail]) {
      const text = usableText(field)
      if (text) return text
    }
  }
  if (typeof data === 'string') {
    const text = usableText(data)
    if (text) return text
  }
  // HTTPError 自身的 e.message 是英文技术描述（"Request failed with status code …"），
  // 对用户没有信息量：data 不可用时直接回 fallback。网络类错误（NetworkError 等）
  // 没有 data，其 e.message（如 "fetch failed"）同样没信息量，统一 fallback。
  if (e instanceof HTTPError) return fallback
  return usableText((e as { message?: unknown }).message) || fallback
}

/** 仅识别入口明确标注的容量拒绝，其他 503 保留既有策略。 */
export function isCapacityRejection(error: unknown): boolean {
  const response = (error as { response?: Response } | null)?.response
  return response?.status === 503 && response.headers?.get?.('x-web-capacity') === 'busy'
}

/**
 * 会话过期（401 且刷新失败）。用类型而非错误文案字符串做控制流，
 * 避免改文案/i18n 时 main.tsx 的 retry 判断静默失效。
 */
export class SessionExpiredError extends Error {
  constructor() {
    super('Session expired')
    this.name = 'SessionExpiredError'
  }
}
