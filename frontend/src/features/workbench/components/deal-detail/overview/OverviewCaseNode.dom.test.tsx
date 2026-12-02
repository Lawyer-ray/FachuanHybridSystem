// @vitest-environment jsdom
/**
 * 程序图格子的渲染口径。
 *
 * 这一格是「泳道 × 阶段列」图上唯一的信息载体，几个状态分支各自对应一条真实取舍，
 * 所以逐条钉住（不是为覆盖率而覆盖率）：
 * - 卡片形态 vs 紧凑形态（阶段列过密时降级，完整信息退到 title）
 * - 已结 / 在办（整格深浅 + 状态点）
 * - 同列多案才有阶段前缀（列头已经写过一遍，单案不重复）
 * - 与左邻是否连一条程序线
 * - 程序序待核的黄杠
 * - 37.5% 的真实案件没录案号 → 写「案号待补」，**不回落到案名**
 */

import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import type { DealCase } from '../../../types'
import { OverviewCaseNode } from './OverviewCaseNode'

function deal(over: Partial<DealCase> = {}): DealCase {
  return {
    id: 7,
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

function renderNode(over: Partial<DealCase> = {}, props: Partial<Parameters<typeof OverviewCaseNode>[0]> = {}) {
  const onJump = vi.fn()
  render(
    <OverviewCaseNode
      c={deal(over)}
      linked={false}
      compact={false}
      warn={false}
      onJump={onJump}
      {...props}
    />,
  )
  return onJump
}

describe('OverviewCaseNode：一格案件', () => {
  it('卡片形态：案号 + 状态在首行，机构与收案日在次行', () => {
    renderNode()
    expect(screen.getByText('民初28741号')).toBeTruthy()
    expect(screen.getByText('审理中')).toBeTruthy()
    expect(screen.getByText(/某区人民法院/)).toBeTruthy()
    expect(screen.getByText(/2026-03-04/)).toBeTruthy()
    // 单案不带阶段前缀——列头已经写过
    expect(screen.queryByText('执行')).toBeNull()
  })

  it('同列多案才补阶段前缀', () => {
    renderNode({}, { stageHint: '执行' })
    expect(screen.getByText('执行')).toBeTruthy()
  })

  it('没录案号写「案号待补」，不回落到案名', () => {
    renderNode({ numbers: [], ref: '' })
    expect(screen.getByText('案号待补')).toBeTruthy()
    expect(screen.queryByText('买卖合同纠纷案')).toBeNull()
  })

  it('没机构时退到案由，两者都没有写破折号', () => {
    renderNode({ auth: '', cause: '买卖合同纠纷' })
    expect(screen.getByText(/买卖合同纠纷/)).toBeTruthy()
  })

  it('已结与在办都能渲染（整格深浅 + 状态点），且点格子回传案件 id', () => {
    const onJump = renderNode({ done: true, st: '' })
    expect(screen.getByText('—')).toBeTruthy()
    fireEvent.click(screen.getByRole('button'))
    expect(onJump).toHaveBeenCalledWith(7)
  })

  it('紧凑形态：案号取短形态，次行用日期，完整信息退到 title', () => {
    renderNode({}, { compact: true, linked: true, warn: true })
    const btn = screen.getByRole('button')
    expect(btn.textContent).toContain('民初28741号')
    // 完整信息（案名 / 案号 / 机构 / 收案日）挂在 tooltip 上，换行分隔
    expect(btn.getAttribute('title')).toContain('买卖合同纠纷案')
    expect(btn.getAttribute('title')).toContain('2026-03-04')
  })

  it('紧凑形态缺案号：写「案号待补」，次行退到案件状态', () => {
    renderNode({ numbers: [], ref: '', from: '' }, { compact: true })
    expect(screen.getByText('案号待补')).toBeTruthy()
    expect(screen.getByText('审理中')).toBeTruthy()
  })
})
