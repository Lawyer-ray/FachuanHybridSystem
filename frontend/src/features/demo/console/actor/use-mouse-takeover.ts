/**
 * 「真鼠标接管」——一条**策略**，不是编排（所以从 `useActor` 里拆出来）。
 *
 * ## 为什么默认关掉（2026-12-05，主办方现场反馈）
 *
 * 原来位移 > 40px 或按下任意键就把播放暂停。上台上试出来的问题是：
 * 1. **误触就停**：讲台上一只路过的鼠标、或主持人自己手滑，演示就停在半路；
 * 2. **停了回不来**：暂停后按 ▶ 是**往下翻一幕**（`next` 的既定语义，不是续播），
 *    等于误触一下就把这一幕剩下的拍全废掉；
 * 3. 假光标本来就只是「给观众看操作在哪」，它不需要「真人一碰就让位」这个保护。
 *
 * 所以：**默认不听** `pointermove` / `pointerdown`。要恢复（写代码调试时想看「哪里停住了」
 * 挺有用）把 `MOUSE_TAKEOVER` 改回 `true`，本文件其余一字不用动。
 *
 * 脚本自己的点击走 `element.click()`，本来就不会触发 `pointerdown`——即便打开接管，
 * 也不会把「机器自己点的」误判成「人来了」。
 */

import { useEffect, type RefObject } from 'react'

/** 现场开关：默认关闭。改了要重新构建/等 Vite 热更。 */
const MOUSE_TAKEOVER = false

/** 真鼠标位移超过这个距离就认为「人要接手了」（触控板抖动远小于它） */
const INTERRUPT_PX = 40

export interface MouseTakeoverOptions {
  /** 判为「人来了」时做什么（`useActor` 里就是 `pause`） */
  onTakeover: () => void
  /**
   * 这个 ref 非空时不判接管。过场卡在屏上时主持人正要点「开始」，
   * 那一下 `pointerdown` 是操作而不是接管——不豁免的话幕还没开演就被自己暂停了。
   */
  suspended: RefObject<unknown>
}

export function useMouseTakeover({ onTakeover, suspended }: MouseTakeoverOptions): void {
  useEffect(() => {
    if (!MOUSE_TAKEOVER) return
    let last: { x: number; y: number } | null = null

    const onMove = (e: PointerEvent) => {
      if (e.pointerType === 'touch') return
      if (!last) {
        last = { x: e.clientX, y: e.clientY }
        return
      }
      const dist = Math.hypot(e.clientX - last.x, e.clientY - last.y)
      last = { x: e.clientX, y: e.clientY }
      if (suspended.current) return
      if (dist >= INTERRUPT_PX) onTakeover()
    }
    const onDown = () => {
      if (suspended.current) return
      onTakeover()
    }

    window.addEventListener('pointermove', onMove, { passive: true })
    window.addEventListener('pointerdown', onDown, { passive: true })
    return () => {
      window.removeEventListener('pointermove', onMove)
      window.removeEventListener('pointerdown', onDown)
    }
  }, [onTakeover, suspended])
}
