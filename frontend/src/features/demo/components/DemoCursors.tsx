/**
 * 合成光标层：`pointer-events: none`，只负责“看起来有人在操作”。
 *
 * 真正的点击由引擎派发到目标元素（`engine/dom.ts`）；这里的光标不参与命中，
 * 所以观众用键盘 Tab、或演示中途接管手点，都不会被这层挡住。
 */

import { forwardRef, useCallback, useImperativeHandle, useRef } from 'react'

import { DEMO_ACTORS, type ActorId } from '../types'
import { tween, type CursorsApi } from '../engine/cursors'
import { prefersReducedMotion } from '../engine/dom'
import { cn } from '@/lib/utils'

interface CursorState {
  x: number
  y: number
  visible: boolean
}

export const DemoCursors = forwardRef<CursorsApi, { actors: ActorId[] }>(function DemoCursors({ actors }, ref) {
  const nodes = useRef(new Map<ActorId, HTMLDivElement>())
  const pos = useRef(new Map<ActorId, CursorState>())
  const dir = useRef(new Map<ActorId, number>())

  const ensure = useCallback((actor: ActorId): CursorState => {
    let st = pos.current.get(actor)
    if (!st) {
      st = { x: window.innerWidth * 0.42, y: window.innerHeight * 0.42, visible: false }
      pos.current.set(actor, st)
    }
    return st
  }, [])

  const apply = useCallback(
    (actor: ActorId) => {
      const st = ensure(actor)
      const el = nodes.current.get(actor)
      if (!el) return
      el.style.transform = `translate3d(${st.x}px, ${st.y}px, 0)`
      el.style.opacity = st.visible ? '1' : '0'
    },
    [ensure],
  )

  useImperativeHandle(
    ref,
    (): CursorsApi => ({
      move: async (actor, x, y, ms = 520) => {
        const st = ensure(actor)
        st.visible = true
        if (prefersReducedMotion()) {
          st.x = x
          st.y = y
          apply(actor)
          return
        }
        const from = { x: st.x, y: st.y }
        const d = dir.current.get(actor) ?? 1
        dir.current.set(actor, -d)
        await tween(from, { x, y }, ms, (p) => {
          st.x = p.x
          st.y = p.y
          apply(actor)
        }, d)
      },
      press: async (actor) => {
        const el = nodes.current.get(actor)
        if (!el) return
        el.classList.add('is-press')
        await new Promise((r) => window.setTimeout(r, 180))
        el.classList.remove('is-press')
      },
      setTyping: (actor, typing) => {
        nodes.current.get(actor)?.classList.toggle('is-typing', typing)
      },
      show: (actor, x, y) => {
        const st = ensure(actor)
        if (x != null) st.x = x
        if (y != null) st.y = y
        st.visible = true
        apply(actor)
      },
      hide: (actor) => {
        const st = ensure(actor)
        st.visible = false
        apply(actor)
      },
    }),
    [apply, ensure],
  )

  return (
    <div aria-hidden="true" className="pointer-events-none fixed inset-0 z-[90] overflow-hidden">
      {actors.map((actor) => {
        const a = DEMO_ACTORS[actor]
        return (
          <div
            key={actor}
            ref={(el) => {
              if (el) {
                nodes.current.set(actor, el)
                apply(actor)
              } else {
                nodes.current.delete(actor)
              }
            }}
            className={cn('demo-cursor', 'absolute left-0 top-0')}
            style={{ color: a.color }}
          >
            <svg width="22" height="22" viewBox="0 0 24 24" className="demo-cursor-arrow drop-shadow-sm">
              <path d="M4 2.5 20 12l-7.2 1.2L9 20.5 4 2.5Z" fill="currentColor" stroke="white" strokeWidth="1.2" />
            </svg>
            <span
              className="demo-cursor-label ml-4 mt-3 inline-block max-w-[180px] truncate rounded-[6px] px-1.5 text-[11px] font-semibold text-white"
              style={{ backgroundColor: a.color }}
            >
              {a.name}
            </span>
            <span className="demo-cursor-ripple" style={{ borderColor: a.color }} />
          </div>
        )
      })}
    </div>
  )
})
