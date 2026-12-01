/**
 * 专项阶段树的**只读汇总**（纯函数，无 React）。
 *
 * 口径的唯一落点：`PhaseListCard` 卡头那排数字（阶段 / 已完成 / 进行中 / 交付物 /
 * 阶段完成度）全部由这里数出来。原先这是独立一张「阶段进度」卡（`SpecialProgressCard`），
 * 2026-12 整体并入表格卡头——那张卡在 5 个数字之外还画了一遍**逐阶段清单**，
 * 而清单与下方 `PhaseTable` 是同一棵树、同一批名字与状态，逐行重复且不可点。
 * 合并后一屏只剩一份阶段清单，「表在哪、读数就在哪」。
 *
 * 与 `special-phase-tree.ts` / `special-phase-state.ts` 同层：都是从阶段树派生事实，
 * 都不认识 React，所以口径可以单独单测（`special-phase-tally.test.ts`）。
 *
 * ═══ 口径 ═══
 * - `phases` / `done` / `doing` 递归统计**含子阶段**：子阶段也是一步验收，
 *   漏掉它就会出现「父阶段 1/1 完成、点开发现子阶段还没做」。
 * - `deliverables` 含计划项；`delivered` 只认**真有文件**的（`planned === false`
 *   且有 `subpath`），因为 `state` 已经是按文件事实推出来的，计划项恒为 todo。
 * - 空树 → 全 0，`pct` 也是 0 而不是 NaN（但调用方**不该**在空树上画这排数字：
 *   0% 会被读成「有阶段、一个都没做完」，与「还没设计阶段」是两件事）。
 */

import type { PhaseNode } from './special-phase-tree'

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
