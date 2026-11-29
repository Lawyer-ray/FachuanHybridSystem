/**
 * 消息详情抽屉的退场收尾参数。
 *
 * ═══ 为什么退场要等一个定时器 ═══
 * 抽屉是 `{active && <MessageDrawer/>}` 条件渲染的：`setActive(null)` 与卸载在
 * 同一次提交里发生，React 没有「卸载前」钩子，CSS 退场动画根本没机会播。所以要
 * 「先挂 closing 类 → 定时器到点再真卸载」。
 *
 * **收尾必须用 `setTimeout`，不能用 `animationend`**（本仓库既有口径，见
 * `material-prep/store.ts` 的阅读器退场与 `components/use-desk-judge.ts` 的卡片
 * 离场）：jsdom 不执行动画、不派发 `animationend`，只靠事件收尾的实现在测试里
 * 永远不卸载，会把「关闭后 dialog 应当消失」这类断言挂死。
 *
 * ═══ 为什么这里还要问 reduced-motion ═══
 * 无动画偏好下 CSS 那边会被 `motion-reduce:animate-none` 关掉，但 JS 这边若仍
 * 傻等 220ms，用户会看到「点关闭 → 面板不动地停 0.22 秒 → 消失」——比有动画更
 * 难受。所以等待时间跟着一起归零。
 */

/**
 * 与 `MessageDrawer` 的 `duration-[220ms]` 对齐。
 *
 * 取值落在仓库既有的「浮层进出场」节奏带里：`.mp-reader` 0.24s、
 * `drawer-in` 0.2s、`app-page-enter` 0.22s。不另立节奏，也不抄 `CopilotPanel`
 * 的 200ms——那个是常驻 dock，这里是一次性的详情浮层，和 `.mp-reader` 同类。
 */
export const DRAWER_EXIT_MS = 220

/**
 * 收尾等待 = 动画时长 + 缓冲。
 *
 * 缓冲是仓库既有口径（`PACK_LEAVE_REMOVAL_MS = 540` 对 `.46s` 动画，留了 ~80ms）：
 * 定时器与 CSS 动画是两套时钟，等值会在最后一帧抢跑，看到「退场没播完就没了」。
 */
export const DRAWER_EXIT_SETTLE_MS = DRAWER_EXIT_MS + 60

/**
 * 用户是否要求减少动效。
 *
 * 必须用**可选链**：jsdom 没有实现 `window.matchMedia`（`undefined`），裸调用
 * `window.matchMedia(...)` 会直接抛 TypeError 把测试炸掉。仓库里安全的写法见
 * `features/demo/engine/dom.ts`；`features/copilot/transitions.ts` 那种裸调用是靠
 * 测试自己打桩才没炸，新代码不要学。
 */
export function prefersReducedMotion(): boolean {
  if (typeof window === 'undefined') return false
  return Boolean(window.matchMedia?.('(prefers-reduced-motion: reduce)').matches)
}

/**
 * 退场收尾该等多久（毫秒）。减少动效时为 0——没有任何东西要等。
 *
 * 单独一个函数而不是内联三元，是为了让「无动画也必须零等待」这条能被用例直接
 * 钉死：它只依赖 `prefersReducedMotion()`，在 jsdom 里靠桩 `matchMedia` 就能测。
 */
export function drawerExitDelayMs(): number {
  return prefersReducedMotion() ? 0 : DRAWER_EXIT_SETTLE_MS
}
