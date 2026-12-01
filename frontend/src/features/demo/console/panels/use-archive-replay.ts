/**
 * 第 15 步「自动归档」的推进状态机（与渲染无关，可单独测）。
 *
 * ## 为什么单独成文件
 *
 * 1. `react-refresh/only-export-components`：组件文件里混着 hook，热更新会整页重挂，
 *    改一行样式就把演示状态打回初始；
 * 2. 这个状态机的输入只有「几件产物 + 一个提交回调」，输出只有 revealed / running，
 *    与 JSX 无关，值得被直接测。
 *
 * ## 时序为什么是 460ms × N + 600ms
 *
 * 5 件 × 460ms ≈ 2.3s，加收尾停顿共约 2.9s —— 正好对上讲稿「封面、登记表、目录、
 * 25 页合订卷宗，一次成型」那一句的长度；再快观众看不清在长什么，再慢就开始等。
 */

import { useCallback, useEffect, useRef, useState } from 'react'

/** 逐件推出的间隔 */
export const ARCHIVE_REVEAL_MS = 460
/** 最后一件落地到自动提交之间的停顿：留一眼给观众看清「5/5 齐备」 */
export const ARCHIVE_HANDOVER_MS = 600

function prefersReducedMotion(): boolean {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return false
  return window.matchMedia('(prefers-reduced-motion: reduce)').matches
}

/**
 * @param total    产物件数
 * @param onSubmit 全部落地后自动触发一次（只触发一次，重渲染不会重复推）
 *
 * 减少动效模式下：直接铺满、**不自动提交**。逐件推出是装饰性动效，可以省；
 * 替用户点按钮不是装饰，省不了——留给主持人自己点。
 */
export function useArchiveReplay(total: number, onSubmit: () => void) {
  const reduced = prefersReducedMotion()
  const [revealed, setRevealed] = useState(() => (total === 0 ? 0 : reduced ? total : 0))
  const submittedRef = useRef(false)
  const timersRef = useRef<number[]>([])
  const onSubmitRef = useRef(onSubmit)

  useEffect(() => {
    onSubmitRef.current = onSubmit
  }, [onSubmit])

  const clearTimers = useCallback(() => {
    for (const id of timersRef.current) window.clearTimeout(id)
    timersRef.current = []
  }, [])

  const start = useCallback(() => {
    clearTimers()
    submittedRef.current = false
    if (reduced || total === 0) {
      setRevealed(total)
      return
    }
    setRevealed(0)
    const next: number[] = []
    for (let i = 1; i <= total; i += 1) {
      next.push(window.setTimeout(() => setRevealed(i), i * ARCHIVE_REVEAL_MS))
    }
    next.push(
      window.setTimeout(() => {
        if (submittedRef.current) return
        submittedRef.current = true
        onSubmitRef.current()
      }, total * ARCHIVE_REVEAL_MS + ARCHIVE_HANDOVER_MS),
    )
    timersRef.current = next
  }, [clearTimers, reduced, total])

  useEffect(() => {
    start()
    return clearTimers
  }, [clearTimers, start])

  /**
   * 手动提交：与自动提交共用同一个 `submittedRef` 闸门。
   *
   * 为什么按钮也要过这道闸：主持人在推到第 4 件时手点「立即提交」，
   * 若不清掉排队中的自动提交，1 秒后它会再推一次——屏幕上会出现两个回执号，
   * 看起来像重复归档。这是本轮实测发现的真实缺陷，不是防御性编程。
   */
  const submit = useCallback(() => {
    if (submittedRef.current) return
    clearTimers()
    submittedRef.current = true
    onSubmitRef.current()
  }, [clearTimers])

  /** 「跳过」：立刻铺满并当场提交（这一下是观众自己点的，不算替用户做决定） */
  const skip = useCallback(() => {
    setRevealed(total)
    submit()
  }, [submit, total])

  return { revealed, start, skip, submit, running: revealed < total }
}
