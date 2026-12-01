/**
 * phaseTally：专项阶段树的汇总口径（纯逻辑）。
 *
 * 口径错了不会报错，只会让卡头上的数字骗人，所以三条都要钉住：
 * 子阶段算一步验收 / 计划项不算已交付 / 空树不除零。
 *
 * 卡片层面的表现（空树不画 0%、数字与表格同源）在 `PhaseListCard.dom.test.tsx`。
 */
import { describe, expect, it } from 'vitest'

import { phaseTally } from './special-phase-tally'
import type { PhaseDeliverable, PhaseNode } from './special-phase-tree'

function deliverable(name: string, planned: boolean): PhaseDeliverable {
  return {
    id: name,
    date: planned ? '' : '2026-11-01',
    name,
    version: planned ? '' : 'v1',
    state: planned ? 'todo' : 'ok',
    subpath: planned ? undefined : `2-办案/${name}.docx`,
    planned,
  }
}

function phase(over: Partial<PhaseNode> = {}): PhaseNode {
  return {
    key: over.key ?? 'ph_1',
    name: over.name ?? '尽职调查',
    acceptance: '',
    open: false,
    startDate: '',
    folders: [],
    deliverables: [],
    ...over,
  }
}

describe('phaseTally', () => {
  it('数阶段与交付物：已落盘的才算 delivered，计划项不算', () => {
    const tree = [
      phase({
        state: 'done',
        deliverables: [deliverable('尽调报告', false), deliverable('访谈记录', false)],
      }),
      phase({ key: 'ph_2', name: '方案设计', state: 'doing', deliverables: [deliverable('方案稿', true)] }),
    ]
    const t = phaseTally(tree)
    expect(t.phases).toBe(2)
    expect(t.done).toBe(1)
    expect(t.doing).toBe(1)
    expect(t.deliverables).toBe(3)
    expect(t.delivered).toBe(2)
    expect(t.pct).toBe(50)
  })

  it('子阶段与父阶段同样计入（不把子阶段漏掉）', () => {
    const tree = [
      phase({
        state: 'doing',
        folders: [
          phase({ key: 'ph_1_1', name: '税务注销', state: 'done' }),
          phase({ key: 'ph_1_2', name: '社保注销', state: 'todo', folders: [phase({ key: 'ph_1_2_1', state: 'done' })] }),
        ],
      }),
    ]
    const t = phaseTally(tree)
    expect(t.phases).toBe(4)
    expect(t.done).toBe(2)
    expect(t.doing).toBe(1)
    expect(t.pct).toBe(50)
  })

  it('空树 → 全 0，不除零（pct 不出现 NaN）', () => {
    const t = phaseTally([])
    expect(t).toEqual({ phases: 0, done: 0, doing: 0, deliverables: 0, delivered: 0, pct: 0 })
  })
})
