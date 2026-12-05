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
 *
 * ## 卡不会自己消失（零时长契约，2026-12-06 用户二度确认）
 *
 * 这里**不许**再挂任何「N 毫秒后自动散场」的定时器。2026-12-04 曾经加过一个
 * （`pacedMs(2400)` → 演示栈上 1.2s 自动散场，动机是「按了 ▶ 要等卡散场才开演，像点了没反应」），
 * 副作用是用户实指的那句「每一幕进入的时候应该展示 PPT 的，怎么自动跳转到操作播放了」：
 * 点幕次导航「02 立案」→ 卡只闪一下 → 自己切进真机页面并开演，主持人还没开口讲
 * 「以前 / 现在」那两句。他预期的节奏是**停在卡上，点了才切真机**。
 *
 * 卡是这一幕的开场帧，站多久由主持人讲多久决定——这正是 `ActCard.tsx` 头注释里的
 * 硬约束之一（`ActCard.dom.test.tsx` 的「没人点就一直站着」守着组件那一侧，本文件守这一侧，
 * 另见 `use-act-card.dom.test.ts`）。
 *
 * ▶ 在卡上那一按也不需要自动定时器来救：「开始这一幕」本来就等于「散场」——
 * `next()` 见卡在屏上就只 `dismiss`（不换幕），而 `playAct` 的 `await` 一放行就继续跑这一幕的第一拍。
 */

import { useCallback, useRef, useState, type RefObject } from 'react'

import type { ActCardSpec } from './cards'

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

  const dismiss = useCallback(() => {
    const resolve = resolveRef.current
    resolveRef.current = null
    cardRef.current = null
    setCard(null)
    resolve?.()
  }, [])

  const show = useCallback((spec: ActCardSpec) => {
    return new Promise<void>((resolve) => {
      // 上一张还没散场就被顶掉：先放掉旧的 await
      resolveRef.current?.()
      resolveRef.current = resolve
      cardRef.current = spec
      setCard(spec)
    })
  }, [])

  return { card, cardRef, dismiss, show }
}
