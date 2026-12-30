// @vitest-environment jsdom
/**
 * 首页「待认领款项」卡：两种认领路径成功后都要把这一笔留在内存态里（供立刻申请开票）。
 *
 * 钉住的契约：
 * - 空态 / 错误态 / 加载态三种仍分得开，且错误态给重试；
 * - 「确认」走 `confirm.mutate({ id })`，成功回调里用系统建议的项目 push 一行；
 * - 「换个项目」选中并确认后 push 的 contractId/contractName 是**选中的那个**；
 * - 同一笔不重复加（重复点击只留一行）；
 * - 刚认领行只在组件内存里（刷新即清），且 bare / 非 bare 两种模式都显示。
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => {
  const refetch = vi.fn()
  const confirmMutate = vi.fn()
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
    confirmMutate,
    pending: { isPending: false },
  }
})

vi.mock('../hooks/use-pending-intakes', () => ({
  usePendingIntakes: () => h.state,
  useConfirmIntake: () => ({ mutate: h.confirmMutate, isPending: h.pending.isPending }),
}))
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))
vi.mock('@/lib/errors', () => ({
  errMessage: (e: unknown, fallback: string) => (e instanceof Error ? e.message : fallback),
}))
/* 行内「详情」要跳收件箱；卡片自己的 navigate 也需要 router 上下文 */
vi.mock('react-router', () => ({ useNavigate: () => vi.fn() }))
/* ConfirmedIntakeRow 是桩：只展示关键字段，方便断言 push 进去的是什么 */
vi.mock('./ConfirmedIntakeRow', () => ({
  ConfirmedIntakeRow: ({ row }: { row: { intakeId: number; contractId: number; contractName: string; amount: string } }) => (
    <div data-testid="confirmed" data-intake={row.intakeId} data-contract={row.contractId}>
      {`${row.amount}|${row.contractName}`}
    </div>
  ),
}))
vi.mock('./ProjectPicker', () => ({
  ProjectPicker: (props: {
    open: boolean
    onOpenChange: (v: boolean) => void
    onPick: (c: {
      id: number
      name: string
      fee_mode: string
      fixed_amount: string | null
      paid_total: string | null
      outstanding_amount: string | null
      expires_note: string
    }) => void
  }) =>
    props.open ? (
      <div data-testid="picker">
        <button
          type="button"
          onClick={() =>
            props.onPick({
              id: 448,
              name: '李某与某公司买卖合同纠纷',
              fee_mode: '固定收费',
              fixed_amount: '20000.00',
              paid_total: '0.00',
              outstanding_amount: '20000.00',
              expires_note: '',
            })
          }
        >
          选这个项目
        </button>
      </div>
    ) : null,
}))

import { PendingIntakeCard } from './PendingIntakeCard'
import type { Intake, IntakeCandidate } from '../types'

function candidate(over: Partial<IntakeCandidate> = {}): IntakeCandidate {
  return {
    contract_id: 160,
    contract_name: '张某与某公司合同纠纷',
    kind: 'exact',
    score: 1,
    reasons: ['付款人 = 委托人'],
    outstanding_amount: '10000.00',
    fee_mode: 'fixed',
    caveat: '',
    ...over,
  }
}

function intake(over: Partial<Intake> = {}): Intake {
  return {
    id: 7,
    amount: '5000.00',
    received_at: '2026-11-04',
    payer_name: '张三',
    on_behalf_of: '',
    display_payer: '张三',
    status: 'pending',
    status_label: '待确认',
    bank_remark: '',
    suggested_contract_id: 160,
    suggested_contract_name: '张某与某公司合同纠纷',
    confirmed_contract_id: null,
    confirmed_contract_name: null,
    payment_id: null,
    decision_note: '',
    candidates: [candidate()],
    excluded_hints: [],
    inbox_message_id: 10,
    subject: '',
    sender: '',
    ...over,
  }
}

/** 模拟 react-query per-call onSuccess：mutate 立刻成功回调 */
function autoSucceed() {
  h.confirmMutate.mockImplementation((_vars: unknown, options?: { onSuccess?: () => void }) => {
    options?.onSuccess?.()
  })
}

