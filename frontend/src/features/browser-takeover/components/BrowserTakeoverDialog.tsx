/**
 * 远程浏览器接管弹窗（可复用）。
 *
 * 只负责「接管的交互外壳」：把后端的 JPEG 帧铺成一张可点击/可滚轮/可打字的画布，
 * 并把鼠标与键盘事件换算成 `TakeoverInput` 发给服务端。会话生命周期（启动/长轮询/
 * 关闭）全部在 `useTakeoverSession` 里，本组件不直接碰轮询。
 *
 * 坐标换算：`getBoundingClientRect()` 量到的是 `<img>` 盒子外框；`object-contain` 在
 * 非等比容器里会留白，直接拿 rect.width 当分母会偏，所以按 width/height 与 rect
 * 的比例先算出真实画面矩形（letterbox 内缩）再线性映射并夹到 [0, width-1]。
 *
 * Escape 键：交给 radix 弹窗自己处理（关闭弹窗），不往远端发 key——否则用户想关窗
 * 却给页面按了个 Escape。其余命名键 + 单字符 + Ctrl/Meta 组合（Control+a）发给后端。
 *
 * 滚轮：React 的 onWheel 是 passive 监听没法 preventDefault（外层会滚），所以
 * 用 ref + `addEventListener('wheel', ..., { passive: false })`，与 CopilotPanel 同口径。
 */

import { useCallback, useEffect, useRef, useState, type KeyboardEvent, type MouseEvent } from 'react'

import { ErrorBlock, LoadingBlock } from '@/components/shared/AsyncState'
import { StatusBadge, type Tone } from '@/components/shared/StatusBadge'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'

import { useTakeoverSession, type TakeoverState } from '../hooks/use-takeover-session'

/** 后端 `normalize_key` 认的命名键（Escape 除外，留给 radix 关弹窗） */
const NAMED_KEYS = new Set([
  'Enter',
  'Tab',
  'Backspace',
  'Delete',
  'ArrowUp',
  'ArrowDown',
  'ArrowLeft',
  'ArrowRight',
  'Home',
  'End',
  'PageUp',
  'PageDown',
])

const MOVE_THROTTLE_MS = 80

const STATE_LABEL: Record<TakeoverState, string> = {
  idle: '未开始',
  starting: '正在启动',
  running: '接管中',
  failed: '启动失败',
  closed: '已结束',
}

const STATE_TONE: Record<TakeoverState, Tone> = {
  idle: 'neutral',
  starting: 'blue',
  running: 'green',
  failed: 'red',
  closed: 'neutral',
}

/**
 * 把键盘事件映射成后端 `normalize_key` 认得的键名。
 * 返回 null = 不转发给远端（Escape 留给 radix 关弹窗、Alt 组合/纯修饰键等）。
 */
function mapKeyEvent(e: KeyboardEvent): string | null {
  if (e.key === 'Escape') return null
  const mod = e.ctrlKey || e.metaKey
  if (mod && !e.altKey && e.key.length === 1) {
    const ch = e.key.toLowerCase()
    if (ch >= 'a' && ch <= 'z') return `Control+${ch}`
    return null
  }
  if (e.altKey) return null
  if (NAMED_KEYS.has(e.key)) return e.key
  if (!mod && e.key.length === 1) return e.key
  return null
}

/** 把鼠标 client 坐标换算成原页面坐标（考虑 object-contain 留白并夹到页面范围） */
function mapToPageCoords(
  box: { left: number; top: number; width: number; height: number },
  client: { x: number; y: number },
  page: { width: number; height: number },
): { x: number; y: number } | null {
  if (box.width <= 0 || box.height <= 0 || page.width <= 0 || page.height <= 0) return null
  const scale = Math.min(box.width / page.width, box.height / page.height)
  const shownW = page.width * scale
  const shownH = page.height * scale
  const offsetX = (box.width - shownW) / 2
  const offsetY = (box.height - shownH) / 2
  const rawX = Math.round((client.x - box.left - offsetX) / scale)
  const rawY = Math.round((client.y - box.top - offsetY) / scale)
  return {
    x: Math.min(Math.max(rawX, 0), page.width - 1),
    y: Math.min(Math.max(rawY, 0), page.height - 1),
  }
}

