/**
 * 办案主页 feature 的 **lazy 出口专用**入口：只有 React.lazy 组件与 chunk 加载器。
 *
 * ═══ 为什么不能直接引 `@/features/workbench`（index.ts 桶出口）═══
 * 入口图（`app/preload.ts` 的页面声明与悬停预取、壳层 `AppNavbar` 的
 * 「＋ 新建项目」）只需要 lazy 组件，而桶出口还要服务跨域引用——它静态导出了
 * `NewProjectDialog`、`deal-detail/ui` 的原语、`api/*` 的端点函数等**真实值**。
 * 入口只要碰一下桶出口，这些就被钉进首屏 chunk，各页面的 `import()` 也拆不出
 * 独立 chunk（INEFFECTIVE_DYNAMIC_IMPORT）。
 *
 * 所以这里只放 lazy 出口，且一律**直引组件文件**、不经过 index.ts（否则又绕回桶）。
 * 组件模块的 id 与原先声明在 index.ts 时完全一致：同一个 `import()` 仍落进同一个
 * chunk，悬停预取与真正的 lazy 加载共用浏览器模块缓存（只下载一次）。
 *
 * `index.ts` 的 lazy 出口全部从本文件再导出，两处不会各写一份 `import()`。
 */
import { lazy } from 'react'

/** 办案主页 chunk 加载器：lazy 出口与导航预取共用同一个 import()，浏览器模块缓存保证只下载一次 */
export const preloadWorkbenchPage = () => import('./components/WorkbenchPage')

/** 办案主页（懒加载组件，消费方需包 Suspense） */
export const WorkbenchPageLazy = lazy(() =>
  preloadWorkbenchPage().then((m) => ({ default: m.WorkbenchPage })),
)

/** 新建项目对话框 chunk 加载器（壳层「＋ 新建项目」按需打开；与办案主页 chunk 无关） */
export const preloadNewProjectDialog = () => import('./components/new-project/NewProjectDialogContainer')

/** 新建项目对话框（懒加载组件，消费方需包 Suspense；收起时不挂载、不拉 chunk） */
export const NewProjectDialogLazy = lazy(() =>
  preloadNewProjectDialog().then((m) => ({ default: m.NewProjectDialogContainer })),
)

/** 争议解决详情页 chunk 加载器（/projects/:id；与列表页共享 domain/api，公共代码由构建器自动拆共用块） */
export const preloadDealDetailPage = () => import('./components/deal-detail/DealDetailPage')

/** 争议解决详情页（懒加载组件，消费方需包 Suspense） */
export const DealDetailPageLazy = lazy(() =>
  preloadDealDetailPage().then((m) => ({ default: m.DealDetailPage })),
)

/** 非诉（常法/专项）详情页 chunk 加载器（由 ProjectDetailPage 在 /projects/:id 内按 lit 选用，无独立路由） */
export const preloadNonLitDetailPage = () => import('./components/deal-detail/NonLitDetailPage')

/** 非诉详情页（懒加载组件，消费方需包 Suspense） */
export const NonLitDetailPageLazy = lazy(() =>
  preloadNonLitDetailPage().then((m) => ({ default: m.NonLitDetailPage })),
)

/**
 * 项目详情分发：`/projects/:id` 一条 URL，按 `deal.lit` 决定渲染哪一栏。
 *
 * **为什么不再用 `/nonlit` 后缀**：`nonlit` 是 non-litigation 的缩写，属实现
 * 分类而非用户概念——律师只知道「这是个顾问项目」，不会想「这是 nonlit」。
 * 更要紧的是旧实现有隐藏重定向（直达 `/projects/:id` 的非诉委托会被悄悄
 * 转到 `/projects/:id/nonlit`），用户看到 URL 变了却不知道为什么。
 *
 * 分流依据 `lit` 来自合同 `case_type`（civil/criminal/advisor…）的派生，与
 * 左栏内容严格对应：有法院程序 → 案件程序链；无 → 合同文件夹。
 */
export const ProjectDetailPageLazy = lazy(() =>
  import('./components/deal-detail/ProjectDetailPage').then((m) => ({ default: m.ProjectDetailPage })),
)

/** 案件（子项目）独立详情页 chunk 加载器（`/cases/:id`；与项目页共用 api/domain/原语） */
export const preloadCaseDetailPage = () => import('./components/case-detail/CaseDetailPage')

/** 案件独立详情页（懒加载组件，消费方需包 Suspense） */
export const CaseDetailPageLazy = lazy(() =>
  preloadCaseDetailPage().then((m) => ({ default: m.CaseDetailPage })),
)

/** 项目编辑页：合同事实 / 收费 / 代理阶段（`/projects/:id/edit`） */
export function preloadEditProjectPage() {
  return import('./components/project-edit/ProjectEditPage')
}

export const EditProjectPageLazy = lazy(() =>
  preloadEditProjectPage().then((m) => ({ default: m.ProjectEditPage })),
)

export const DetailHeaderLazy = lazy(() =>
  import('./components/deal-detail/DetailHeader').then((m) => ({ default: m.DetailHeader })),
)
export const NonLitTermBarLazy = lazy(() =>
  import('./components/deal-detail/NonLitTermBar').then((m) => ({ default: m.NonLitTermBar })),
)
export const AdvisorWorkbenchLazy = lazy(() =>
  import('./components/deal-detail/AdvisorWorkbench').then((m) => ({ default: m.AdvisorWorkbench })),
)
export const ServiceItemStreamLazy = lazy(() =>
  import('./components/deal-detail/ServiceItemStream').then((m) => ({ default: m.ServiceItemStream })),
)
