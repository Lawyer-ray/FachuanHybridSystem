// @vitest-environment jsdom
/**
 * SpecialProgressCard：专项阶段进度读数（全部由真实阶段树推出）。
 *
 * 这张卡是「演示工作台下线」后的替代品，所以它自己必须立在真数据上：
 * 每个数字都要能从 `PhaseNode[]` 数出来，空树必须出空态而不是显示 0% 的进度条
 * （0% 会让人以为「有阶段但一个都没做完」，与「还没设计阶段」是两件事）。
 */
import { render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import type { PhaseDeliverable, PhaseNode } from '../special-phase-tree'
import { SpecialProgressCard } from './special-progress-card'
import { phaseTally } from './special-phase-tally'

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

describe('SpecialProgressCard', () => {
  it('空树且已加载完 → 出空态（不画 0% 进度，不假装有阶段）', () => {
    render(<SpecialProgressCard tree={[]} isLoading={false} />)
    expect(screen.getByText(/还没有阶段/)).toBeTruthy()
    expect(screen.queryByText('阶段完成度')).toBeNull()
  })

  it('加载中 → 不出空态（避免闪一下「还没有阶段」）', () => {
    render(<SpecialProgressCard tree={[]} isLoading />)
    expect(screen.queryByText(/还没有阶段/)).toBeNull()
  })

  it('有阶段 → 读数 + 逐阶段清单（编号由路径推，不读节点字段）', () => {
    const tree = [
      phase({
        state: 'done',
        name: '尽职调查',
        deliverables: [deliverable('尽调报告', false)],
        folders: [phase({ key: 'ph_1_1', name: '税务注销', state: 'doing' })],
      }),
    ]
    render(<SpecialProgressCard tree={tree} isLoading={false} />)
    expect(screen.getByText('阶段')).toBeTruthy()
    expect(screen.getByText('阶段完成度')).toBeTruthy()
    expect(screen.getByText('尽职调查')).toBeTruthy()
    expect(screen.getByText('税务注销')).toBeTruthy()
    // 编号 1 / 1.1：父阶段在前、子阶段紧随（按行取，避开统计格里同名的「1」）
    const parent = screen.getByText('尽职调查').closest('li')!
    expect(within(parent).getByText('1')).toBeTruthy()
    expect(within(parent).getByText('1/1 份')).toBeTruthy()
    const child = screen.getByText('税务注销').closest('li')!
    expect(within(child).getByText('1.1')).toBeTruthy()
    expect(within(child).getByText('无交付物')).toBeTruthy()
  })
})
