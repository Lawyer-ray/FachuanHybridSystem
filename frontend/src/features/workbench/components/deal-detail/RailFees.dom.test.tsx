// @vitest-environment jsdom
/**
 * RailFees「申请开票」：与 admin 合同财务页那颗按钮**同一条链路**。
 *
 * 两条链路的分歧点只有一个 —— 合同上有没有律所ID：
 * - 有 → 本机浏览器直拼 OA 的 FapiaoRequestReg 地址新标签打开（秒开，不打服务端）
 * - 没有 → 退回服务端 Playwright（`/api/v1/oa-archive/open-invoice`），较慢
 * 老合同只有 `law_firm_oa_url`（`keyid=` 在链接里）时也必须直开——这条单独断言，
 * 因为它是「历史数据不会变差」的唯一保证。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../../api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../api')>()),
  listContractInvoices: vi.fn().mockResolvedValue([]),
  openInvoiceInOA: vi.fn(),
}))
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn() } }))

import { toast } from 'sonner'

import { listContractInvoices, openInvoiceInOA } from '../../api'
import type { WorkbenchDeal } from '../../types'

import { RailFees } from './RailFees'

const invoicesMock = vi.mocked(listContractInvoices)
const serverOpenMock = vi.mocked(openInvoiceInOA)

const GUID = 'e2871487-7f6f-4d31-9a9b-1c2d3e4f5a6b'
const OA_CASE_URL = `https://ims.jtn.com/project/projectView.aspx?keyid=${GUID}&FirstModel=PROJECT&SecondModel=PROJECT002`

function makeDeal(over: Partial<WorkbenchDeal> = {}): WorkbenchDeal {
  return {
    id: 42,
    lit: true,
    caseType: 'civil',
    client: '某银行',
    ctype: '民事诉讼',
    no: '',
    amount: '¥15,000',
    amountNum: 15000,
    fee: 'SEMI_RISK',
    from: '',
    to: '',
    daysLeft: null,
    status: 'active',
    statusLabel: '在办',
    specified: '',
    isFiled: false,
    filingNo: '',
    oaUrl: '',
    oaGuid: '',
    customTerms: '',
    parties: { client: '', other: '' },
    partiesAll: [],
    team: [],
    primaryPhone: '',
    caseCount: 0,
    work: [],
    riskRate: 10,
    stages: [],
    primary: '',
    lawFirm: '',
    totalReceived: '¥0',
    totalInvoiced: '¥0',
    unpaid: '¥15,000',
    payments: [],
    payRecords: [],
    supps: [],
    ...over,
  }
}

function setup(deal: WorkbenchDeal) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={qc}>{children}</QueryClientProvider>
  render(
    <RailFees deal={deal} moneyRows={[]} onAddPayment={vi.fn()} onChanged={vi.fn()} />,
    { wrapper },
  )
  return screen.getByRole('button', { name: '申请开票' })
}

beforeEach(() => {
  invoicesMock.mockResolvedValue([])
  serverOpenMock.mockReset()
})

afterEach(() => {
  vi.restoreAllMocks()
})

describe('RailFees 申请开票', () => {
  it('合同有律所ID：本机直开 OA 开票申请页，不打服务端', async () => {
    const openSpy = vi.spyOn(window, 'open').mockReturnValue(null)
    const btn = setup(makeDeal({ oaGuid: GUID, oaUrl: OA_CASE_URL }))
    await screen.findByText('还没有收款记录')

    fireEvent.click(btn)

    expect(openSpy).toHaveBeenCalledWith(
      expect.stringContaining(`FapiaoRequestReg.aspx?ProjectID=${GUID}`),
      '_blank',
      'noopener,noreferrer',
    )
    expect(serverOpenMock).not.toHaveBeenCalled()
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('已在新标签页打开 OA 申请开票页'))
  })

  it('老合同只有 OA 链接（keyid 在 url 里）：照样直开', async () => {
    const openSpy = vi.spyOn(window, 'open').mockReturnValue(null)
    const btn = setup(makeDeal({ oaGuid: '', oaUrl: OA_CASE_URL }))
    await screen.findByText('还没有收款记录')

    fireEvent.click(btn)

    expect(openSpy).toHaveBeenCalledWith(expect.stringContaining(`ProjectID=${GUID}`), '_blank', 'noopener,noreferrer')
    expect(serverOpenMock).not.toHaveBeenCalled()
  })

  it('既没有律所ID 也没有 OA 链接：退回服务端链路，原样转达后端话术', async () => {
    serverOpenMock.mockResolvedValue({ success: true, message: '浏览器已打开，请查看' })
    const btn = setup(makeDeal())
    await screen.findByText('还没有收款记录')

    fireEvent.click(btn)

    await waitFor(() => expect(serverOpenMock).toHaveBeenCalledWith(42))
    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('浏览器已打开，请查看'))
  })

  it('服务端链路失败：报错而不是假装已打开', async () => {
    serverOpenMock.mockRejectedValue(new Error('OA 凭证未配置'))
    const btn = setup(makeDeal())
    await screen.findByText('还没有收款记录')

    fireEvent.click(btn)

    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('OA 凭证未配置'))
    expect(toast.success).not.toHaveBeenCalled()
  })
})