export function BrowserTakeoverDialog({
  open,
  url,
  sessionId,
  onClose,
  onTitle,
}: {
  open: boolean
  url: string
  /** 接管已存在的会话（后端预建，如申请开票预填会话）；有值时不再 startTakeoverSession */
  sessionId?: string | null
  onClose: () => void
  onTitle?: (title: string) => void
}) {
  const { state, frameSrc, width, height, title, error, sendInput, close, restart } =
    useTakeoverSession({ open, url, sessionId, onTitle })
  const attached = Boolean((sessionId ?? '').trim())
  const [text, setText] = useState('')
  const imgRef = useRef<HTMLImageElement | null>(null)
  const stageRef = useRef<HTMLDivElement | null>(null)
  const lastMoveRef = useRef(0)

  const handleClose = useCallback(() => {
    void close()
    setText('')
    onClose()
  }, [close, onClose])

  useEffect(() => {
    if (!open) setText('')
  }, [open])

  // 滚轮走原生 listener（passive: false）才能 preventDefault 阻止弹窗底层滚动
  const ready = state === 'running'
  useEffect(() => {
    const el = stageRef.current
    if (!ready || !el) return
    const onWheel = (e: WheelEvent) => {
      e.preventDefault()
      void sendInput({ action: 'wheel', delta_y: Math.round(e.deltaY) })
    }
    el.addEventListener('wheel', onWheel, { passive: false })
    return () => el.removeEventListener('wheel', onWheel)
  }, [ready, sendInput])

  const coordsFromEvent = useCallback(
    (e: MouseEvent): { x: number; y: number } | null => {
      const img = imgRef.current
      if (!img || !width || !height) return null
      return mapToPageCoords(
        img.getBoundingClientRect(),
        { x: e.clientX, y: e.clientY },
        { width, height },
      )
    },
    [width, height],
  )

  const handleClick = useCallback(
    (e: MouseEvent) => {
      const coords = coordsFromEvent(e)
      if (!coords) return
      void sendInput({ action: 'click', x: coords.x, y: coords.y, button: 'left' })
    },
    [coordsFromEvent, sendInput],
  )

  const handleMove = useCallback(
    (e: MouseEvent) => {
      const now = Date.now()
      if (now - lastMoveRef.current < MOVE_THROTTLE_MS) return
      const coords = coordsFromEvent(e)
      if (!coords) return
      lastMoveRef.current = now
      void sendInput({ action: 'move', x: coords.x, y: coords.y })
    },
    [coordsFromEvent, sendInput],
  )

  const handleKeyDown = useCallback(
    (e: KeyboardEvent<HTMLDivElement>) => {
      if (e.target instanceof HTMLInputElement) return
      const key = mapKeyEvent(e)
      if (!key) return
      e.preventDefault()
      void sendInput({ action: 'key', key })
    },
    [sendInput],
  )

  const handleSendText = useCallback(() => {
    if (!text) return
    void sendInput({ action: 'text', text })
    setText('')
  }, [sendInput, text])

  return (
    <Dialog open={open} onOpenChange={(next) => (!next ? handleClose() : undefined)}>
      <DialogContent className="flex max-h-[calc(var(--app-vh)*94)] w-[min(900px,96vw)] flex-col gap-3 overflow-hidden p-0 sm:max-w-[min(900px,96vw)]">
        <DialogHeader className="flex-row items-center gap-3 border-b border-border px-4 py-3 text-left">
          <div className="min-w-0 flex-1">
            <DialogTitle className="flex items-center gap-2">
              远程浏览器接管
              <StatusBadge tone={STATE_TONE[state]}>{STATE_LABEL[state]}</StatusBadge>
            </DialogTitle>
            <DialogDescription className="truncate text-meta">
              {title ? `${title} · ` : ''}
              {url || (attached ? '远程接管会话' : '')}
            </DialogDescription>
          </div>
          <Button variant="outline" size="sm" onClick={handleClose}>
            结束接管
          </Button>
        </DialogHeader>

        <div className="flex min-h-0 flex-1 flex-col gap-3 px-4 pb-4">
          {state === 'starting' && (
            <LoadingBlock text="正在启动远程浏览器…" size="sm" className="py-16" />
          )}

          {state === 'failed' && (
            <ErrorBlock
              error={error ?? '启动接管失败，请重试'}
              onRetry={restart}
              retryText="重试"
              fallback="启动接管失败，请重试"
              className="my-8"
            />
          )}

          {state === 'closed' && (
            <p role="status" className="py-12 text-center text-small text-muted-foreground">
              接管会话已结束。
            </p>
          )}

          {state === 'idle' && (
            <p role="status" className="py-12 text-center text-small text-muted-foreground">
              未开始接管。
            </p>
          )}

          {ready && (
            <>
              <div
                ref={stageRef}
                role="application"
                aria-label="远程浏览器交互区"
                tabIndex={0}
                onKeyDown={handleKeyDown}
                className="min-h-0 flex-1 overflow-hidden rounded-card border border-border bg-muted outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                {frameSrc ? (
                  <img
                    ref={imgRef}
                    src={frameSrc}
                    alt="远程浏览器画面"
                    draggable={false}
                    onClick={handleClick}
                    onMouseMove={handleMove}
                    className="block max-h-[calc(var(--app-vh)*60)] w-full cursor-crosshair object-contain select-none"
                  />
                ) : (
                  <LoadingBlock text="等待远程画面…" size="sm" className="py-16" />
                )}
              </div>

              <div className="flex items-center gap-2">
                <Input
                  aria-label="发送文字到远程页面"
                  placeholder="输入文字后发送到页面"
                  value={text}
                  onChange={(e) => setText(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') {
                      e.preventDefault()
                      handleSendText()
                    }
                  }}
                />
                <Button size="sm" onClick={handleSendText} disabled={!text}>
                  发送文字
                </Button>
              </div>
              <p className="text-meta text-muted-foreground">
                点击画面发送鼠标点击；滚轮滚动页面；聚焦画面后键盘输入可用（含 Ctrl+A 等组合键）。
                Escape 会关闭本弹窗并结束接管。
              </p>
            </>
          )}
        </div>
      </DialogContent>
    </Dialog>
  )
}
