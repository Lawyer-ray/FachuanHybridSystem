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

/** 诉讼线演示控制台（真机演示 · 17 步单屏镜像） */
export const preloadDemoConsolePage = () => import('./console/DemoConsolePage')
export const DemoConsolePageLazy = lazy(() => preloadDemoConsolePage().then((m) => ({ default: m.DemoConsolePage })))

/** 诉讼线演示自由查看入口（/demo/live 终态展厅） */
export const preloadDemoLivePage = () => import('./console/DemoLivePage')
export const DemoLivePageLazy = lazy(() => preloadDemoLivePage().then((m) => ({ default: m.DemoLivePage })))

/** 全局演示遥控条：step 模式下挂在 AppShell 上，跟着真页面走 */
export const DemoCuebarLazy = lazy(() => import('./console/DemoCuebar').then((m) => ({ default: m.DemoCuebar })))
/** 第 5 步：在真实项目页上唤起真实 AI 助手并注入脚本化的一轮对话（详见组件头注释） */
export const CopilotDraftSeedLazy = lazy(() =>
  import('./console/CopilotDraftSeed').then((m) => ({ default: m.CopilotDraftSeed })),
)


/**
 * 演示慢放三件套。
 *
 * 为什么必须走桶出口：归档回放 / 回传核对 / 法院短信五段这些动画都长在**别的 feature**
 * 里，而跨 feature 深导入被 `no-restricted-imports` 拦着（边界门禁，不是习惯问题）。
 * 导出这三样，等于把「现场讲多快」交给演示 feature 统一持有。
 */
export { pacedMs, DEMO_PACE_FACTOR, getDemoPace, setDemoPace } from './console/demo-mode'
export type { DemoPace } from './console/demo-mode'
export { useDemoPace } from './console/use-demo-pace'

export { isDemoStack, DEMO_STACK_PORTS } from './console/demo-mode'

/** 一幕一个按钮：按一下自动演下一幕（假光标 + 真点击），演示栈专用 */
export const DemoActorLazy = lazy(() =>
  import('./console/actor/DemoActor').then((m) => ({ default: m.DemoActor })),
)

/**
 * 项目页案件卡「标的额」→ 违约金分段精算弹窗（演示栈专用）。
 *
 * 走桶出口的原因与下面「慢放三件套」同一条：项目页在 workbench feature 里，
 * 深导入 `features/demo/**` 会被 `no-restricted-imports` 拦。
 */
export const PenaltyCalcDialogLazy = lazy(() =>
  import('./console/frames/PenaltyCalcDialog').then((m) => ({ default: m.PenaltyCalcDialog })),
)

/** 全局 4:55 悬浮倒计时：全站所有页面右下角常驻（可隐藏） */

/** Live 模式软闸门：越界 3 秒黄条提示 + 写库二次确认 */
export const DemoLiveGuardLazy = lazy(() =>
  import('./console/DemoLiveGuard').then((m) => ({ default: m.DemoLiveGuard })),
)


export type { EvidenceItem } from './types'

/** 放映单：现场按顺序翻页，不自动推进（详见组件头注释） */
export const DemoDeckPageLazy = lazy(() =>
  import('./console/DemoDeckPage').then((m) => ({ default: m.DemoDeckPage })),
)
