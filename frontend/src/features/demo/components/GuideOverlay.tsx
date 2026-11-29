/**
 * 引导模式的「聚光灯 + 提示卡」。
 *
 * 只做视觉：真正的点击穿透到目标元素（覆盖层 `pointer-events:none`，只有提示卡上的
 * 两个按钮可点）。这样用户点的是**真按钮**，不是被引擎代劳。
 */

import { useEffect, useState } from 'react'

import type { GuideState } from '../engine/use-demo-player'

export function GuideOverlay({
  guide,
  onSkip,
  onFill,
}: {
  guide: GuideState | null
  onSkip: () => void
  onFill: () => void
}) {
  const [rect, setRect] = useState<DOMRect | null>(null)

  useEffect(() => {
    if (!guide) {
      setRect(null)
      return
    }
    const update = () => {
      const el = document.querySelector<HTMLElement>(`[data-demo="${CSS.escape(guide.target)}"]`)
      setRect(el ? el.getBoundingClientRect() : null)
    }
    update()
    const timer = window.setInterval(update, 400)
    window.addEventListener('scroll', update, true)
    window.addEventListener('resize', update)
    return () => {
      window.clearInterval(timer)
      window.removeEventListener('scroll', update, true)
      window.removeEventListener('resize', update)
    }
  }, [guide])

  if (!guide || !rect) return null
  const pad = 6
  const top = Math.min(window.innerHeight - 150, rect.bottom + 10)
  const left = Math.max(12, Math.min(window.innerWidth - 360, rect.left))
  return (
    <div aria-hidden={false} className="pointer-events-none fixed inset-0 z-[91]">
      <div
        className="absolute rounded-[10px] border-2 border-status-blue/80 transition-all duration-150"
        style={{
          left: rect.left - pad,
          top: rect.top - pad,
          width: rect.width + pad * 2,
          height: rect.height + pad * 2,
          boxShadow: '0 0 0 9999px rgba(0,0,0,.28)',
        }}
      />
      <div
        role="dialog"
        aria-label="引导提示"
        data-guide-target={guide.target}
        data-guide-kind={guide.kind}
        className="pointer-events-auto absolute w-[340px] rounded-[10px] border border-border bg-card p-3 shadow-xl"
        style={{ left, top }}
      >
        <div className="text-[10.5px] font-semibold tracking-[0.08em] text-status-blue">
          引导模式 · {guide.kind === 'type' ? '请在这里输入' : '下一步'}
        </div>
        <p className="mt-1 max-h-[120px] overflow-auto text-[12.5px] leading-[1.6] break-words whitespace-pre-wrap">{guide.hint}</p>
        <div className="mt-2 flex items-center gap-2">
          {guide.kind === 'type' && (
            <button
              type="button"
              onClick={onFill}
              className="inline-flex h-7 items-center rounded-[6px] bg-foreground px-2.5 text-[11.5px] font-semibold text-background hover:opacity-85"
            >
              帮我填
            </button>
          )}
          <button
            type="button"
            onClick={onSkip}
            className="inline-flex h-7 items-center rounded-[6px] border border-border bg-card px-2.5 text-[11.5px] font-[550] text-secondary-foreground hover:bg-secondary"
          >
            跳过这步
          </button>
        </div>
      </div>
    </div>
  )
}
