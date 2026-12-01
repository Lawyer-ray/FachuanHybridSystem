/**
 * 「Bot 改阶段草稿」这条通路的**唯一事件名**。
 *
 * 为什么要单独一个文件：执行器（`features/workbench/ui-actions.ts`，在 copilot 那一侧
 * 跑）与页面（`PhaseListCard`，在自己的 chunk 里）必须用**同一个字符串**。两边各写
 * 一份字面量，改名时必有一边漏——那种失败是静默的（动作返回成功、页面一动不动）。
 *
 * 这里是纯常量 + 类型，谁引都不会拖出 React 或 copilot 执行层，所以两边都可以直接引。
 */

import type { DraftStageInput } from './phase-draft-from-stages'

/** 执行器 → 页面的广播事件：把一整棵阶段树写进「设计阶段」草稿 */
export const PHASE_DESIGN_APPLY_EVENT = 'workbench:phase-design-apply'

/** 广播载荷（页面据此起稿并打开弹窗） */
export interface PhaseDesignApplyDetail {
  stages: DraftStageInput[]
}
