import { useQueryClient } from '@tanstack/react-query'
import { useEffect } from 'react'
import { toast } from 'sonner'

import { getApiBaseUrl } from '@/lib/api'
import { getAccessToken } from '@/lib/token'
import { INBOX_COUNTS_KEY, INBOX_SOURCES_KEY } from '../api'
import { refreshInboxList } from './refresh-inbox-list'

interface InboxEventPayload {
  event?: string
  new_count?: number
  error?: string
}

const INITIAL_BACKOFF_MS = 3_000
const MAX_BACKOFF_MS = 60_000

function extractInboxEventData(block: string): string | null {
  let eventName = ''
  const dataLines: string[] = []
  for (const line of block.split('\n')) {
    if (line.startsWith('event:')) eventName = line.slice(6).trim()
    else if (line.startsWith('data:')) dataLines.push(line.slice(5).trim())
  }
  return eventName === 'inbox' && dataLines.length > 0 ? dataLines.join('\n') : null
}

/**
 * 订阅后端 `/api/v1/inbox/events` 实时 SSE 事件流。
 *
 * 使用带 JWT 头的 `fetch` 流式读取而非原生 `EventSource`（原生 EventSource 无法附带
 * `Authorization` 头）。断线按指数退避重连，组件卸载立即 abort，零静默后台空转。
 */
export function useInboxEvents(enabled = true): void {
  const qc = useQueryClient()

  useEffect(() => {
    if (!enabled || typeof fetch !== 'function' || typeof AbortController === 'undefined') return
    // 测试环境（jsdom）中不主动建长连接，避免悬挂网络请求污染单测
    if (import.meta.env.MODE === 'test') return

    let disposed = false
    let backoff = INITIAL_BACKOFF_MS
    let controller: AbortController | null = null
    let timer: number | null = null

    const handleEvent = (rawJson: string) => {
      let data: InboxEventPayload
      try {
        data = JSON.parse(rawJson) as InboxEventPayload
      } catch {
        return
      }
      if (data.event === 'new_messages') {
        void refreshInboxList(qc)
        void qc.invalidateQueries({ queryKey: INBOX_COUNTS_KEY })
        void qc.invalidateQueries({ queryKey: INBOX_SOURCES_KEY })
        void qc.invalidateQueries({ queryKey: ['home-inbox'] })
        if ((data.new_count ?? 0) > 0) {
          toast.info(`收到 ${data.new_count} 封新邮件`)
        }
      } else if (data.event === 'sync_done' || data.event === 'sync_failed') {
        void qc.invalidateQueries({ queryKey: INBOX_SOURCES_KEY })
      }
    }

    const connect = async () => {
      if (disposed) return
      controller = new AbortController()
      const token = getAccessToken()
      const headers: Record<string, string> = { Accept: 'text/event-stream' }
      if (token) headers.Authorization = `Bearer ${token}`

      try {
        const res = await fetch(`${getApiBaseUrl()}/inbox/events`, {
          headers,
          credentials: 'same-origin',
          signal: controller.signal,
        })
        if (!res.ok || !res.body) throw new Error(`SSE HTTP ${res.status}`)

        backoff = INITIAL_BACKOFF_MS
        const reader = res.body.getReader()
        const decoder = new TextDecoder()
        let buffer = ''

        while (!disposed) {
          const { value, done } = await reader.read()
          if (done) break
          buffer += decoder.decode(value, { stream: true })
          const blocks = buffer.split('\n\n')
          buffer = blocks.pop() ?? ''

          for (const block of blocks) {
            const rawData = extractInboxEventData(block)
            if (rawData) handleEvent(rawData)
          }
        }
      } catch {
        // 断线/中止静默退避，不弹错误 toast 打扰律师
      }

      if (!disposed) {
        const delay = backoff
        backoff = Math.min(backoff * 2, MAX_BACKOFF_MS)
        timer = window.setTimeout(() => {
          void connect()
        }, delay)
      }
    }

    void connect()

    return () => {
      disposed = true
      controller?.abort()
      if (timer != null) window.clearTimeout(timer)
    }
  }, [enabled, qc])
}
