/**
 * 办案主页（项目详情）的 UI 动作实现 —— 约定文件（`ui-tools/discover.ts` 用 glob 扫这一层）。
 *
 * ## 为什么实现在页面侧
 *
 * `ui_phase_design_apply` 写的是**项目页「设计阶段」弹窗里那份还没保存的草稿**。
 * 草稿只属于这个页面，copilot 的执行层既不该知道 `PhaseNode` 长什么样，也不该
 * 为了一个新页面的动作改一次自己的代码——「页面自己声明实现」要消灭的正是这件事。
 *
 * ## 为什么只 `dispatch` 一个事件、不在这里改 React 状态
 *
 * 执行器可能在 copilot 那一侧跑（面板和页面是两个 chunk），而草稿在页面组件里。
 * `window` 事件是两边都认识的唯一接口（与 `copilot/launch.ts`、
 * `material-prep/ui-actions.ts` 同一套模式）。页面收到事件后改草稿并打开弹窗；
 * **保存仍然由律师点「保存阶段」**——这个动作不落库、不建目录。
 */

import type { PageUiAction, UiToolOutcome } from '@/features/copilot/ui-tools/contract'

import { parseDraftStages } from './components/deal-detail/phase-draft-from-stages'
import type { DraftStageInput } from './components/deal-detail/phase-draft-from-stages'
import { PHASE_DESIGN_APPLY_EVENT, type PhaseDesignApplyDetail } from './components/deal-detail/phase-design-events'

/** 数一下树里一共几个阶段（给模型看的 detail 与页面 toast 共用一句） */
function countStages(list: DraftStageInput[]): number {
  return list.reduce((sum, s) => sum + 1 + countStages(s.children ?? []), 0)
}

export const uiActions: readonly PageUiAction[] = [
  {
    action: 'ui_phase_design_apply',
    execute: (args, ports): UiToolOutcome => {
      const stages = parseDraftStages(args.stages)
      if (!stages) {
        return {
          ok: false,
          code: 'invalid_args',
          message: 'stages 必须是数组，且每项至少有字符串 name（可带 acceptance / deliverables / children）',
        }
      }
      if (stages.length === 0) {
        return { ok: false, code: 'invalid_args', message: 'stages 为空：要整棵树，至少给一个阶段' }
      }
      const detail: PhaseDesignApplyDetail = { stages }
      ports.dispatch(PHASE_DESIGN_APPLY_EVENT, detail)
      return { ok: true, detail: `已把 ${countStages(stages)} 个阶段写进草稿（还没保存）` }
    },
  },
]
