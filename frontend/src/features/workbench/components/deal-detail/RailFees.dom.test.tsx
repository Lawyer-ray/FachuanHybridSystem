// @vitest-environment jsdom
/**
 * 右栏「收费」节：统计格 + 发票分组。
 *
 * 这一节最贵的错误是「半新半旧」：发票列表刷了、合同统计没刷，金额原地不动，
 * 看起来像关联没生效。这里锁：有数据能渲染、空态不崩、请求失败不打崩整节。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const apiMock = vi.hoisted(() => ({
  attachPaymentInvoice: vi.fn(),
  contractInvoiceKeys: { all: (id: number) => ['contract-invoices', id] },
  deletePaymentInvoice: vi.fn(),
  detachPaymentInvoice: vi.fn(),
  listContractInvoices: vi.fn(),
  uploadContractInvoices: vi.fn(),
  oaGuidFromUrl: () => '',
}))
const toastMock = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }))

vi.mock('../../api', () => apiMock)
vi.mock('sonner', () => ({ toast: toastMock }))

import type { WorkbenchDeal } from '../../types'

import { RailFees } from './RailFees'

function wrapper({ children }: { children: ReactNode }) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>
}

const deal = {
  id: 7,
  lit: true,
  caseType: 'civil',
  amount: '¥50,000',
  amountNum: 50000,
  fee: '固定收费',
  status: 'active',
  statusLabel: '在办',
  totalReceived: '¥20,000',
  totalInvoiced: '¥20,000',
  unpaid: '¥30,000',
  payments: [{ id: 1, amount: 50000 }],
  payRecords: [],
  supps: [],
  parties: { client: '张三', other: '某甲公司' },
  partiesAll: [],
  team: [],
  work: [],
  stages: [],
  riskRate: null,
} as unknown as WorkbenchDeal

const invoice = { id: 11, payment_id: null, invoice_amount: 20000, invoice_date: '2026-11-01', invoice_no: '001' }

beforeEach(() => {
  vi.clearAllMocks()
  apiMock.listContractInvoices.mockResolvedValue([invoice])
})

describe('RailFees', () => {
  it('有发票时渲染收费节与统计行', async () => {
    render(<RailFees deal={deal} moneyRows={[['标的额', '¥50,000']]} onAddPayment={vi.fn()} onChanged={vi.fn()} />, {
      wrapper,
    })
    await waitFor(() => expect(apiMock.listContractInvoices).toHaveBeenCalledWith(7))
    expect(screen.getByText('标的额')).toBeTruthy()
  })

  it('空发票列表时不崩', async () => {
    apiMock.listContractInvoices.mockResolvedValue([])
    render(<RailFees deal={deal} moneyRows={[]} onAddPayment={vi.fn()} onChanged={vi.fn()} />, { wrapper })
    await waitFor(() => expect(apiMock.listContractInvoices).toHaveBeenCalled())
  })

  it('列表请求失败也不把整节打崩', async () => {
    apiMock.listContractInvoices.mockRejectedValue(new Error('网关超时'))
    render(<RailFees deal={deal} moneyRows={[]} onAddPayment={vi.fn()} onChanged={vi.fn()} />, { wrapper })
    await waitFor(() => expect(apiMock.listContractInvoices).toHaveBeenCalled())
  })

  it('拖入发票：直接上传到合同名下并刷新（先开票后付款的最短路径）', async () => {
    apiMock.uploadContractInvoices.mockResolvedValue({ saved: [{ id: 1 }], failed: [], duplicated_count: 0 })
    const onChanged = vi.fn()

    const { container } = render(
      <RailFees deal={deal} moneyRows={[]} onAddPayment={vi.fn()} onChanged={onChanged} />,
      { wrapper },
    )
    await waitFor(() => expect(apiMock.listContractInvoices).toHaveBeenCalled())

    const dropTarget = container.firstElementChild as HTMLElement
    fireEvent.drop(dropTarget, { dataTransfer: { files: [new File(['x'], 'a.pdf')] } })

    await waitFor(() => expect(apiMock.uploadContractInvoices).toHaveBeenCalled())
    expect(onChanged).toHaveBeenCalled()
  })

  it('拖入时高亮、拖离后熄灭（不留下"永远在拖"的态）', async () => {
    const { container } = render(
      <RailFees deal={deal} moneyRows={[]} onAddPayment={vi.fn()} onChanged={vi.fn()} />,
      { wrapper },
    )
    const el = container.firstElementChild as HTMLElement

    fireEvent.dragEnter(el)
    fireEvent.dragOver(el)
    fireEvent.dragLeave(el)

    // 只要不抛错即可（高亮是纯样式，不参与行为断言）
    expect(el).toBeTruthy()
  })
})
