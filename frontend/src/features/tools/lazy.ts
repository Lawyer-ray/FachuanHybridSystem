/**
 * 小工具域的 lazy 出口（入口图专用：`app/preload.ts` 的页面声明与预取）。
 *
 * 与 `features/workbench/lazy` / `features/contract-review/lazy` 同范式：只出
 * React.lazy 组件与 chunk 加载器，不碰 `index.ts` 桶出口——否则桶出口上的静态
 * 导出会被入口图一起求值，页面 `import()` 就拆不出独立 chunk。
 */
import { lazy } from 'react'

/** 小工具页 chunk 加载器：lazy 出口与导航预取共用同一个 import() */
export const preloadToolsPage = () => import('./components/ToolsPage')

/** 小工具页（懒加载组件，消费方需包 Suspense） */
export const ToolsPageLazy = lazy(() => preloadToolsPage().then((m) => ({ default: m.ToolsPage })))
