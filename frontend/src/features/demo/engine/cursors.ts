/**
 * 合成光标的运行时控制器。
 *
 * 光标层是 `pointer-events: none` 的 fixed 覆盖层；移动用 rAF + 二次贝塞尔，
 * 每帧直接改 transform（不经过 React 协调），所以 60fps 下也不会带着整页重渲。
 */

import type { ActorId } from '../types'

export interface CursorsApi {
  move: (actor: ActorId, x: number, y: number, ms?: number) => Promise<void>
  press: (actor: ActorId) => Promise<void>
  setTyping: (actor: ActorId, typing: boolean) => void
  show: (actor: ActorId, x?: number, y?: number) => void
  hide: (actor: ActorId) => void
}

const easeOutCubic = (t: number) => 1 - Math.pow(1 - t, 3)

/** 两点之间的二次贝塞尔控制点：让光标走一条轻微的弧线，不是直挺挺的直线 */
export function controlPoint(
  from: { x: number; y: number },
  to: { x: number; y: number },
  dir: number,
): { x: number; y: number } {
  const mx = (from.x + to.x) / 2
  const my = (from.y + to.y) / 2
  const dx = to.x - from.x
  const dy = to.y - from.y
  const len = Math.hypot(dx, dy) || 1
  const bend = Math.min(70, len * 0.16) * dir
  return { x: mx - (dy / len) * bend, y: my + (dx / len) * bend }
}

export function bezierAt(
  from: { x: number; y: number },
  ctl: { x: number; y: number },
  to: { x: number; y: number },
  t: number,
): { x: number; y: number } {
  const u = 1 - t
  return {
    x: u * u * from.x + 2 * u * t * ctl.x + t * t * to.x,
    y: u * u * from.y + 2 * u * t * ctl.y + t * t * to.y,
  }
}

export function tween(
  from: { x: number; y: number },
  to: { x: number; y: number },
  ms: number,
  onFrame: (p: { x: number; y: number }) => void,
  dir = 1,
): Promise<void> {
  const ctl = controlPoint(from, to, dir)
  const start = performance.now()
  return new Promise((resolve) => {
    const tick = (now: number) => {
      const t = Math.min(1, (now - start) / Math.max(1, ms))
      onFrame(bezierAt(from, ctl, to, easeOutCubic(t)))
      if (t >= 1) resolve()
      else requestAnimationFrame(tick)
    }
    requestAnimationFrame(tick)
  })
}
