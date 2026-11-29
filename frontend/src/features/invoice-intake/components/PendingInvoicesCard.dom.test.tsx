// @vitest-environment jsdom
/**
 * 首页「待认领发票」卡：**三种状态必须分得开**，且每个入口落到正确的 mutation。
 *
 * 为什么值得单独测：
 * ① 「加载失败」和「没有待办」长得像就会把服务端故障读成「今天没发票」——
 *    财务线的漏账就是这样静默发生的；
 * ② 红票冲红重开是「一件事两条 intake」，整组确认 / 仅红票 / 重新解析三个入口
 *    调错一个就是财务口径错；
 * ③ 改判（换项目）时**不能带 paymentId**：原预选收款是相对原建议合同算的。
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => {
  const mutate = vi.fn()
  const refetch = vi.fn()
  const state = {
    data: [] as unknown[],
    isLoading: false,
    isError: false,
    error: null as unknown,
    refetch,
  }
  return {
    state,
    refetch,
    confirmMutate: mutate,
    redReenactMutate: vi.fn(),
    redOnlyMutate: vi.fn(),
    reparseMutate: vi.fn(),
    pending: { isPending: false },
    confirmOptions: null as null | { onConfirmed?: (r: unknown) => void },
    splitGroups: [] as unknown[],
    splitStandalones: [] as unknown[],
    badge: 0,
  }
})

vi.mock('../hooks/use-pending-invoices', () => ({
  usePendingInvoices: () => h.state,
  useConfirmInvoiceIntake: (options: { onConfirmed?: (r: unknown) => void }) => {
    h.confirmOptions = options
    return { mutate: h.confirmMutate, isPending: h.pending.isPending }
  },
  useConfirmRedReenact: () => ({ mutate: h.redReenactMutate, isPending: false }),
  useConfirmRedOnly: () => ({ mutate: h.redOnlyMutate, isPending: false }),
  useReparseIntake: () => ({ mutate: h.reparseMutate, isPending: false }),
}))
vi.mock('../domain', () => ({
  splitByRedGroup: () => ({ groups: h.splitGroups, standalones: h.splitStandalones }),
  pendingBadgeCount: () => h.badge,
}))
vi.mock('@/lib/errors', () => ({
  errMessage: (e: unknown, fallback: string) => (e instanceof Error ? e.message : fallback),
}))
vi.mock('./PendingInvoiceList', () => ({
  PendingInvoiceList: (props: Record<string, never> & {
    groups: unknown[]
    standalones: { id: number }[]
    busy: boolean
    redBusy: boolean
    onConfirmRow: (row: { id: number }) => void
    onChangeRow: (row: { id: number }) => void
    onDetail: (row: { id: number }) => void
    onConfirmReenact: (red: { id: string }, newId: number) => void
    onConfirmRedOnly: (red: { id: string }) => void
    onReparse: (red: { id: string }) => void
  }) => (
    <div data-testid="list" data-busy={String(props.busy)} data-red-busy={String(props.redBusy)}>
      <span data-testid="list-counts">{`${props.groups.length}/${props.standalones.length}`}</span>
      {props.standalones.map((row) => (
        <span key={row.id}>
          <button type="button" onClick={() => props.onConfirmRow(row)}>{`确认-${row.id}`}</button>
          <button type="button" onClick={() => props.onChangeRow(row)}>{`改判-${row.id}`}</button>
          <button type="button" onClick={() => props.onDetail(row)}>{`详情-${row.id}`}</button>
        </span>
      ))}
      <button type="button" onClick={() => props.onConfirmReenact({ id: 'red1' }, 11)}>整组确认</button>
      <button type="button" onClick={() => props.onConfirmRedOnly({ id: 'red1' })}>仅红票</button>
      <button type="button" onClick={() => props.onReparse({ id: 'red1' })}>重新解析</button>
    </div>
  ),
}))
vi.mock('./ContractPicker', () => ({
  ContractPicker: (props: { open: boolean; onOpenChange: (v: boolean) => void; onPick: (id: number) => void }) =>
    props.open ? (
      <div data-testid="picker">
        <button type="button" onClick={() => props.onPick(448)}>选这个项目</button>
        <button type="button" onClick={() => props.onOpenChange(false)}>关闭改判</button>
      </div>
    ) : null,
}))
vi.mock('./InvoiceDetailDialog', () => ({
  InvoiceDetailDialog: (props: {
    open: boolean
    intake: { id: number } | null
    onConfirm: (row: { id: number }) => void
    onClose: () => void
  }) =>
    props.open ? (
      <div data-testid="detail">
        <button type="button" onClick={() => props.onConfirm(props.intake!)}>详情里确认</button>
        <button type="button" onClick={() => props.onClose()}>关闭详情</button>
      </div>
    ) : null,
}))
vi.mock('./ConfirmedInvoiceRow', () => ({
  ConfirmedInvoiceRow: ({ row }: { row: { intakeId: string } }) => (
    <div data-testid="confirmed">{`已确认-${row.intakeId}`}</div>
  ),
}))

import { PendingInvoicesCard } from './PendingInvoicesCard'

beforeEach(() => {
  vi.clearAllMocks()
  h.state.data = []
  h.state.isLoading = false
  h.state.isError = false
  h.state.error = null
  h.splitGroups = []
  h.splitStandalones = []
  h.badge = 0
  h.pending.isPending = false
})

describe('三种状态不能混', () => {
  it('加载中只显示载入提示', () => {
    h.state.isLoading = true
    render(<PendingInvoicesCard />)
    expect(screen.getByText('正在载入…')).toBeTruthy()
    expect(screen.queryByText('暂无待认领发票')).toBeNull()
    expect(screen.queryByTestId('list')).toBeNull()
  })

  it('失败要显示原因 + 重试，且**不能**显示成空态', async () => {
    h.state.isError = true
    h.state.error = new Error('服务暂时不可用')
    render(<PendingInvoicesCard />)

    expect(screen.getByText('服务暂时不可用')).toBeTruthy()
    expect(screen.queryByText('暂无待认领发票')).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: '重试' }))
    await waitFor(() => expect(h.refetch).toHaveBeenCalled())
  })

  it('失败但没有异常对象时用兜底文案', () => {
    h.state.isError = true
    render(<PendingInvoicesCard />)
    expect(screen.getByText('待认领发票加载失败')).toBeTruthy()
  })

  it('空态：完整卡片说两句引导，bare 模式压成一行', () => {
    const { unmount } = render(<PendingInvoicesCard />)
    expect(screen.getByText('财务发来发票邮件后会自动出现在这里')).toBeTruthy()
    unmount()

    render(<PendingInvoicesCard bare />)
    expect(screen.getByText('暂无待认领发票')).toBeTruthy()
    expect(screen.queryByText('财务发来发票邮件后会自动出现在这里')).toBeNull()
  })
})

describe('有数据：角标与列表', () => {
  it('非 bare 用 CardHead 的 count 显示件数；bare 模式不渲染卡头', () => {
    h.splitStandalones = [{ id: 1 }, { id: 2 }]
    h.badge = 2

    const { unmount } = render(<PendingInvoicesCard />)
    expect(screen.getByText('待认领发票')).toBeTruthy()
    expect(screen.getByText('2 件')).toBeTruthy()
    expect(screen.getByTestId('list-counts').textContent).toBe('0/2')
    unmount()

    render(<PendingInvoicesCard bare />)
    expect(screen.queryByText('2 件')).toBeNull()
    expect(screen.getByTestId('list')).toBeTruthy()
  })

  it('busy 透传（确认进行中时行内按钮应由列表禁用）', () => {
    h.splitStandalones = [{ id: 1 }]
    h.badge = 1
    h.pending.isPending = true
    render(<PendingInvoicesCard />)
    expect(screen.getByTestId('list').dataset.busy).toBe('true')
    expect(screen.getByTestId('list').dataset.redBusy).toBe('false')
  })
})

describe('每个入口落到正确的 mutation', () => {
  beforeEach(() => {
    h.splitStandalones = [{ id: 1 }]
    h.badge = 1
  })

  it('行内确认 / 整组确认 / 仅红票 / 重新解析', () => {
    render(<PendingInvoicesCard />)

    fireEvent.click(screen.getByRole('button', { name: '确认-1' }))
    expect(h.confirmMutate).toHaveBeenCalledWith({ id: 1 })

    fireEvent.click(screen.getByRole('button', { name: '整组确认' }))
    expect(h.redReenactMutate).toHaveBeenCalledWith({ id: 'red1', newIntakeId: 11 })

    fireEvent.click(screen.getByRole('button', { name: '仅红票' }))
    expect(h.redOnlyMutate).toHaveBeenCalledWith({ id: 'red1' })

    fireEvent.click(screen.getByRole('button', { name: '重新解析' }))
    expect(h.reparseMutate).toHaveBeenCalledWith('red1')
  })

  it('改判：换项目时**不带** paymentId，关闭只收起弹窗', () => {
    render(<PendingInvoicesCard />)

    fireEvent.click(screen.getByRole('button', { name: '改判-1' }))
    expect(screen.getByTestId('picker')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: '选这个项目' }))
    expect(h.confirmMutate).toHaveBeenCalledWith({ id: 1, contractId: 448 })
    expect(h.confirmMutate.mock.calls.at(-1)![0]).not.toHaveProperty('paymentId')

    fireEvent.click(screen.getByRole('button', { name: '关闭改判' }))
    expect(screen.queryByTestId('picker')).toBeNull()
  })

  it('详情：确认会先关弹窗再提交；直接关只收起', () => {
    render(<PendingInvoicesCard />)

    fireEvent.click(screen.getByRole('button', { name: '详情-1' }))
    expect(screen.getByTestId('detail')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: '详情里确认' }))
    expect(h.confirmMutate).toHaveBeenCalledWith({ id: 1 })
    expect(screen.queryByTestId('detail')).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: '详情-1' }))
    fireEvent.click(screen.getByRole('button', { name: '关闭详情' }))
    expect(screen.queryByTestId('detail')).toBeNull()
  })

  it('确认回调把刚确认的行留在原地（本次浏览期间可复制）', async () => {
    render(<PendingInvoicesCard />)
    expect(screen.queryByTestId('confirmed')).toBeNull()

    h.confirmOptions?.onConfirmed?.({ intakeId: 's1', invoiceId: 12, displayFilename: '发票.pdf' })
    await waitFor(() => expect(screen.getByTestId('confirmed')).toBeTruthy())
    expect(screen.getByText('已确认-s1')).toBeTruthy()
  })
})
