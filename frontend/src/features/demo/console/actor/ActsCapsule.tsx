/**
 * 右下角的小胶囊：**按一下演下一幕**。
 *
 * 为什么不做成控制台/站表：主办方明确说「导航看起来太假」。所以这里只有一个胶囊 +
 * 一行提示，不列站表、不露讲稿；台上看不出是演示系统，只看得出「点了下一步」。
 *
 * 位置与层级：贴在 4:55 倒计时的上方（倒计时 bottom-4，高约 40px，两者错开 56px）。
 * z-index 必须比倒计时（`z-[110]`）、比预处理阅读器那层 `fixed z-[80]` 都高：
 * 实测第一次写成 `z-[65]` 时，胶囊在预处理页被阅读器整层盖住——DOM 在、坐标对、
 * `visibility: visible`，就是看不见（`elementFromPoint` 命中的是阅读器的 aside）。
 * 这种「存在但不可见」最难查，所以这里留一行把它钉死。
 */

import { useEffect, useState } from 'react'

import { Gauge, MousePointerClick, Play, RotateCcw, Timer } from 'lucide-react'

import { cn } from '@/lib/utils'

import { DEMO_COUNTDOWN_SECONDS, countdownState, resetCountdown } from '../demo-mode'
import type { ActorPhase } from './useActor'

const SPEEDS = [0.75, 1, 1.5] as const

export interface ActsCapsuleProps {
  actNo: number
  total: number
  title: string
  phase: ActorPhase
  note: string
  speed: number
  cursorHidden: boolean
  onNext: () => void
  onRestart: () => void
  onSpeed: (v: number) => void
  onToggleCursor: () => void
}

export function ActsCapsule(props: ActsCapsuleProps) {
  const { actNo, total, title, phase, note, speed, cursorHidden } = props
  // 倒计时并进同一条：演示栈上原来有两条悬浮控件（胶囊 + 倒计时条），
  // 视觉上很突兀。现在数字由这里画，DemoCountdownOverlay 只保留空格/启动逻辑不画条。
  const [remaining, setRemaining] = useState(() => countdownState().remaining)
  useEffect(() => {
    const timer = window.setInterval(() => setRemaining(countdownState().remaining), 500)
    return () => window.clearInterval(timer)
  }, [])
  const over = remaining <= 0
  const mm = Math.floor(Math.abs(remaining) / 60)
  const ss = Math.abs(remaining) % 60
  const clock = `${over ? '-' : ''}${String(mm).padStart(2, '0')}:${String(ss).padStart(2, '0')}`
  const running = phase === 'running'
  const paused = phase === 'paused'
  const label = actNo <= 0 ? '开始演示' : running ? `演 ${actNo}/${total}…` : `下一幕 ${Math.min(actNo + 1, total)}/${total}`

  return (
    <div className="fixed bottom-16 right-4 z-[130] flex max-w-[min(420px,calc(100vw-2rem))] flex-col items-end gap-1.5">
      {note ? (
        <div
          className={cn(
            'max-w-full rounded-lg border px-2.5 py-1.5 text-[11px] leading-snug shadow-sm backdrop-blur',
            paused
              ? 'border-status-yellow/60 bg-status-yellow-bg/90 text-foreground'
              : 'border-border bg-card/95 text-muted-foreground',
          )}
        >
          {note}
        </div>
      ) : null}

      <div className="flex items-center gap-1.5 rounded-full border border-border bg-card/95 px-1.5 py-1 shadow-lg backdrop-blur">
        <button
          type="button"
          onClick={props.onNext}
          className="inline-flex items-center gap-1.5 rounded-full bg-foreground px-3 py-1.5 text-[12px] font-medium text-background transition-opacity hover:opacity-90"
          title={title ? `下一幕：${title}（快捷键 n）` : '开始演示（快捷键 n）'}
        >
          <Play className="size-3.5" aria-hidden />
          {label}
        </button>

        <span className="max-w-[150px] truncate px-1 text-[11px] text-muted-foreground">{actNo > 0 ? title : '按一下开始'}</span>

        <span
          className={cn(
            'inline-flex items-center gap-1 rounded-full px-2 py-1 font-mono text-[12px] font-semibold tabular-nums',
            over ? 'bg-status-red/10 text-status-red' : remaining <= 30 ? 'bg-status-yellow/15 text-foreground' : 'text-muted-foreground',
          )}
          title={over ? '已超时（点旁边的 ↻ 重开计时）' : `剩余 ${clock}（总长 ${DEMO_COUNTDOWN_SECONDS / 60} 分）`}
        >
          <Timer className="size-3.5" aria-hidden />
          {clock}
        </span>

        <button
          type="button"
          onClick={() => props.onSpeed(SPEEDS[(SPEEDS.indexOf(speed as (typeof SPEEDS)[number]) + 1) % SPEEDS.length] ?? 1)}
          className="inline-flex items-center gap-1 rounded-full px-1.5 py-1 text-[11px] text-muted-foreground hover:text-foreground"
          title="切换播放速度"
        >
          <Gauge className="size-3.5" aria-hidden />
          {speed}x
        </button>

        <button
          type="button"
          onClick={props.onToggleCursor}
          className={cn(
            'inline-flex size-6 items-center justify-center rounded-full hover:text-foreground',
            cursorHidden ? 'text-muted-foreground/50' : 'text-muted-foreground',
          )}
          title={cursorHidden ? '显示演示光标' : '隐藏演示光标'}
          aria-label={cursorHidden ? '显示演示光标' : '隐藏演示光标'}
        >
          <MousePointerClick className="size-3.5" aria-hidden />
        </button>

        <button
          type="button"
          onClick={() => { resetCountdown(); props.onRestart() }}
          className="inline-flex size-6 items-center justify-center rounded-full text-muted-foreground hover:text-foreground"
          title="回到第一幕之前"
          aria-label="重来"
        >
          <RotateCcw className="size-3.5" aria-hidden />
        </button>
      </div>
    </div>
  )
}
