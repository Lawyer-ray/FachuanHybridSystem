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

/** 诉讼线演示控制台（真机演示 · 4:10 收口 + 20 秒冗余） */
export const preloadDemoConsolePage = () => import('./console/DemoConsolePage')
export const DemoConsolePageLazy = lazy(() => preloadDemoConsolePage().then((m) => ({ default: m.DemoConsolePage })))

/** 全局演示遥控条：演示模式下挂在 AppShell 上，跟着真页面走 */
export const DemoCuebarLazy = lazy(() => import('./console/DemoCuebar').then((m) => ({ default: m.DemoCuebar })))


export type { EvidenceItem } from './types'