beforeEach(() => {
  vi.clearAllMocks()
  h.state.data = []
  h.state.isLoading = false
  h.state.isError = false
  h.state.error = null
  h.pending.isPending = false
  h.confirmMutate.mockReset()
  autoSucceed()
})

describe('三种状态不能混', () => {
  it('加载中只显示载入提示', () => {
    h.state.isLoading = true
    render(<PendingIntakeCard />)
    expect(screen.getByText('正在载入…')).toBeTruthy()
    expect(screen.queryByText('暂无待认领款项')).toBeNull()
  })

  it('失败显示原因 + 重试，且不显示成空态', async () => {
    h.state.isError = true
    h.state.error = new Error('服务暂时不可用')
    render(<PendingIntakeCard />)
    expect(screen.getByText('服务暂时不可用')).toBeTruthy()
    expect(screen.queryByText('暂无待认领款项')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: '重试' }))
    await waitFor(() => expect(h.refetch).toHaveBeenCalled())
  })

  it('空态：完整卡片两句引导，bare 模式压成一行', () => {
    const { unmount } = render(<PendingIntakeCard />)
    expect(screen.getByText('暂无待认领款项')).toBeTruthy()
    unmount()

    render(<PendingIntakeCard bare />)
    expect(screen.getByText('暂无待认领款项')).toBeTruthy()
    expect(screen.queryByText('收到银行到账通知后会自动出现在这里')).toBeNull()
  })
})

describe('认领成功后把这一笔留在原地', () => {
  beforeEach(() => {
    h.state.data = [intake()]
  })

  it('点「确认」：mutate 收到 { id }，成功回调后出现刚认领行（金额 + 建议合同名）', async () => {
    const { unmount } = render(<PendingIntakeCard />)
    expect(screen.queryByTestId('confirmed')).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: /确认/ }))

    expect(h.confirmMutate).toHaveBeenCalledTimes(1)
    expect(h.confirmMutate.mock.calls[0]?.[0]).toEqual({ id: 7 })
    await waitFor(() => expect(screen.getByTestId('confirmed')).toBeTruthy())
    expect(screen.getByTestId('confirmed').textContent).toBe('5000.00|张某与某公司合同纠纷')
    expect(screen.getByTestId('confirmed').dataset.contract).toBe('160')
    unmount()

    /* bare 模式共用 body，同样显示刚认领行 */
    render(<PendingIntakeCard bare />)
    fireEvent.click(screen.getByRole('button', { name: /确认/ }))
    await waitFor(() => expect(screen.getByTestId('confirmed')).toBeTruthy())
  })

  it('失败不产生刚认领行（onSuccess 未被调用）', () => {
    h.confirmMutate.mockImplementation(() => {})
    render(<PendingIntakeCard />)
    fireEvent.click(screen.getByRole('button', { name: /确认/ }))
    expect(screen.queryByTestId('confirmed')).toBeNull()
  })

  it('「换个项目」：确认后 push 的是选中的那个项目', async () => {
    render(<PendingIntakeCard />)
    fireEvent.click(screen.getByRole('button', { name: /换个项目/ }))
    expect(screen.getByTestId('picker')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: '选这个项目' }))

    expect(h.confirmMutate).toHaveBeenCalledTimes(1)
    expect(h.confirmMutate.mock.calls[0]?.[0]).toEqual({ id: 7, contractId: 448 })
    await waitFor(() => expect(screen.getByTestId('confirmed')).toBeTruthy())
    expect(screen.getByTestId('confirmed').textContent).toBe('5000.00|李某与某公司买卖合同纠纷')
    expect(screen.getByTestId('confirmed').dataset.contract).toBe('448')
  })

  it('同一笔不重复加：重复认领只留一行', async () => {
    render(<PendingIntakeCard />)
    const btn = screen.getByRole('button', { name: /确认/ })
    fireEvent.click(btn)
    fireEvent.click(btn)
    await waitFor(() => expect(screen.getAllByTestId('confirmed')).toHaveLength(1))
  })
})
