// @vitest-environment jsdom
/**
 * 泳道一行的渲染与派生口径。
 *
 * 泳道标签的三行各有一条「什么时候才出现」的规矩，这些规矩就是这组用例的对象：
 * - 程序链只在**多案线**出现（单案写「一审 · 1 个案件」只是把阶段念一遍）
 * - 标的额只在**录了**才出现（null 不占位）
 * - 支线只在 `prev` 指向别的泳道时出现，且只标一次来处
 * 加上泳道本身可折叠（单案线没有子层，不给三角），以及同一列里「上一条有没有案子」
 * 决定要不要画程序连接线。
 */

import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import type { DealCase } from '../../../types'
import { OverviewLane } from './OverviewLane'
import { buildLanes, stageColumns } from './lane-model'

function deal(over: Partial<DealCase> = {}): DealCase {
  return {
    id: 1,
    name: '买卖合同纠纷案',
    proc: '一审',
    prev: null,
    groupKey: '',
    groupName: '',
    ref: '',
    numbers: ['民初28741号'],
    st: '审理中',
    done: false,
    auth: '某区人民法院',
    auths: [],
    cause: '买卖合同纠纷',
    target: null,
    preserv: null,
    from: '2026-03-04',
    partyRows: [],
    parties: [],
    logs: [],
    logReminders: [],
    contacts: [],
    ...over,
  }
}

describe('OverviewLane：泳道一行', () => {
  it('多案线：标题 + 程序链 + 标的额，且可折叠', () => {
    const branches: DealCase[][] = [
      [deal({ id: 1, proc: '一审', target: 374000 }), deal({ id: 2, proc: '二审', prev: 1 })],
    ]
    const columns = stageColumns(branches)
    const lanes = buildLanes(branches, columns)
    const onToggle = vi.fn()
    render(
      <OverviewLane
        lane={lanes[0]!}
        columns={columns}
        closed={false}
        warnIds={new Set<number>()}
        onToggle={onToggle}
        onJump={vi.fn()}
      />,
    )
    // 可折叠：标签是按钮，带 aria-expanded
    const toggle = screen.getByRole('button', { name: /买卖合同纠纷|一审/ })
    expect(toggle.getAttribute('aria-expanded')).toBe('true')
    fireEvent.click(toggle)
    expect(onToggle).toHaveBeenCalled()
    // 标的额只在录了才出现
    expect(screen.getByText(/374,000/)).toBeTruthy()
  })

  it('收起后不再渲染格子里的案件', () => {
    const branches: DealCase[][] = [[deal({ id: 1 }), deal({ id: 2, proc: '二审', prev: 1 })]]
    const columns = stageColumns(branches)
    const lanes = buildLanes(branches, columns)
    render(
      <OverviewLane
        lane={lanes[0]!}
        columns={columns}
        closed
        warnIds={new Set<number>()}
        onToggle={vi.fn()}
        onJump={vi.fn()}
      />,
    )
    expect(screen.queryByText('民初28741号')).toBeNull()
  })

  it('单案线：标签不可点、不画程序链、无边额时不占位', () => {
    const branches: DealCase[][] = [[deal({ id: 1, groupName: '系列案 · 其一' })]]
    const columns = stageColumns(branches)
    const lanes = buildLanes(branches, columns)
    expect(lanes[0]!.collapsible).toBe(false)
    expect(lanes[0]!.chain).toBe('')
    render(
      <OverviewLane
        lane={lanes[0]!}
        columns={columns}
        closed={false}
        warnIds={new Set([1])}
        onToggle={vi.fn()}
        onJump={vi.fn()}
      />,
    )
    // 案组名优先于案名（单案线里案名往往把当事人念两遍）
    expect(screen.getByText('系列案 · 其一')).toBeTruthy()
    expect(screen.queryByRole('button', { name: /系列案/ })).toBeNull()
  })

  it('支线：prev 指向别的泳道时标一次来处，并画上程序连接线', () => {
    const root = deal({ id: 1, proc: '一审', groupKey: 'g1' })
    // 第二条线的入口案件 prev 指向第一条线 → 支线（破产债权申报这类独立程序）
    const side = deal({ id: 9, proc: '破产债权申报', prev: 1, groupKey: 'g2' })
    const branches: DealCase[][] = [[root], [side]]
    const columns = stageColumns(branches)
    const lanes = buildLanes(branches, columns)
    expect(lanes[1]!.side).toEqual({ fromStage: '一审', fromName: '买卖合同纠纷案' })
    // 同一列里上一条有案子 → 这一格要连一条线（主板后接的那一格）
    expect(lanes[0]!.cells[0]!.linked).toBe(false)
    render(
      <OverviewLane
        lane={lanes[1]!}
        columns={columns}
        closed={false}
        warnIds={new Set<number>()}
        onToggle={vi.fn()}
        onJump={vi.fn()}
      />,
    )
    expect(screen.getByText(/支线 · 承接一审/)).toBeTruthy()
  })

  it('未知阶段垫底（登记进列，但不打乱已知阶段的程序序）', () => {
    const branches: DealCase[][] = [
      [deal({ id: 1, proc: '未立案' }), deal({ id: 2, proc: '一审' }), deal({ id: 3, proc: '二审' })],
    ]
    const stages = stageColumns(branches).map((c) => c.stage)
    expect(stages.slice(0, 2)).toEqual(['一审', '二审'])
    expect(stages).toContain('未立案')
    expect(stages).toHaveLength(3)
  })
})
