import { Pause, Play, RotateCcw, SkipForward, X } from 'lucide-react'

import { cn } from '@/lib/utils'

const SPEEDS = [0.5, 1, 1.5, 2]

export function DemoHud({
  status,
  mode,
  beatTitle,
  beatIndex,
  totalBeats,
  progress,
  speed,
  error,
  onToggle,
  onSpeed,
  onSkip,
  onExit,
  onRestart,
}: {
  status: string
  mode: 'auto' | 'guide'
  beatTitle: string
  beatIndex: number
  totalBeats: number
  progress: number
  speed: number
  error: string
  onToggle: () => void
  onSpeed: (v: number) => void
  onSkip: () => void
  onExit: () => void
  /** 播完后重播（整页重置，演示状态比补丁式 reset 可靠） */
  onRestart?: () => void
}) {
  const playing = status === 'playing'
  return (
    <div className="fixed bottom-5 left-1/2 z-[92] w-[min(760px,92vw)] -translate-x-1/2">
      {error && (
        <div className="mb-2 rounded-card border border-status-red/40 bg-status-red-bg px-3 py-2 text-small text-status-red-fg">
          演示中断：{error}
        </div>
      )}
      <div className="flex items-center gap-3 rounded-pill border border-white/10 bg-foreground px-3 py-2 text-background shadow-md">
        <button
          type="button"
          onClick={status === 'done' && onRestart ? onRestart : onToggle}
          aria-label={status === 'done' ? '重播' : playing ? '暂停' : '继续'}
          className="grid size-8 place-items-center rounded-full bg-white/10 hover:bg-white/20"
        >
          {status === 'done' ? <RotateCcw className="size-3.5" /> : playing ? <Pause className="size-3.5" /> : <Play className="size-3.5" />}
        </button>
        <div className="min-w-0 flex-1">
          <div className="flex items-baseline gap-2 text-meta">
            <span className="rounded-full bg-white/15 px-1.5 text-micro font-semibold">
              {mode === 'guide' ? '引导' : '播放'}
            </span>
            <span className="font-semibold">
              第 {Math.min(beatIndex + 1, totalBeats)}/{totalBeats} 幕
            </span>
            <span className="truncate text-white/60">{beatTitle}</span>
          </div>
          <div className="mt-1 h-[3px] overflow-hidden rounded-full bg-white/15">
            <div className="h-full rounded-full bg-white/80 transition-[width] duration-300" style={{ width: `${Math.round(progress * 100)}%` }} />
          </div>
        </div>
        <div className="flex items-center gap-1">
          {SPEEDS.map((s) => (
            <button
              key={s}
              type="button"
              onClick={() => onSpeed(s)}
              className={cn(
                'rounded-full px-1.5 py-0.5 text-micro tabular-nums',
                speed === s ? 'bg-white text-foreground' : 'text-white/60 hover:text-white',
              )}
            >
              {s}x
            </button>
          ))}
        </div>
        {status !== 'done' && (
          <button
            type="button"
            onClick={onSkip}
            aria-label="跳过本幕"
            className="grid size-7 place-items-center rounded-full text-white/60 hover:bg-white/10 hover:text-white"
          >
            <SkipForward className="size-3.5" />
          </button>
        )}
        <button
          type="button"
          onClick={onExit}
          aria-label="退出演示"
          className="grid size-7 place-items-center rounded-full text-white/60 hover:bg-white/10 hover:text-white"
        >
          <X className="size-3.5" />
        </button>
      </div>
    </div>
  )
}
