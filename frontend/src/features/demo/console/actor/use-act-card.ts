/**
 * 幕前过场卡的「闸门」：卡在不在屏上、什么时候放行。
 *
 * ## 为什么单独一个 hook
 *
 * 1. `useActor.ts` 已经贴着 450 行硬红线（前端规模红线），而「过场卡」正好是一条独立的
 *    关注点边界：它只回答两个问题——**现在挡不挡路**、**谁放行**。
 * 2. 三个读者都需要「此刻在不在卡上」这一个布尔：`playAct` 要 `await` 它、
 *    `next`（▶ 键）要用它把「开始」和「换幕」区分开、`pointerdown/pointermove` 要用它
 *    决定这一下鼠标算不算「人接管」。放在一起才不会各写一份判定（双份真相）。
 *
 * ## 两条语义（改了现场就出问题）
 *
 * - **`dismiss` 幂等**：`playAct` 是 `await` 这个回调的，发两次剧本就往下跑两拍；
 * - **`show` 返回的 promise 一定会被放掉**：上一张卡还没散场就被新一轮 ▶ 顶掉时，
 *   先把旧的那个 await 放掉，不留悬挂 promise（否则上一幕永远停在卡上）。
 */

import { useCallback, useEffect, useRef, useState, type RefObject } from 'react'

import { pacedMs } from '../demo-mode'
import type { ActCardSpec } from './cards'

/**
 * 过场卡**自动散场**的时长（正常速度；演示栈上再乘一次倍速 → 1.2s）。
 *
 * 为什么要有自动散场（2026-12-04 用户实指「播放键不灵敏、点了重置后要点很多次」）：
 * 卡是这一幕自己的开场帧，但它会**吞掉一次 ▶**——按一下只散场、不换幕，观感就是
 * "点了没反应"。一场 6 幕下来主持人要多按 6 次，还容易在卡上狂点。
 * 现在卡亮起后自动放行，▶ 恢复成「一按就演这一幕」；想多看一会儿卡就点它（点击仍立刻散场）。
 */
const ACT_CARD_AUTO_DISMISS_MS = 2400

export interface ActCardGate {
  /** 当前亮着的卡；null = 不在卡上（没登记的幕照旧直接开演） */
  card: ActCardSpec | null
  /** 同步副本：给挂在 window 上的监听器读（读 state 会因依赖变化反复重挂监听器） */
  cardRef: RefObject<ActCardSpec | null>
  /** 散场（幂等） */
  dismiss: () => void
  /** 亮卡，并在散场时 resolve */
  show: (spec: ActCardSpec) => Promise<void>
}

export function useActCard(): ActCardGate {
  const [card, setCard] = useState<ActCardSpec | null>(null)
  const cardRef = useRef<ActCardSpec | null>(null)
  const resolveRef = useRef<(() => void) | null>(null)
  const timerRef = useRef<number | null>(null)

  const clearTimer = useCallback(() => {
    if (timerRef.current !== null) {
      window.clearTimeout(timerRef.current)
      timerRef.current = null
    }
  }, [])

  const dismiss = useCallback(() => {
    clearTimer()
    const resolve = resolveRef.current
    resolveRef.current = null
    cardRef.current = null
    setCard(null)
    resolve?.()
  }, [clearTimer])

  const show = useCallback(
    (spec: ActCardSpec) => {
      return new Promise<void>((resolve) => {
        // 上一张还没散场就被顶掉：先放掉旧的 await
        resolveRef.current?.()
        resolveRef.current = resolve
        cardRef.current = spec
        setCard(spec)
        // 自动散场：一次 ▶ 就够演完这一幕（点击卡仍可提前散场）
        clearTimer()
        timerRef.current = window.setTimeout(() => dismissRef.current(), pacedMs(ACT_CARD_AUTO_DISMISS_MS))
      })
    },
    [clearTimer],
  )

  // dismiss 定义在上面、show 要用它 → 用 ref 取最新引用，避免把 dismiss 塞进 show 依赖造成循环
  const dismissRef = useRef<() => void>(() => {})
  useEffect(() => {
    dismissRef.current = dismiss
  }, [dismiss])
  useEffect(() => clearTimer, [clearTimer])

  return { card, cardRef, dismiss, show }
}
