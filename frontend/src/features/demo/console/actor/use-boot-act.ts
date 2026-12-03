/**
 * 「从第 N 幕进入」：地址栏 `?demoAct=N`（排练单幕 / 现场救场），
 * 或开场页点「进入演示」留下的 autostart（默认第 1 幕）。
 *
 * 三个边界值（都由 `acts.ts` 的常量判定，不写死数字）：
 * - `?demoAct=0` = **回到开场**（第一幕之前那张封面页，倒计时退回未开始）；
 * - `?demoAct=1..6` = 直接开演第 N 幕；
 * - `?demoAct=7` = **收尾的开源页**（= `ACTS.length + 1`，幕次导航上那一格就是它）。
 *
 * ## 为什么单独一个 hook
 *
 * 1. `useActor.ts` 贴着 450 行硬红线（前端规模红线），而「一进页面就开演哪一幕」是
 *    一条独立的关注点：它只回答「落地时要不要自动开演、演第几幕」。
 * 2. 它有三个只在这里成立的前提（只跑一次 / 绘制前 / 读一次就消费），混在 `useActor`
 *    那一大段编排里，改别的地方时很容易顺手破坏其中一条。
 */

import { useLayoutEffect, useRef } from 'react'

import { consumeActAutostart, demoActFromLocation } from '../demo-mode'
import { ACTS, HEAD_CHAPTER, OUTRO_CHAPTER } from './acts'
import { returnToOpening } from './return-to-opening'

/**
 * @param onAct 开演第 index 幕（0 起）。传 `useActor` 的 `startAct`：
 *              它与 ▶ 共用同一条路（对齐游标 + 起表 + 跑），不在这里另写一份记账。
 */
export function useBootAct(onAct: (index: number) => void): void {
  const bootedRef = useRef(false)

  useLayoutEffect(() => {
    // 只跑一次：`onAct` 的引用会随 `playAct` 变，effect 重跑就会把同一幕演第二遍
    if (bootedRef.current) return
    const actNo = demoActFromLocation() ?? consumeActAutostart()
    if (actNo === null) return
    bootedRef.current = true
    if (actNo === HEAD_CHAPTER.no) {
      void returnToOpening()
      return
    }
    if (actNo === OUTRO_CHAPTER.no) {
      // 收尾页只做跳转：**不复位**（demo 库要留着现场刚演出来的那一套），也不动倒计时
      window.location.assign(OUTRO_CHAPTER.path)
      return
    }
    if (actNo > OUTRO_CHAPTER.no) {
      // 写错了就别静默：主持人打错一个数字，屏幕上什么都没发生最难查
      console.warn(`[demo] ?demoAct=${actNo} 超出范围（0 = 开场，1-${ACTS.length} = 各幕，${OUTRO_CHAPTER.no} = 开源）`)
      return
    }
    // `useLayoutEffect` 而不是 `useEffect`：它在**首次绘制之前**跑，于是过场卡的
    // `setState` 与挂载同一帧落地——观众看不到「收件箱骨架闪一下再被卡盖住」。
    // 放到绘制之后（`useEffect`）就必然有一帧是收件箱。
    onAct(actNo - 1)
  }, [onAct])
}
