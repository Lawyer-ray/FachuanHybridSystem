/**
 * 画中画：**第二个真实 DS 客户端**（演示身份 Somchai），与主窗同一个 document key。
 *
 * 这里不是视频、不是假光标：它是一个同源的 `/demo/cn-th/peer` 页面，里面挂着
 * 另一个 `OfficeView`。主窗通过 `postMessage` 让它落笔，DS 会把它当真实协作者。
 */

import { forwardRef, useEffect, useImperativeHandle, useRef, useState } from 'react'

import { DEMO_ACTORS } from '../types'

export interface PeerApi {
  send: (action: string, payload?: Record<string, unknown>) => void
}

export const PeerWindow = forwardRef<
  PeerApi,
  { sid: string; open: boolean; onClose: () => void; onReady?: () => void; onError?: () => void }
>(function PeerWindow({ sid, open, onClose, onReady, onError }, ref) {
    const frame = useRef<HTMLIFrameElement>(null)
    const [status, setStatus] = useState<'connecting' | 'ready' | 'error'>('connecting')

    useImperativeHandle(ref, () => ({
      send: (action, payload) => {
        frame.current?.contentWindow?.postMessage({ source: 'demo-host', action, payload }, window.location.origin)
      },
    }))

    useEffect(() => {
      function onMessage(e: MessageEvent) {
        if (e.origin !== window.location.origin) return
        const d = e.data as { source?: string; type?: string }
        if (d?.source !== 'demo-peer') return
        if (d.type === 'ready') {
          setStatus('ready')
          onReady?.()
        }
        if (d.type === 'error') {
          setStatus('error')
          onError?.()
        }
      }
      window.addEventListener('message', onMessage)
      return () => window.removeEventListener('message', onMessage)
    }, [onReady, onError])

    if (!open) return null
    const a = DEMO_ACTORS.somchai
    return (
      <aside
        data-demo="peer-window"
        className="fixed bottom-[86px] right-6 z-[88] w-[460px] overflow-hidden rounded-[12px] border border-border bg-card shadow-xl"
      >
        <header className="flex items-center gap-2 border-b border-border-light px-3 py-2">
          <span className="grid size-5 place-items-center rounded-full text-[10px] font-bold text-white" style={{ backgroundColor: a.color }}>
            S
          </span>
          <div className="min-w-0 flex-1">
            <div className="truncate text-[12px] font-semibold">Somchai · 曼谷</div>
            <div className="text-[10px] text-muted-foreground">
              {status === 'ready' ? '已连接 · 同一份文档' : status === 'error' ? '连接失败 · 可关闭重试' : '正在连接…'}
            </div>
          </div>
          <span
            className={
              status === 'ready'
                ? 'rounded-[5px] bg-status-green-bg px-1.5 text-[10px] font-semibold text-status-green'
                : status === 'error'
                  ? 'rounded-[5px] bg-status-red-bg px-1.5 text-[10px] font-semibold text-status-red'
                  : 'rounded-[5px] bg-status-yellow-bg px-1.5 text-[10px] font-semibold text-status-yellow'
            }
          >
            {status === 'ready' ? '在线' : status === 'error' ? '失败' : '连接中'}
          </span>
          <button type="button" onClick={onClose} aria-label="关闭画中画" className="grid size-6 place-items-center rounded-[6px] text-muted-foreground hover:bg-secondary">
            ×
          </button>
        </header>
        <div className="h-[300px] bg-[#f6f6f7]">
          <iframe
            ref={frame}
            title="Somchai 的编辑器"
            src={`/demo/cn-th/peer?sid=${encodeURIComponent(sid)}`}
            className="size-full border-0"
          />
        </div>
      </aside>
    )
  },
)
