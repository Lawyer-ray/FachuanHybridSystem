import type { PrepStage } from '../stages'
import { STAGE_DEFAULT_VIEW, type DeskViewMode } from './desk-toolbar-types'

/**
 * 「列表 / 卡片」的形态偏好 —— 本次会话记住用户自己选过的形态。
 *
 * ## 为什么需要它
 *
 * 以前 `viewMode` 只活在 `useDeskFilters` 的 state 里（`use-desk-filters.ts`），
 * 刷新页面、或者去项目页看一眼再回来，就回到 `STAGE_DEFAULT_VIEW` 的缺省。
 * 四个阶段的缺省现在都是卡片，但**用户完全可能主动切到列表**（窄容器下卡片比行
 * 更占竖向空间，切回列表是正经用法）：记不住的话，他每次回来都得重切一次，
 * 那这个切换器就是半残的。
 *
 * ## 为什么与收件箱档位偏好（`inbox/default-source.ts`）用同一套做法
 *
 * 一模一样的三个约束：模块级变量、不写 localStorage、由「用户点击」这条路径
 * 单独记。不落盘的理由也一样——换人用同一台机器时不该残留上一个人的习惯。
 *
 * ## 为什么不按容器宽度自动切形态
 *
 * 「窄屏默认列表、宽屏默认卡片」听起来更好，但会让切换器说谎：宽度由 CSS
 * 决定、`viewMode` 由 JS 决定，两者一旦分叉，就会出现「工具栏显示卡片、
 * 主区域渲染列表」。形态只有一个真相（用户的选择），宽度只影响**卡片墙分几列**
 * （纯 CSS 容器查询，见 `inbox/view-fit.ts`），两件事不互相决定。
 */

/** 本次会话内用户自己选过的形态，按阶段分开存 */
let picked: Partial<Record<PrepStage, DeskViewMode>> = {}

/** 某个阶段该用哪个形态：用户选过就用他选的，否则用该阶段的缺省 */
export function resolveViewMode(stage: PrepStage): DeskViewMode {
  return picked[stage] ?? STAGE_DEFAULT_VIEW[stage]
}

/** 记录用户点击的形态（只有「点击切换器」这条路径该调它） */
export function rememberViewMode(stage: PrepStage, mode: DeskViewMode): void {
  picked = { ...picked, [stage]: mode }
}

/** 清空记忆（登出/换账号、以及测试之间隔离用） */
export function resetViewModePreference(): void {
  picked = {}
}
