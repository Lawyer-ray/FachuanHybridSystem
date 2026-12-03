/**
 * 全局 4 分 55 秒倒计时（演示计时器）。
 *
 * ## 谁在驱动它
 *
 * **只有一处**：开场介绍页上的「开始」按钮（`startTimerIfIdle()`）。以前还有两条旁路
 * ——「任意点击自动启动」「按回车启动」——现场都会抢在主持人开口前把表跑起来，2026-12-03
 * 按要求统一删掉：**点「开始」才起表**。
 *
 * ## 为什么演示栈上不渲染
 *
 * 演示栈（5095/5092）右下角只有一簇控件：`actor/ActsCapsule`。数字、速度、光标开关
 * 全在那条胶囊里，本组件只保留计时状态与「隐藏 / 重置」逻辑；非演示栈仍然自己画一条。
 */
import { useEffect, useState } from 'react'

import { Eye, EyeOff, RotateCcw, Timer } from 'lucide-react'

import { cn } from '@/lib/utils'

import { DEMO_COUNTDOWN_SECONDS, countdownState, getTimerStartedAt, isDemoStack, resetTimer, setTimerHidden } from './demo-mode'

function formatCountdown(remainingSeconds: number): string {
  const negative = remainingSeconds < 0
  const abs = Math.abs(remainingSeconds)
  const mm = Math.floor(abs / 60)
  const ss = abs % 60
  return `${negative ? '-' : ''}${String(mm).padStart(2, '0')}:${String(ss).padStart(2, '0')}`
}

export function DemoCountdownOverlay() {
  const [startedAt, setStartedAt] = useState<number | null>(getTimerStartedAt)
  const [nowMs, setNowMs] = useState(() => Date.now())
  const [hidden, setHidden] = useState(() => {
    try {
      return window.localStorage.getItem('fachuan.demo.timer.hidden') === '1'
    } catch {
      return false
    }
  })

  // 每 500ms 对一次表：表是从 localStorage 的起点算的，跨标签页也一致
  useEffect(() => {
    const id = window.setInterval(() => {
      setStartedAt(getTimerStartedAt())
      setNowMs(Date.now())
    }, 500)
    return () => window.clearInterval(id)
  }, [])

  const elapsedSeconds = startedAt === null ? 0 : Math.floor((nowMs - startedAt) / 1000)
  const remaining = DEMO_COUNTDOWN_SECONDS - elapsedSeconds
  const warn = remaining <= 30 && remaining > 10
  const urgent = remaining <= 10

  // 演示栈：数字在胶囊里，这里什么都不画
  if (isDemoStack()) return null

  const handleToggleHidden = () => {
    const next = !hidden
    setTimerHidden(next)
    setHidden(next)
  }

  const handleReset = () => {
    resetTimer()
    setStartedAt(null)
    setNowMs(Date.now())
  }

  if (hidden) {
    return (
      <div data-demo-timer-root="1" className="fixed right-4 bottom-4 z-[110]">
        <button
          type="button"
          onClick={handleToggleHidden}
          aria-label={`显示 ${formatCountdown(countdownState().remaining)} 倒计时`}
          className="grid size-8 place-items-center rounded-full border border-border bg-card/95 text-muted-foreground shadow-lg backdrop-blur hover:text-foreground"
        >
          <Eye className="size-3.5" />
        </button>
      </div>
    )
  }

  return (
    <div
      data-demo-timer-root="1"
      role="region"
      aria-label="演示倒计时"
      className={cn(
        'fixed right-4 bottom-4 z-[110] flex items-center gap-2 rounded-full border px-3 py-1.5 shadow-xl backdrop-blur transition-colors',
        urgent
          ? 'border-status-red bg-status-red text-white'
          : warn
            ? 'border-status-yellow bg-status-yellow-bg text-foreground'
            : 'border-border bg-foreground/95 text-background',
      )}
    >
      <Timer className={cn('size-3.5 shrink-0', startedAt !== null && !urgent && 'animate-pulse')} />
      <span className="font-mono text-[15px] font-bold tracking-tight tabular-nums">{formatCountdown(remaining)}</span>
      <span className={cn('text-[10px]', urgent ? 'text-white/85' : warn ? 'text-foreground/70' : 'text-background/55')}>
        {startedAt === null ? '点「开始」计时' : remaining < 0 ? '已超时' : '倒计时'}
      </span>

      <button
        type="button"
        onClick={handleReset}
        title="重置 4:55 倒计时"
        aria-label="重置倒计时"
        className="grid size-6 place-items-center rounded-full opacity-75 hover:bg-white/15 hover:opacity-100"
      >
        <RotateCcw className="size-3" />
      </button>

      <button
        type="button"
        onClick={handleToggleHidden}
        title="隐藏倒计时"
        aria-label="隐藏倒计时"
        className="grid size-6 place-items-center rounded-full opacity-75 hover:bg-white/15 hover:opacity-100"
      >
        <EyeOff className="size-3" />
      </button>
    </div>
  )
}
