// @vitest-environment jsdom
/**
 * 非诉页的周期轴：两种工作脊椎（常法 = 服务事项刻度 / 专项 = 阶段里程碑）共用一条轴。
 *
 * 钉四件事：
 * 1. **合同没填满起止日就整条轴不渲染**——没有起止日就算不出比例，画一条空轴只会
 *    让人以为「服务期是 0 天」。判据与卡内进度条同源（`canDrawTermBar`）。
 * 2. 专项页的刻度只放**有开始日**的阶段（没有开始日的阶段不该凭空落在轴上）。
 * 3. 图例是「已完成 / 全部」，不是「当前第几个」——两者读起来完全不同。
 * 4. 刻度语义互斥：专项传里程碑、常法传事项，同一个轴不能两套刻度混画。
 */
import { render, screen } from '@testing-library/react'
import type { ComponentProps } from 'react'
import { describe, expect, it } from 'vitest'

import { NonLitTermBar } from './NonLitTermBar'
import type { PhaseNode } from './special-phase-tree'

function node(over: Partial<PhaseNode> = {}): PhaseNode {
  return { key: 'ph_1', name: '尽职调查', acceptance: '', open: false, startDate: '', folders: [], deliverables: [], ...over }
}

const TREE: PhaseNode[] = [
  node({ key: 'p1', name: '尽职调查', startDate: '2026-02-01', state: 'done' }),
  node({ key: 'p2', name: '方案设计', startDate: '2026-05-01', state: 'doing' }),
  node({ key: 'p3', name: '职工安置', startDate: '2026-08-01', state: 'todo' }),
  // 没有开始日：不该出现在轴上（否则里程碑会全部挤在左端）
  node({ key: 'p4', name: '交割', startDate: '' }),
]

function setup(over: Partial<ComponentProps<typeof NonLitTermBar>> = {}) {
  return render(
    <NonLitTermBar
      from="2026-01-01"
      to="2026-12-31"
      today="2026-11-20"
      isSpecial={false}
      tree={[]}
      serviceItems={[]}
      {...over}
    />,
  )
}

describe('NonLitTermBar：渲染门槛', () => {
  it('起止日缺一端就整条轴不渲染（比例算不出来，不能画一条假轴）', () => {
    const { container: noStart } = setup({ from: '' })
    expect(noStart.firstElementChild).toBeNull()

    const { container: noEnd } = setup({ to: '' })
    expect(noEnd.firstElementChild).toBeNull()
  })
})

describe('NonLitTermBar：专项页（阶段里程碑）', () => {
  it('轴标题是「项目周期」，图例读「阶段 已完成 / 全部阶段数」', () => {
    setup({ isSpecial: true, tree: TREE })

    expect(screen.getByText('项目周期')).toBeTruthy()
    // 分母是整棵树（含没有开始日的阶段），分子是已完成的那一步
    expect(screen.getByText('阶段 1 / 4')).toBeTruthy()
  })

  it('只有带开始日的阶段上轴，且按状态分三种刻度（done / doing / todo）', () => {
    setup({ isSpecial: true, tree: TREE })

    expect(screen.getByTitle('2026-02-01 · 尽职调查').className).toContain('bg-muted-foreground/60')
    expect(screen.getByTitle('2026-05-01 · 方案设计').className).toContain('border-foreground')
    expect(screen.getByTitle('2026-08-01 · 职工安置').className).toContain('border-dashed')
    // 没有开始日的那一步不上轴
    expect(screen.queryByTitle(/交割/)).toBeNull()
  })

  it('空阶段树时不编图例（没有阶段就别写「阶段 0 / 0」）', () => {
    const { container } = setup({ isSpecial: true, tree: [] })

    expect(screen.getByText('项目周期')).toBeTruthy()
    expect(container.textContent).not.toContain('阶段 ')
  })
})

describe('NonLitTermBar：常法页（服务事项刻度）', () => {
  it('轴标题退回「服务期」，事项按日落到轴上并汇总成「N 天有事项 · 共 M 项」', () => {
    const { container } = setup({
      serviceItems: [
        { date: '2026-03-05', kind: '咨询', title: '合同审查', status: 'done' },
        { date: '2026-03-05', kind: '咨询', title: '补充协议', status: 'doing' },
        { date: '2026-06-11', kind: '咨询', title: '股权交割', status: 'done' },
      ],
    })

    expect(screen.getByText('服务期')).toBeTruthy()
    // 同一天的两条事项合成一个刻度，但计数仍是 2 项
    expect(screen.getByTitle(/2026-03-05 · 2 项/)).toBeTruthy()
    expect(container.textContent).toContain('2 天有事项 · 共 3 项')
  })
})
