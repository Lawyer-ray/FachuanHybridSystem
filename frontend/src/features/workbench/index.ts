/**
 * 办案主页 feature 的对外出口（跨域引用只走这里，不穿透内部目录）。
 *
 * ═══ lazy 出口为什么搬去了 `./lazy` ═══
 * 入口图（`app/preload.ts` 的页面声明与预取、壳层 `AppNavbar`）只需要 lazy 组件，
 * 而本文件还要服务跨域引用：静态导出着 `NewProjectDialog`、`deal-detail/ui` 原语、
 * `api/*` 端点函数等真实值。入口只要引桶出口，这些就被钉进首屏 chunk，页面
 * `import()` 也拆不出独立 chunk。所以 lazy 声明全部住在 `./lazy`（只引组件文件、
 * 不引本文件），入口直接从那里取；本文件再把它**原样再导出**，外部 import 路径
 * 不变。lazy 组件一律不在本文件重新声明——两处各写一份 `import()` 会让预取白费。
 *
 * `NewProjectDialog`（AppNavbar 的「＋ 新建项目」）也在其中：它是 `NewProjectDialogLazy`
 * 的别名，值导出名保持不变，消费方需包 Suspense。
 */

export {
  AdvisorWorkbenchLazy,
  CaseDetailPageLazy,
  DealDetailPageLazy,
  DetailHeaderLazy,
  EditProjectPageLazy,
  NewProjectDialogLazy,
  NewProjectDialogLazy as NewProjectDialog,
  NonLitDetailPageLazy,
  NonLitTermBarLazy,
  preloadCaseDetailPage,
  preloadDealDetailPage,
  preloadEditProjectPage,
  preloadNewProjectDialog,
  preloadNonLitDetailPage,
  preloadWorkbenchPage,
  ProjectDetailPageLazy,
  ServiceItemStreamLazy,
  WorkbenchPageLazy,
} from './lazy'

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
export { ActionButton, Card, CaseNo, KV, Pill, RailSection, StateDot } from './components/deal-detail/ui'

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
export { openInvoiceInOA, startInvoiceTakeover } from './api'
