// @vitest-environment jsdom
/**
 * `ui_phase_design_apply` 的执行器：只广播事件、不写库。
 *
 * 钉住两件事：**形状不对要报 `invalid_args`**（模型下一轮能改参数），
 * **合法时广播的是同一份载荷**（页面侧按它起稿），并且不返回「已保存」这种假话。
 */
import { describe, expect, it, vi } from 'vitest'

import type { UiToolPorts } from '@/features/copilot/ui-tools/contract'

import { PHASE_DESIGN_APPLY_EVENT, type PhaseDesignApplyDetail } from './components/deal-detail/phase-design-events'
import { uiActions } from './ui-actions'

const action = uiActions.find((a) => a.action === 'ui_phase_design_apply')!

function ports(dispatch = vi.fn()): UiToolPorts {
  return {
    navigate: vi.fn(),
    currentPath: () => '/projects/457',
    toast: vi.fn(),
    dispatch,
    openCopilot: vi.fn(),
  }
}

describe('ui_phase_design_apply', () => {
  it('合法树 → 广播事件，detail 带整棵树', () => {
    const dispatch = vi.fn()
    const out = action.execute({ stages: [{ name: '尽职调查', deliverables: ['《报告》'] }] }, ports(dispatch))
    expect(out).toEqual({ ok: true, detail: '已把 1 个阶段写进草稿（还没保存）' })
    expect(dispatch).toHaveBeenCalledWith(PHASE_DESIGN_APPLY_EVENT, {
      stages: [{ name: '尽职调查', deliverables: ['《报告》'] }],
    })
  })

  it('子阶段一起计数（模型据此知道改了几个）', () => {
    const out = action.execute(
      { stages: [{ name: 'A', children: [{ name: 'A1' }, { name: 'A2' }] }, { name: 'B' }] },
      ports(),
    )
    expect(out).toMatchObject({ ok: true, detail: '已把 4 个阶段写进草稿（还没保存）' })
  })

  it('stages 不是数组 → invalid_args，且什么都不广播', () => {
    const dispatch = vi.fn()
    const out = action.execute({ stages: 'nope' }, ports(dispatch))
    expect(out).toMatchObject({ ok: false, code: 'invalid_args' })
    expect(dispatch).not.toHaveBeenCalled()
  })

  it('空数组也是错：要整棵树，不是空补丁', () => {
    const out = action.execute({ stages: [] }, ports())
    expect(out).toMatchObject({ ok: false, code: 'invalid_args' })
  })
})

describe('载荷形状', () => {
  it('detail 类型就是页面消费的那一份', () => {
    const detail: PhaseDesignApplyDetail = { stages: [{ name: 'A' }] }
    expect(detail.stages[0]!.name).toBe('A')
  })
})
