/**
 * 演示 feature 的对外出口。
 *
 * 页面走 lazy（与其它 feature 一致）；类型供路由/测试用。
 */

import { lazy } from 'react'

export const preloadDemoPage = () => import('./components/DemoPage')
export const DemoPageLazy = lazy(() => preloadDemoPage().then((m) => ({ default: m.DemoPage })))

export const preloadDemoCollabPage = () => import('./components/DemoCollabPage')
export const DemoCollabPageLazy = lazy(() => preloadDemoCollabPage().then((m) => ({ default: m.DemoCollabPage })))

export const preloadDemoPeerPage = () => import('./components/DemoPeerPage')
export const DemoPeerPageLazy = lazy(() => preloadDemoPeerPage().then((m) => ({ default: m.DemoPeerPage })))

export type { EvidenceItem } from './types'
