/**
 * 交给 Bot 的第一句：把草稿写成大纲（不是 JSON）。
 *
 * 钉住三件事：层级编号与缩进靠 `no`（1 / 1.1）、验收标准与交付物都带上、
 * 空草稿也要能交过去（否则「先聊出骨架」这条路走不通）。
 */
import { describe, expect, it } from 'vitest'

import { buildHandoffPrompt } from './phase-handoff-prompt'
import type { PhaseNode } from './special-phase-tree'

function node(name: string, over: Partial<PhaseNode> = {}): PhaseNode {
  return { key: over.key ?? name, name, acceptance: '', open: false, startDate: '', folders: [], deliverables: [], ...over }
}

describe('buildHandoffPrompt', () => {
  it('项目名 + 编号大纲 + 验收标准 + 交付物', () => {
    const tree = [
      node('尽职调查', {
        key: 'a',
        acceptance: '《尽调报告》定稿',
        deliverables: [
          { id: 'd1', date: '', name: '《尽调清单》', version: '', state: 'todo', planned: true },
          { id: 'd2', date: '', name: '《尽调报告》', version: '', state: 'todo', planned: true },
        ],
      }),
      node('方案设计', { key: 'b', folders: [node('职工安置', { key: 'b1' })] }),
    ]
    const text = buildHandoffPrompt(tree, '某关厂清盘项目')
    expect(text).toContain('【设计阶段】项目：某关厂清盘项目')
    expect(text).toContain('1. 尽职调查｜验收：《尽调报告》定稿｜交付物：《尽调清单》、《尽调报告》')
    expect(text).toContain('2. 方案设计')
    expect(text).toContain('2.1. 职工安置')
    // 最后留一句给律师补要求：交过去之后还要说话，不是自动改
    expect(text).toContain('请按下面的要求调整')
  })

  it('空草稿也能交（先聊出骨架）', () => {
    const text = buildHandoffPrompt([], '')
    expect(text).toContain('【设计阶段】项目：本项目')
    expect(text).toContain('（还没有阶段）')
  })
})
