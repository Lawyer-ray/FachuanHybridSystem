/**
 * 演示用的**假光标**：一个会飞的圆点 + 点击涟漪。
 *
 * 为什么要有它：浏览器无法移动系统鼠标指针，评委看到「页面自己变了」会以为是录像。
 * 画一个克制的小圆点，点击时荡一圈涟漪，画面就有了「有个东西在操作」的因果感。
 *
 * 为什么是纯视觉：它 `pointer-events: none`，不拦任何真实鼠标事件——主办方随时可以
 * 自己上手点，光标该飞还飞（飞与点是两条互不相干的路）。
 *
 * 为什么不画「手」：画手必然像 cue 提示器或录屏回放，反而是扣分项；圆点 + 涟漪足够。
 */

import { useEffect, useRef, useState } from 'react'

import { cn } from '@/lib/utils'

import type { DragGhost } from './useActor'
import type { ActorCursorState } from './types'

export function ActorCursor({ cursor, hidden, ghost }: { cursor: ActorCursorState; hidden: boolean; ghost: DragGhost }) {
  const [ripples, setRipples] = useState<number[]>([])
  const lastPulse = useRef(cursor.pulse)

  useEffect(() => {
    if (cursor.pulse === lastPulse.current) return
    lastPulse.current = cursor.pulse
    const id = cursor.pulse
    setRipples((prev) => [...prev.slice(-3), id])
    // 涟漪只活 700ms：留痕会让画面像「点了一堆」而不是「刚点了一下」
    const timer = window.setTimeout(() => setRipples((prev) => prev.filter((r) => r !== id)), 700)
    return () => window.clearTimeout(timer)
  }, [cursor.pulse])

  if (hidden) return null

  return (
    <div className="pointer-events-none fixed inset-0 z-[125]" aria-hidden data-demo-actor-cursor>
      <div
        // 只动 transform（合成层内跑，不掉帧）；780ms + 轻微回弹的曲线，比匀速/线性"飞线"
        // 更像一只手在移动。will-change 提前把层提起来，投影仪 60Hz 上不会抖。
        className="absolute size-3 -translate-x-1/2 -translate-y-1/2 rounded-full bg-foreground shadow-[0_0_0_2px_rgba(255,255,255,0.9),0_2px_6px_rgba(0,0,0,0.35)] will-change-transform"
        style={{
          transform: `translate3d(${cursor.x}px, ${cursor.y}px, 0) translate(-50%, -50%) scale(${ripples.length ? 0.92 : 1})`,
          transition: 'transform 780ms cubic-bezier(0.2, 0.9, 0.2, 1)',
        }}
      />
      {/* 拖拽中的文件卡片：跟着光标走，落点后淡出。纯装饰，真上传在 useActor 里 */}
      <div
        className={cn(
          'absolute flex items-center gap-1.5 rounded-lg border border-border bg-card px-2 py-1 text-[11px] font-medium text-foreground shadow-lg',
          'transition-[opacity,transform] duration-300 ease-out',
          ghost.active ? 'opacity-100' : 'pointer-events-none opacity-0',
        )}
        style={{ left: cursor.x + 14, top: cursor.y + 12, transform: 'scale(1)' }}
      >
        <span className="rounded bg-status-red/15 px-1 py-0.5 text-[9px] font-bold text-status-red">PDF</span>
        <span className="max-w-[180px] truncate">{ghost.label}</span>
      </div>
      {ripples.map((id) => (
        <span
          key={id}
          className={cn(
            'absolute size-10 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-foreground/50',
            'animate-[demo-actor-ping_700ms_ease-out_forwards]',
          )}
          style={{ left: cursor.x, top: cursor.y }}
        />
      ))}
    </div>
  )
}
