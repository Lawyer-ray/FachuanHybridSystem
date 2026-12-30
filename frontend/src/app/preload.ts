import { lazy } from 'react'

import { HomePageLazy, preloadHomePage } from '@/features/home'
// 只从各 feature 的 `lazy` 出口取（不是 `index`）：桶出口还静态导着弹窗、展示件、
// api 端点这些真实值，入口一碰就被钉进首屏 chunk，路由 `import()` 也拆不出去。
// lazy 出口内是同一份 `import()`，所以预取与 lazy 加载仍共用浏览器模块缓存。
import {
  CaseDetailPageLazy,
  EditProjectPageLazy,
  preloadWorkbenchPage,
  ProjectDetailPageLazy,
  WorkbenchPageLazy,
} from '@/features/workbench/lazy'
import { ReviewWorkbenchPageLazy } from '@/features/contract-review/lazy'
import { SettingsPageLazy } from '@/features/settings'
import { preloadToolsPage, ToolsPageLazy } from '@/features/tools/lazy'

import { ROUTES } from './paths'

/**
 * 路由级懒加载与预取：页面 chunk 的声明（lazy）+ 导航入口到加载器的映射。
 *
 * 从 App.tsx 抽出来的原因不只是行数：lazy() 声明与 ROUTE_PRELOADERS 必须
 * 指向**同一个 import()**，否则悬停预取与真正导航会各拉一份、或者预取了
 * 一个没人用的 chunk。放在一个文件里，改漏看得见。
 */

// 预处理整域懒加载：它静态引入 pdfjs-dist（~1MB 级），不拆出去的话
// 登录页/首页的首屏包也要背上它。列表页、详情页与收件箱阶段共用同一 chunk
// （收件箱就是该页的一个阶段，不再是独立页面）。
const preloadDeskPage = () => import('@/features/material-prep')
export const DeskPageLazy = lazy(() => preloadDeskPage().then((m) => ({ default: m.DeskPage })))

// Bot 面板懒加载：只在首次展开时加载 copilot 域；挂壳层、跨路由常驻，
// 收起面板不卸载状态（流式收发在 store，见 features/copilot）。
export const CopilotPanelLazy = lazy(() =>
  import('@/features/copilot').then((m) => ({ default: m.CopilotPanel })),
)

// Bot 独立页（/bot）：与抽屉同一个 copilot 域 chunk（共用 store 与消息组件）。
// 故意不进 ROUTE_PRELOADERS：copilot 域带 markdown/语法高亮，登录即空闲预载会把
// 它塞进每个用户的首屏余量；首次展开抽屉或首次进本页时再拉即可。
export const AssistantPageLazy = lazy(() =>
  import('@/features/copilot').then((m) => ({ default: m.AssistantPage })),
)

// 客户上传单页（公开）：律师生成 /u/{token} 链接一对一发给客户，免登录上传。
// 独立轻量 chunk（不带 pdfjs 等重依赖），放 RequireAuth 之外与 /login 平级。
export const ClientUploadPageLazy = lazy(() =>
  import('@/features/client-upload').then((m) => ({ default: m.ClientUploadPage })),
)

// 中泰非诉演示（/demo 入口页 + /demo/cn-th 剧本页）：演示不是主入口，不进
// ROUTE_PRELOADERS 的登录后空闲预载；两页各自 lazy，入口页很轻。
export { DemoCollabPageLazy, DemoPageLazy } from '@/features/demo'

// 当事人库（/clients）与当事人 360（/clients/:id）：**同一次** import('@/features/party')，
// 两页共用同一份 api/domain，且从列表点进详情是最高频路径——拆两个 chunk 等于
// 让每次点进当事人详情都多下一次请求。加载器与悬停预取共用它，浏览器模块缓存保证只下载一次。
/**
 * 当事人域 chunk 加载器：列表页 / 360 详情页 / 顶部「＋ 新建」里的建档弹窗共用这一个
 * `import()`（弹窗在 `components/shared/new-party-dialog-host.tsx`）。同一模块 id 才会
 * 落进同一个 chunk —— 点开过一次建档弹窗，随后进「当事人」页就是秒开，不多下一次。
 */
export const preloadPartyPages = () => import('@/features/party')
export const PartyListPageLazy = lazy(() =>
  preloadPartyPages().then((m) => ({ default: m.PartyListPage })),
)
export const PartyDetailPageLazy = lazy(() =>
  preloadPartyPages().then((m) => ({ default: m.PartyDetailPage })),
)

/**
 * 导航入口 → 页面 chunk 加载器。悬停预取（AppNavbar onPrefetch）与登录后的
 * 空闲预载共用；import() 幂等，重复调用只命中浏览器模块缓存。
 * 账号绑定页走用户菜单、访问频率低，不在预载之列。
 */
const ROUTE_PRELOADERS: Record<string, () => Promise<unknown>> = {
  [ROUTES.home]: preloadHomePage,
  [ROUTES.inbox]: preloadDeskPage,
  [ROUTES.projects]: preloadWorkbenchPage,
  [ROUTES.litigationProjects]: preloadWorkbenchPage,
  [ROUTES.nonLitigationProjects]: preloadWorkbenchPage,
  [ROUTES.materialPrep]: preloadDeskPage,
  // 当事人库**不在导航栏**（入口＝⌘K 检索命中 + 业务页 PartyLink + 直接 URL），
  // 所以这张表里没有它的悬停预取来源，实际收益是下面 preloadAllRoutes 的登录后
  // 空闲预载：它是检索与业务页链接的高频落点，冷启动点开会有肉眼可见的等待。
  [ROUTES.clients]: preloadPartyPages,
  [ROUTES.tools]: preloadToolsPage,
}

// 其余页面沿用各 feature 的 lazy 出口（chunk 加载器与预取共用同一个 import()）。
// 集中在这里 re-export，router 只需从本文件取页面组件。
export {
  CaseDetailPageLazy,
  EditProjectPageLazy,
  HomePageLazy,
  ProjectDetailPageLazy,
  ReviewWorkbenchPageLazy,
  SettingsPageLazy,
  ToolsPageLazy,
  WorkbenchPageLazy,
}

export function preloadRoute(to: string) {
  // 预取失败不用管：真正导航时 lazy 会再拉一次，失败由 ErrorBoundary 兜底
  void ROUTE_PRELOADERS[to]?.().catch(() => {})
}

/** 登录后空闲预载全部主入口（壳层挂载时调一次） */
export function preloadAllRoutes() {
  for (const to of Object.keys(ROUTE_PRELOADERS)) preloadRoute(to)
}

/** 浏览器空闲时执行（Safari 无 requestIdleCallback，退化为短延时） */
export function whenIdle(cb: () => void): () => void {
  if (typeof window.requestIdleCallback === 'function') {
    const id = window.requestIdleCallback(cb, { timeout: 3000 })
    return () => window.cancelIdleCallback(id)
  }
  const id = window.setTimeout(cb, 1500)
  return () => window.clearTimeout(id)
}
