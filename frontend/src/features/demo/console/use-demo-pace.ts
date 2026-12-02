import { useEffect, useState } from 'react'

import { DEMO_STATE_EVENT, getDemoPace, type DemoPace } from './demo-mode'

/**
 * React 侧读「当前慢放档」的唯一入口。
 *
 * 为什么单独一个 hook：`demo-mode.ts` 是纯存储层（不引 React），而动画组件都在 React 里。
 * 订阅同一个 `DEMO_STATE_EVENT`，档位一变，所有动画组件**当帧**换速度——
 * 主持人现场点"正常/慢放"，不用刷新页面。
 */
export function useDemoPace(): DemoPace {
  const [pace, setPace] = useState<DemoPace>(() => getDemoPace())

  useEffect(() => {
    const sync = () => setPace(getDemoPace())
    sync()
    window.addEventListener(DEMO_STATE_EVENT, sync)
    window.addEventListener('storage', sync)
    return () => {
      window.removeEventListener(DEMO_STATE_EVENT, sync)
      window.removeEventListener('storage', sync)
    }
  }, [])

  return pace
}
