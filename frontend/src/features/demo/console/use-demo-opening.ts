import { useCallback, useState } from 'react'

/**
 * 开场介绍（控制台第一页）的开关。
 *
 * 为什么单独一个 hook：`DemoConsolePage` 已经贴着 450 行硬红线，而「本场是否已经
 * 过开场页」是一段与主流程无关的小状态（sessionStorage 记住，翻回来不重复播）。
 */
const OPENING_KEY = 'fachuan.demo.opening'

export function useDemoOpening(onStart: () => void): { opening: boolean; startFromOpening: () => void; dismiss: () => void } {
  const [opening, setOpening] = useState(() => {
    try {
      return sessionStorage.getItem(OPENING_KEY) !== 'done'
    } catch {
      return true
    }
  })

  const startFromOpening = useCallback(() => {
    try {
      sessionStorage.setItem(OPENING_KEY, 'done')
    } catch {
      // 存不住就只在本次生效
    }
    setOpening(false)
    onStart()
  }, [onStart])

  const dismiss = useCallback(() => {
    try {
      sessionStorage.setItem(OPENING_KEY, 'done')
    } catch {
      // 存不住就只在本次生效
    }
    setOpening(false)
  }, [])

  return { opening, startFromOpening, dismiss }
}
