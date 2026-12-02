/**
 * 演示速度旋钮的「非组件」部分：档位顺序与键盘孤岛判据。
 *
 * 为什么单独一个 .ts：`react-refresh/only-export-components` 要求 .tsx 只导出组件，
 * 这两个东西是纯常量/纯函数，放同文件会让整页在热更新时退回整页刷新。
 */
import type { DemoPace } from './demo-mode'

/** 旋钮上的三档顺序（按观众感知从慢到快） */
export const DEMO_PACE_ORDER: readonly DemoPace[] = ['slow', 'normal', 'fast']

/** 速度旋钮组的 DOM 标记（选择器与 JSX 上的属性必须一致） */
export const PACE_SWITCH_SELECTOR = '[data-demo-pace-root="1"]'

/** 焦点是否落在旋钮里：是的话这一下按键归旋钮，不推进演示 */
export function isInsidePaceSwitch(target: EventTarget | null): boolean {
  return target instanceof HTMLElement && target.closest(PACE_SWITCH_SELECTOR) !== null
}
