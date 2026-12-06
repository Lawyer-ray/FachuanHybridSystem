import { useState } from 'react'

/**
 * 演示脚本的**定位参数**：URL 上的 `?demoSection=<section>`。
 *
 * ═══ 为什么要有这个参数 ═══
 * 演示第 ⑤/⑦/⑨ 站要直接落在项目的某一块（证据清单 / 一张网立案 / 归档工作台），
 * 而产品路径上这些分组**默认是折叠或关着的**——主持人若还得现场点开两层折叠，
 * 讲稿就跟不上。所以「打开哪一块」这件事由 URL 说，页面照着做。
 *
 * ═══ 为什么收成一个 hook ═══
 * 读这个参数的写法此前散在几个组件里（各自 `new URLSearchParams(window.location.search)`），
 * 新增一处就多抄一遍取值口径。收在一处后，调用方只看见「演示要求落在哪里」，
 * 不关心参数从哪个 API 读。
 *
 * ═══ 边界 ═══
 * 只回答「URL 要求定位到哪一块」；**怎么展开/高亮由调用方决定**。
 * 证据清单那一处（`CaseSection`）仍在自己文件里读同一个参数，行为不变。
 */
export type DemoSection = 'court' | 'archive' | 'evidence'

const SECTIONS: readonly string[] = ['court', 'archive', 'evidence']

/**
 * 只在**挂载时读一次**（不是每次渲染都读）：
 * - 站表跳转走 `window.location.assign()`（见 `features/demo/console/DemoConsolePage.tsx`），
 *   参数一定随新一次加载进来；
 * - 反过来，在同一路线上手改 query 不该把抽屉再自动弹一次——那会让「关掉抽屉」失效。
 *
 * 返回 `null` = 没有这个参数 / 值不认识：调用方据此**保持产品路径零副作用**。
 */
export function useDemoSection(): DemoSection | null {
  const [section] = useState<DemoSection | null>(() => {
    if (typeof window === 'undefined') return null
    const raw = new URLSearchParams(window.location.search).get('demoSection')
    return SECTIONS.includes(raw ?? '') ? (raw as DemoSection) : null
  })
  return section
}
