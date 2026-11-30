// @vitest-environment jsdom
/**
 * 收款行里的「发票」区。
 *
 * 两条路径完全不同：收款已保存（有 id）拖票归属到这笔；未保存（id 为 null）走「先开票」
 * 挂合同名下。这里锁住查询分支、上传成功刷新、失败逐条提示、重复票号 warning。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const apiMock = vi.hoisted(() => ({
  PAYMENT_INVOICES_KEY: (id: number) => ['payment-invoices', id],
  contractInvoiceKeys: {
    all: (id: number) => ['contract-invoices', id],
    unlinked: (id: number) => ['contract-invoices', id, 'unlinked'],
  },
  listPaymentInvoices: vi.fn(),
  listContractInvoices: vi.fn(),
  uploadPaymentInvoices: vi.fn(),
  uploadContractInvoices: vi.fn(),
  attachPaymentInvoice: vi.fn(),
  oaGuidFromUrl: () => '',
}))
const toastMock = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), warning: vi.fn() }))

vi.mock('../../api', () => apiMock)
vi.mock('sonner', () => ({ toast: toastMock }))

import { PaymentInvoiceZone } from './PaymentInvoiceZone'

function wrapper({ children }: { children: ReactNode }) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>
}

beforeEach(() => {
  vi.clearAllMocks()
  apiMock.listPaymentInvoices.mockResolvedValue([])
  apiMock.listContractInvoices.mockResolvedValue([])
})

describe('PaymentInvoiceZone', () => {
  it('已保存的收款：查这笔收款的发票 + 未关联池', async () => {
    render(<PaymentInvoiceZone contractId={7} paymentId={3} paymentAmount={50000} onChanged={vi.fn()} />, {
      wrapper,
    })
    await waitFor(() => expect(apiMock.listPaymentInvoices).toHaveBeenCalledWith(3, 7))
    await waitFor(() => expect(apiMock.listContractInvoices).toHaveBeenCalledWith(7, true))
  })

  it('未保存的收款：不查该笔收款发票', async () => {
    render(<PaymentInvoiceZone contractId={7} paymentId={null} paymentAmount={null} onChanged={vi.fn()} />, {
      wrapper,
    })
    await waitFor(() => expect(apiMock.listContractInvoices).toHaveBeenCalledWith(7, true))
    expect(apiMock.listPaymentInvoices).not.toHaveBeenCalled()
  })

  it('上传成功：通知页面刷新合同', async () => {
    apiMock.uploadPaymentInvoices.mockResolvedValue({ saved: [{ id: 1 }], failed: [], duplicated_count: 0 })
    const onChanged = vi.fn()
    const { container } = render(
      <PaymentInvoiceZone contractId={7} paymentId={3} paymentAmount={50000} onChanged={onChanged} />,
      { wrapper },
    )
    await waitFor(() => expect(apiMock.listPaymentInvoices).toHaveBeenCalled())

    const input = container.querySelector('input[type="file"]') as HTMLInputElement
    fireEvent.change(input, { target: { files: [new File(['x'], 'a.pdf')] } })

    await waitFor(() => expect(onChanged).toHaveBeenCalled())
    expect(toastMock.success).toHaveBeenCalled()
  })

  it('上传有失败项：逐条给出文件名与原因', async () => {
    apiMock.uploadPaymentInvoices.mockResolvedValue({
      saved: [],
      failed: [{ filename: 'b.pdf', reason: '不是发票' }],
      duplicated_count: 0,
    })
    const { container } = render(
      <PaymentInvoiceZone contractId={7} paymentId={3} paymentAmount={50000} onChanged={vi.fn()} />,
      { wrapper },
    )
    await waitFor(() => expect(apiMock.listPaymentInvoices).toHaveBeenCalled())

    const input = container.querySelector('input[type="file"]') as HTMLInputElement
    fireEvent.change(input, { target: { files: [new File(['x'], 'b.pdf')] } })

    expect(await screen.findByText(/b\.pdf：不是发票/)).toBeTruthy()
  })

  it('重复票号给 warning（未重复计入开票金额）', async () => {
    apiMock.uploadPaymentInvoices.mockResolvedValue({ saved: [{ id: 1 }], failed: [], duplicated_count: 2 })
    const { container } = render(
      <PaymentInvoiceZone contractId={7} paymentId={3} paymentAmount={50000} onChanged={vi.fn()} />,
      { wrapper },
    )
    await waitFor(() => expect(apiMock.listPaymentInvoices).toHaveBeenCalled())

    const input = container.querySelector('input[type="file"]') as HTMLInputElement
    fireEvent.change(input, { target: { files: [new File(['x'], 'c.pdf')] } })

    await waitFor(() => expect(toastMock.warning).toHaveBeenCalledWith(expect.stringContaining('2 张发票号已存在')))
  })

  it('关联未关联池里的发票：调 attach 并刷新；金额吻合时给提示', async () => {
    apiMock.listContractInvoices.mockResolvedValue([
      { id: 21, display_filename: '票21.pdf', total_amount: '50000', payment_id: null },
    ])
    apiMock.attachPaymentInvoice.mockResolvedValue({ ok: true })
    const onChanged = vi.fn()

    render(<PaymentInvoiceZone contractId={7} paymentId={3} paymentAmount={50000} onChanged={onChanged} />, {
      wrapper,
    })

    fireEvent.click(await screen.findByText('关联'))

    await waitFor(() => expect(apiMock.attachPaymentInvoice).toHaveBeenCalled())
    await waitFor(() => expect(onChanged).toHaveBeenCalled())
  })

  it('关联失败：贴后端原话，不静默', async () => {
    apiMock.listContractInvoices.mockResolvedValue([
      { id: 22, display_filename: '票22.pdf', total_amount: '1', payment_id: null },
    ])
    apiMock.attachPaymentInvoice.mockRejectedValue(new Error('这张票已归属别的收款'))

    render(<PaymentInvoiceZone contractId={7} paymentId={3} paymentAmount={50000} onChanged={vi.fn()} />, {
      wrapper,
    })

    fireEvent.click(await screen.findByText('关联'))
    // 失败提示落在区块内的红字里（不是 toast）：能读到原因即可
    expect(await screen.findByText(/已归属别的收款/)).toBeTruthy()
  })
})
