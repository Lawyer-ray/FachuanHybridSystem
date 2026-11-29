// @vitest-environment jsdom
/**
 * 项目编辑 · 基本信息。规则都是「保存前就挡住后端会拒的东西」：
 * ① 换案型要**顺手剔掉不再合法的代理阶段**——留给后端打回只是把错误推迟到点保存时；
 * ② 归档状态的提示要说清「会把在办案件一起结案」，这是不可逆动作；
 * ③ 后端不接受代理阶段的案型（涉外/专项/常法）**干脆不显示这个控件**，
 *    显示出来再报「无效的代理阶段」是最糟的形态。
 */
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import type { ProjectEditForm } from './project-edit-form'
import { BasicFieldsSection } from './BasicFieldsSection'

const baseForm = (patch: Partial<ProjectEditForm> = {}): ProjectEditForm =>
  ({
    name: '某市百货有限公司诉乙某买卖合同纠纷',
    caseType: 'civil',
    status: 'active',
    specified: '2026-11-01',
    from: '',
    to: '',
    isFiled: false,
    stages: ['first_trial', 'second_trial'],
    ...patch,
  }) as ProjectEditForm

describe('字段与错误提示', () => {
  it('名称改动回传 patch；错误与提示按传入显示', () => {
    const onChange = vi.fn()
    render(<BasicFieldsSection form={baseForm()} errors={{ name: '名称必填' }} onChange={onChange} />)

    expect(screen.getByText('名称必填')).toBeTruthy()
    fireEvent.change(screen.getByPlaceholderText('例：某某银行诉某某金融借款合同纠纷'), {
      target: { value: '改名' },
    })
    expect(onChange).toHaveBeenCalledWith({ name: '改名' })
  })

  it('日期与建档勾选各自回传', () => {
    const onChange = vi.fn()
    render(<BasicFieldsSection form={baseForm()} errors={{}} onChange={onChange} />)

    fireEvent.change(screen.getAllByDisplayValue('2026-11-01')[0]!, { target: { value: '2026-11-05' } })
    expect(onChange).toHaveBeenCalledWith({ specified: '2026-11-05' })

    fireEvent.click(screen.getByRole('checkbox', { name: /已建档/ }))
    expect(onChange).toHaveBeenCalledWith({ isFiled: true })
  })
})

describe('案型切换：顺手剔除不合法的代理阶段', () => {
  it('换案型时只保留新案型仍允许的阶段', () => {
    const onChange = vi.fn()
    render(<BasicFieldsSection form={baseForm()} errors={{}} onChange={onChange} />)

    // label 里还挂着 hint 文案，getByLabelText 认不出；按顺序取第 1 个 combobox = 案件类型
    fireEvent.change(screen.getAllByRole('combobox')[0]!, { target: { value: 'special' } })

    const patch = onChange.mock.calls[0]![0] as ProjectEditForm
    expect(patch.caseType).toBe('special')
    // 非诉不接民事诉讼的阶段 → stages 被清空（而不是原样带过去等后端打回）
    expect(patch.stages).toEqual([])
  })

  it('案型不变时阶段原样保留', () => {
    const onChange = vi.fn()
    render(<BasicFieldsSection form={baseForm()} errors={{}} onChange={onChange} />)
    fireEvent.change(screen.getAllByRole('combobox')[0]!, { target: { value: 'civil' } })
    expect((onChange.mock.calls[0]![0] as ProjectEditForm).stages).toEqual(['first_trial', 'second_trial'])
  })
})

describe('项目状态提示', () => {
  it('归档状态要提示不可逆（会把在办案件一起结案）', () => {
    render(<BasicFieldsSection form={baseForm({ status: 'archived' })} errors={{}} onChange={vi.fn()} />)
    expect(screen.getByText('归档会把本项目下所有在办案件一起结案（不可逆）')).toBeTruthy()
  })

  it('在办状态不显示那条提示', () => {
    render(<BasicFieldsSection form={baseForm()} errors={{}} onChange={vi.fn()} />)
    expect(screen.queryByText('归档会把本项目下所有在办案件一起结案（不可逆）')).toBeNull()
  })
})

describe('代理阶段', () => {
  it('勾选 / 取消都回传完整 stages（勾上是追加、取消是过滤）', () => {
    const onChange = vi.fn()
    render(<BasicFieldsSection form={baseForm({ stages: [] })} errors={{}} onChange={onChange} />)

    const boxes = screen.getAllByRole('checkbox').filter((el) => el !== screen.getByRole('checkbox', { name: /已建档/ }))
    fireEvent.click(boxes[0]!)
    expect((onChange.mock.calls[0]![0] as ProjectEditForm).stages.length).toBe(1)

    onChange.mockClear()
    const checked = screen.getAllByRole('checkbox').find((el) => (el as HTMLInputElement).checked)
    if (checked) {
      fireEvent.click(checked)
      expect((onChange.mock.calls[0]![0] as ProjectEditForm).stages).toEqual([])
    }
  })

  it('阶段错误的优先级高于说明文案', () => {
    render(<BasicFieldsSection form={baseForm()} errors={{ stages: '至少选一个阶段' }} onChange={vi.fn()} />)
    expect(screen.getByText('至少选一个阶段')).toBeTruthy()
    expect(screen.queryByText(/这里勾的只是/)).toBeNull()
  })

  it('后端不接受阶段的案型不显示这个控件（显示再报错是最糟形态）', () => {
    render(<BasicFieldsSection form={baseForm({ caseType: 'special' })} errors={{}} onChange={vi.fn()} />)
    expect(screen.queryByText('代理阶段')).toBeNull()
  })
})
