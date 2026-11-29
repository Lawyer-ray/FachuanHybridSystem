/**
 * 专项阶段树的**只读汇总**（纯函数，无 React）。
 *
 * 从 `special-progress-card.tsx` 拆出来是因为那边同时导出组件与函数会破
 * `react-refresh/only-export-components`（Fast refresh 只认「一个文件只导出组件」）。
 * 顺带好处是口径可单测：汇总规则长在这里，卡片只负责画。
 *
 * ═══ 口径 ═══
 * - `phases` / `done` / `doing` 递归统计**含子阶段**：子阶段也是一步验收，
 *   漏掉它就会出现「父阶段 1/1 完成、点开发现子阶段还没做」。
 * - `deliverables` 含计划项；`delivered` 只认**真有文件**的（`planned === false`
 *   且有 `subpath`），因为 `state` 已经是按文件事实推出来的，计划项恒为 todo。
 * - 空树 → 全 0，`pct` 也是 0 而不是 NaN。
 */

import type { PhaseNode } from '../special-phase-tree'

export interface PhaseTally {
  /** 全部阶段节点数（含子阶段） */
  phases: number
  /** state === 'done' 的阶段数 */
  done: number
  /** state === 'doing' 的阶段数 */
  doing: number
  /** 交付物总数（含计划项） */
  deliverables: number
  /** 已落盘（planned === false 且有 subpath）的交付物数 */
  delivered: number
  /** 已完成百分比 0–100（无阶段时为 0） */
  pct: number
}

export function phaseTally(nodes: PhaseNode[]): PhaseTally {
  let phases = 0
  let done = 0
  let doing = 0
  let deliverables = 0
  let delivered = 0

  const walk = (list: PhaseNode[]) => {
    for (const n of list) {
      phases += 1
      if (n.state === 'done') done += 1
      else if (n.state === 'doing') doing += 1
      for (const d of n.deliverables) {
        deliverables += 1
        if (!d.planned && d.subpath) delivered += 1
      }
      if (n.folders.length > 0) walk(n.folders)
    }
  }
  walk(nodes)

  return {
    phases,
    done,
    doing,
    deliverables,
    delivered,
    pct: phases > 0 ? Math.round((done / phases) * 100) : 0,
  }
}
