// @vitest-environment jsdom
/**
 * 「✦ 交给 Bot」页签：**这里不造第二套对话**，只把草稿整理成一段可读文字交出去。
 *
 * 钉三件事：
 * 1. 草稿预览必须**完整**：空名字显示「未命名阶段」、验收与交付物都要列出来——
 *    律师交出去前要能核对清单，漏一项他就得回 Bot 里重问一遍。
 * 2. 层级要能看出来（子阶段缩进 + `1.1` 编号）：这是「几步、哪步下面还有子步」的信息。
 * 3. 交出去的 prompt 带项目名（`title` 空时退化成「本项目」），免得 Bot 再问一次
 *    「哪个项目」。
 */
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { PhaseHandoffPane } from './PhaseHandoffPane'
import type { PhaseNode } from './special-phase-tree'

function node(over: Partial<PhaseNode> = {}): PhaseNode {
  return { key: 'ph_1', name: '尽职调查', acceptance: '', open: false, startDate: '', folders: [], deliverables: [], ...over }
}

function doc(id: string, name: string): PhaseNode['deliverables'][number] {
  return { id, date: '', name, version: '', state: 'todo', planned: true }
}

function setup(draft: PhaseNode[], title = '某某酒店顾问项目') {
  const onHandoff = vi.fn()
  const view = render(<PhaseHandoffPane draft={draft} title={title} onHandoff={onHandoff} />)
  return { ...view, onHandoff }
}

describe('PhaseHandoffPane', () => {
  it('空草稿时说明可以让 Bot 先出骨架，交出去的 prompt 也明说「还没有阶段」', () => {
    const { onHandoff } = setup([], '')

    expect(screen.getByText('草稿（0 个阶段）')).toBeTruthy()
    expect(screen.getByText('还没有阶段，可以让 Bot 先出骨架。')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: '把草稿交给 Bot' }))
    expect(onHandoff).toHaveBeenCalledTimes(1)
    const prompt = onHandoff.mock.calls[0]?.[0] as string
    // 没传项目名时用「本项目」兜底，不能出现「项目：」后面空着
    expect(prompt).toContain('【设计阶段】项目：本项目')
    expect(prompt).toContain('（还没有阶段）')
  })

  it('逐条列出阶段、验收标准与交付物，空名字不吞行', () => {
    setup([
      node({ key: 'a', name: '尽职调查', acceptance: '报告经合伙人复核', deliverables: [doc('d1', '《尽调报告》'), doc('d2', '《清单》')] }),
      node({ key: 'b', name: '', deliverables: [] }),
    ])

    expect(screen.getByText('草稿（2 个阶段）')).toBeTruthy()
    expect(screen.getByText('尽职调查', { exact: false })).toBeTruthy()
    // 名字空着也要占一行（「未命名阶段」），否则律师看不出这里有一步没命名
    expect(screen.getByText('未命名阶段', { exact: false })).toBeTruthy()
    expect(screen.getByText('｜验收：报告经合伙人复核', { exact: false })).toBeTruthy()
    expect(screen.getByText('｜交付物：《尽调报告》、《清单》', { exact: false })).toBeTruthy()
  })

  it('子阶段带编号并缩进一级（14px × (depth-1)）', () => {
    const { container } = setup([node({ key: 'a', name: '尽职调查', folders: [node({ key: 'a1', name: '职工安置' })] })])

    expect(screen.getByText('草稿（2 个阶段）')).toBeTruthy()
    const rows = [...container.querySelectorAll('li')]
    expect(rows.map((li) => li.style.paddingLeft)).toEqual(['0px', '14px'])
    expect(rows[0]?.textContent).toBe('1 尽职调查')
    expect(rows[1]?.textContent).toBe('1.1 职工安置')
  })
})
