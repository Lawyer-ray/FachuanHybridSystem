// @vitest-environment jsdom
/**
 * 项目总览是泳道图，不是 ARIA 树：`role="tree"` 是「缩进树」时代的残留，而 tree 的
 * 必备后代 treeitem/group 一个都没有，读屏器只会念「树，0 项」。
 */

import { render, screen, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import type { DealCase } from '../../types'
import { CaseTreeOverview } from './CaseTreeOverview'

function deal(over: Partial<DealCase> = {}): DealCase {
  return {
    id: 1,
    name: '甲案',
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

describe('CaseTreeOverview：诉讼程序图的容器语义', () => {
  it('容器是带区域名的 group，不是 tree，内部也没有 treeitem', () => {
    render(
      <CaseTreeOverview
        cases={[deal({ id: 1, name: '甲案' }), deal({ id: 2, name: '乙案', prev: 1, proc: '二审' })]}
        onJump={vi.fn()}
      />,
    )
    expect(screen.queryByRole('tree')).toBeNull()
    const chart = screen.getByRole('group', { name: '项目总览' })
    expect(within(chart).queryAllByRole('treeitem')).toHaveLength(0)
    // 图本身照常：两个案件各一个跳转入口
    expect(within(chart).getAllByTitle(/^跳到 /)).toHaveLength(2)
  })
})
