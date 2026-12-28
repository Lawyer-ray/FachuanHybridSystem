import { useEffect, useState } from 'react'

/**
 * 加载占位的 300ms 延迟门（与 `components/shared/SkeletonStatus` 同一口径）。
 *
 * - `isLoading` 持续到 `delayMs` 才返回 `true`：短于门槛就回来的请求不该闪一帧骨架。
 * - `isLoading` 变 `false` 立刻返回 `false`（不延迟隐藏）：数据到手就换真内容。
 * - 卸载 / 依赖变化时清掉定时器，避免对已卸载组件 setState。
 *
 * 只负责「该不该显示」这一位布尔，不渲染任何东西——骨架形状留给
 * `DetailLoadingSkeleton`，两者各自可单测。
 */
export function useDelayedLoading(isLoading: boolean, delayMs = 300): boolean {
  const [elapsed, setElapsed] = useState(delayMs <= 0)

  useEffect(() => {
    if (!isLoading) {
      setElapsed(false)
      return
    }
    if (delayMs <= 0) {
      setElapsed(true)
      return
    }
    setElapsed(false)
    const timer = window.setTimeout(() => setElapsed(true), delayMs)
    return () => window.clearTimeout(timer)
  }, [isLoading, delayMs])

  return isLoading && elapsed
}
