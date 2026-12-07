/**
 * 演示 feature 的对外出口（**只含非诉线**：`/demo` + `/demo/cn-th`）。
 *
 * 页面走 lazy（与其它 feature 一致）；类型供路由/测试用。
 *
 * **为什么只剩这两页**：2026-12-06 的 `d9fffd9d0` 把整套演示线（actor 六幕控制台、
 * 放映单、live 展厅、银行诉讼原型）删了；这里只把「中泰跨境协作」那条非诉线挑回来，
 * 诉讼线控制台与它的 `console/` 一律不恢复——它依赖的 `/api/v1/demo/litigation/*`
 * 与 `?demoSection=` 深链在删除时一并下线了。
 */

import { lazy } from 'react'

export const preloadDemoPage = () => import('./components/DemoPage')
export const DemoPageLazy = lazy(() => preloadDemoPage().then((m) => ({ default: m.DemoPage })))

export const preloadDemoCollabPage = () => import('./components/DemoCollabPage')
export const DemoCollabPageLazy = lazy(() => preloadDemoCollabPage().then((m) => ({ default: m.DemoCollabPage })))

export type { EvidenceItem } from './types'
