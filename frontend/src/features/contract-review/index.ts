/**
 * 合同复审工作台 feature 的对外出口（跨域引用只走这里，不穿透内部目录）。
 *
 * 页面组件走 lazy 出口（照 workbench/index.ts 模式）：静态 re-export 会把整域
 * 钉进首屏 chunk。lazy 声明本身住在 `./lazy`（只引组件文件、不引本文件），
 * 入口图（`app/preload.ts`）从那里取——否则入口一引桶出口，下面这些静态值导出
 * （复审抽屉、上传 hook、常量）也会被钉进首屏。本文件把 lazy 出口原样再导出，
 * 外部 import 路径不变。
 */

export { preloadReviewWorkbenchPage, ReviewWorkbenchPageLazy } from './lazy'

export { useRevisions } from './hooks/use-revisions'
export * from './types'
export { ReviewLaunchDrawer } from './components/ReviewLaunchDrawer'
export { DirectEditDialog } from './components/DirectEditDialog'
/**
 * 左栏修订清单组件。
 *
 * 注意：`types.ts` 里还有一个同名的**响应类型** `RevisionList`（`task_id` + 计数 +
 * `items`），被这里的组件遮蔽。要那个类型请从 `./types` 直引（`api.ts` 就是这么做的），
 * 不要以为是本出口漏了。
 */
export { RevisionList } from './components/RevisionList'
export { progressText } from './domain'
