/**
 * 办案主页 feature 的对外出口。
 * 其它 feature / app 层只应从这里引，不穿透内部目录。
 *
 * 页面组件走 lazy 出口（照 auth/index.ts 模式）：静态 re-export 会把整域
 * 钉进首屏 chunk，dynamic import 拆不出独立 chunk（INEFFECTIVE_DYNAMIC_IMPORT）。
 */

import { lazy } from 'react'

/**
 * 新建项目对话框（AppNavbar 的「+ 新建项目」按需打开）。
 *
 * 这里破例走静态 re-export：它是壳层按钮的弹窗，不是页面，且本域其余静态
 * 出口只有下面这些 lazy 包装（`import()` 仍在，不会被静态导出拖成同步依赖）。
 * 改动前 AppNavbar 直接深引本文件，依赖图本来就在首屏 chunk 里；改成走桶出口
 * 只是把同一份模块换了个入口，不新增首屏体积，换来的是跨域引用规则不再为它
 * 开豁免。新增页面组件仍必须走上/下面的 lazy 出口。
 */
export { NewProjectDialogContainer as NewProjectDialog } from './components/new-project/NewProjectDialogContainer'

/** 办案主页 chunk 加载器：lazy 出口与导航预取共用同一个 import()，浏览器模块缓存保证只下载一次 */
export const preloadWorkbenchPage = () => import('./components/WorkbenchPage')

/** 办案主页（懒加载组件，消费方需包 Suspense） */
export const WorkbenchPageLazy = lazy(() =>
  preloadWorkbenchPage().then((m) => ({ default: m.WorkbenchPage })),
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

/** 项目编辑页：合同事实 / 收费 / 代理阶段（`/projects/:id/edit`） */
export function preloadEditProjectPage() {
  return import('./components/project-edit/ProjectEditPage')
}

export const EditProjectPageLazy = lazy(() =>
  preloadEditProjectPage().then((m) => ({ default: m.ProjectEditPage })),
)

/**
 * 演示页复用的**类型**出口（type-only，构建期擦除，不进任何 chunk）。
 *
 * 为什么只出类型不出组件：`DetailHeader` / `NonLitTermBar` / `AdvisorWorkbench` /
 * `ServiceItemStream` 是详情页的展示件，静态 re-export 会把整个详情页拖进首屏
 * barrel；演示页（lazy）改为深路径引它们，eslint 在 no-restricted-imports 里
 * 对这 4 个文件 + `ui` 开了具名例外。
 */
export type { WorkbenchDeal, DealParty, DealTeamMember } from './types'
export type { ServiceItem } from './components/deal-detail/ServiceItemStream'

/**
 * 演示页复用的**真实展示件**（lazy 出口）。
 *
 * 为什么不静态导出：`DetailHeader` 等是详情页的一部分，静态 re-export 会把
 * 整个详情页拖进首屏 barrel；用 lazy 包装后各占独立 chunk，演示页（本身 lazy）
 * 首次渲染时按需拉取，首屏零增量。`ui` 是 223 行的纯样式原语，静态导出无重依赖。
 */
export { ActionButton, Card, Chip, KV, Pill, RailSection, StateDot } from './components/deal-detail/ui'

/**
 * 开票触发（`lib/invoice-oa-open.ts`）与首页「待认领发票」行的「去开票」要用的原语/端点。
 *
 * 为什么从桶出口放出去：这两处一个在 `lib/`、一个在 `invoice-intake` feature，都不许
 * 深引本域内部文件（跨 feature 只走桶出口，见 `frontend/CLAUDE.md` 红线 2）。
 * **判链路 / 开窗仍然只有一处**（`lib/invoice-oa-open.ts`）——这几个只是它脚下的零件，
 * 调用方不要自己拼 OA 地址或直接调 `openInvoiceInOA`。
 */
export { getContract } from './api/contract'
export { oaGuidFromUrl, oaInvoiceUrl, openExternalTab } from './api/oa-links'
export { openInvoiceInOA } from './api/archive'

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
