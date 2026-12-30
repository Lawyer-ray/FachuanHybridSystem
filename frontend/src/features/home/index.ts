/**
 * 首页 · 今日工作台 的对外出口。
 * 其它 feature / app 层只应从这里引，不穿透内部目录。
 *
 * 页面组件走 lazy 出口（照 workbench/index.ts 模式）：静态 re-export 会把
 * 整域（含 ToolDock 的法院短信/转换器等弹窗全家桶）钉进首屏 chunk，
 * dynamic import 拆不出独立 chunk（INEFFECTIVE_DYNAMIC_IMPORT）。
 */

import { lazy } from 'react'

/** 首页 chunk 加载器：lazy 出口与导航预取共用同一个 import()，浏览器模块缓存保证只下载一次 */
export const preloadHomePage = () => import('./components/HomePage')

/** 首页 · 今日工作台（懒加载组件，消费方需包 Suspense） */
export const HomePageLazy = lazy(() => preloadHomePage().then((m) => ({ default: m.HomePage })))

/**
 * 日历 / 收件箱 query key：批量工具卡（法院短信处理完成）要按前缀失效首页查询，
 * 共享同一份常量而不是手写字面量（`features/tools` 经本桶出口取）。
 */
export { calendarKeys } from './api/reminders'
export { HOME_INBOX_KEY } from './api/inbox'
