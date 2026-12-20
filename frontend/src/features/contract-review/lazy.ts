/**
 * 合同复审工作台 feature 的 **lazy 出口专用**入口：只有 React.lazy 组件与 chunk 加载器。
 *
 * ═══ 为什么不能直接引 `@/features/contract-review`（index.ts 桶出口）═══
 * 入口图（`app/preload.ts` 的页面声明）只需要本域的 lazy 页面，而桶出口还要静态
 * 导出 `ReviewLaunchDrawer` / `DirectEditDialog` / `RevisionList` / `useRevisions` /
 * `progressText` 等真实值——入口只要碰一下桶出口，复审抽屉（含它的步骤常量、上传
 * hook）就被钉进首屏 chunk，页面 `import()` 也拆不出独立 chunk。
 *
 * 所以这里只放 lazy 出口，且直引组件文件、不经过 index.ts。组件模块 id 与原先声明
 * 在 index.ts 时一致：同一个 `import()` 仍落进同一个 chunk。
 * `index.ts` 从本文件再导出，外部 import 路径不变。
 */
import { lazy } from 'react'

/** 复审工作台 chunk 加载器：lazy 出口与导航预取共用同一个 import() */
export const preloadReviewWorkbenchPage = () => import('./components/ReviewWorkbenchPage')

/** 合同复审工作台（懒加载组件，消费方需包 Suspense） */
export const ReviewWorkbenchPageLazy = lazy(() =>
  preloadReviewWorkbenchPage().then((m) => ({ default: m.ReviewWorkbenchPage })),
)
