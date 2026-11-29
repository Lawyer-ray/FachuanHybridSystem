// @vitest-environment jsdom
/**
 * 待认领列表的渲染段：**组走红票卡、单行走普通行**，不串。
 *
 * 这是财务口径的关键分工：一个「红票冲红重开」组是**一件事**（原票 + 红票 + 新票），
 * 交给红票卡一次请求完成；把它拆成三行普通票会出现「只认了红票没认新票」这种
 * 半截状态，账就对不上。所以这里钉住分派，以及两个兜底：
 * ① 组内找不到红票（数据异常）→ 跳过整组，不 panic；
 * ② `new_intake_id` 可为空 → 传 null，由后端按组内成员自己认。
 */
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import type { InvoiceIntake } from '../types'

vi.mock('../domain', () => ({
  isRed: (intake: { id: number }) => intake.id === 1,
}))
vi.mock('./RedReenactCard', () => ({
  RedReenactCard: (props: {
    group: { group_key: string }
    busy: boolean
    onConfirmReenact: () => void
    onConfirmOnly: () => void
    onReparse: () => void
    onDetail: () => void
  }) => (
    <div data-testid={`red-${props.group.group_key}`} data-busy={String(props.busy)}>
      <button type="button" onClick={props.onConfirmReenact}>整组</button>
      <button type="button" onClick={props.onConfirmOnly}>仅红票</button>
      <button type="button" onClick={props.onReparse}>重解析</button>
      <button type="button" onClick={props.onDetail}>红票详情</button>
    </div>
  ),
}))
vi.mock('./InvoiceIntakeRow', () => ({
  InvoiceIntakeRow: (props: { intake: { id: number }; busy: boolean; onConfirm: () => void; onChange: () => void; onDetail: () => void }) => (
    <div data-testid={`row-${props.intake.id}`} data-busy={String(props.busy)}>
      <button type="button" onClick={props.onConfirm}>确认</button>
      <button type="button" onClick={props.onChange}>改判</button>
      <button type="button" onClick={props.onDetail}>详情</button>
    </div>
  ),
}))

import { PendingInvoiceList } from './PendingInvoiceList'

const intake = (id: number, patch: Record<string, unknown> = {}) => ({ id, ...patch }) as unknown as InvoiceIntake
const group = (groupKey: string, items: InvoiceIntake[]) =>
  ({ groupKey, items }) as unknown as Parameters<typeof PendingInvoiceList>[0]['groups'][number]

function setup(overrides: Partial<Parameters<typeof PendingInvoiceList>[0]> = {}) {
  const props = {
    groups: [],
    standalones: [],
    busy: false,
    redBusy: false,
    onConfirmRow: vi.fn(),
    onChangeRow: vi.fn(),
    onDetail: vi.fn(),
    onConfirmReenact: vi.fn(),
    onConfirmRedOnly: vi.fn(),
    onReparse: vi.fn(),
    ...overrides,
  }
  return { ...render(<PendingInvoiceList {...props} />), props }
}

describe('分派：组走红票卡，单行走普通行', () => {
  it('单行只渲染普通行，并把 busy 透传', () => {
    setup({ standalones: [intake(2)], busy: true })
    expect(screen.getByTestId('row-2').dataset.busy).toBe('true')
    expect(screen.queryByTestId('red-g1')).toBeNull()
  })

  it('组渲染成红票卡（同一件事一次请求），redBusy 透传', () => {
    setup({
      groups: [group('g1', [intake(1, { reatch_group: { group_key: 'g1', reissue: { intake_id: 9 } } })])],
      redBusy: true,
    })
    expect(screen.getByTestId('red-g1').dataset.busy).toBe('true')
  })

  it('组内没有红票（数据异常）时整组跳过，不抛错', () => {
    expect(() => setup({ groups: [group('bad', [intake(7)])] })).not.toThrow()
    expect(screen.queryByTestId('red-bad')).toBeNull()
  })

  it('红票不在 reatch_group 里时也跳过', () => {
    setup({ groups: [group('g2', [intake(1)])] })
    expect(screen.queryByTestId('red-g2')).toBeNull()
  })
})

describe('每个按钮落到对应回调', () => {
  it('红票卡四件：整组 / 仅红票 / 重解析 / 详情', () => {
    const { props } = setup({
      groups: [group('g1', [intake(1, { reatch_group: { group_key: 'g1', reissue: { intake_id: 9 } } })])],
    })

    fireEvent.click(screen.getByRole('button', { name: '整组' }))
    expect(props.onConfirmReenact).toHaveBeenCalledWith(expect.objectContaining({ id: 1 }), 9)

    fireEvent.click(screen.getByRole('button', { name: '仅红票' }))
    expect(props.onConfirmRedOnly).toHaveBeenCalledWith(expect.objectContaining({ id: 1 }))

    fireEvent.click(screen.getByRole('button', { name: '重解析' }))
    expect(props.onReparse).toHaveBeenCalledWith(expect.objectContaining({ id: 1 }))

    fireEvent.click(screen.getByRole('button', { name: '红票详情' }))
    expect(props.onDetail).toHaveBeenCalledWith(expect.objectContaining({ id: 1 }))
  })

  it('组里没有 reissue 时整组确认传 null（后端按组内成员自己认）', () => {
    const { props } = setup({ groups: [group('g3', [intake(1, { reatch_group: { group_key: 'g3' } })])] })
    fireEvent.click(screen.getByRole('button', { name: '整组' }))
    expect(props.onConfirmReenact).toHaveBeenCalledWith(expect.objectContaining({ id: 1 }), null)
  })

  it('普通行三件：确认 / 改判 / 详情', () => {
    const { props } = setup({ standalones: [intake(2)] })

    fireEvent.click(screen.getByRole('button', { name: '确认' }))
    expect(props.onConfirmRow).toHaveBeenCalledWith(expect.objectContaining({ id: 2 }))

    fireEvent.click(screen.getByRole('button', { name: '改判' }))
    expect(props.onChangeRow).toHaveBeenCalledWith(expect.objectContaining({ id: 2 }))

    fireEvent.click(screen.getByRole('button', { name: '详情' }))
    expect(props.onDetail).toHaveBeenCalledWith(expect.objectContaining({ id: 2 }))
  })
})
