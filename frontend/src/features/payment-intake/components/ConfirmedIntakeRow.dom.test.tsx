// @vitest-environment jsdom
/**
 * payment-intake ConfirmedIntakeRow（刚认领完那一行）jsdom 测试。
 *
 * 认领完最想做的下一件事通常是给这个项目「申请开票」，所以这一行必须：
 * - 展示金额 / 项目名 / 「已认领」徽标，一眼看出已完成；
 * - 合同信息（律所ID / OA 链接）读回来之前禁用并说明原因（不静默失败）；
 * - 点击走唯一实现 `openInvoiceRequest`（带合同 id + guid + url），不自己拼 OA URL；
 * - 合同没有律所ID 时**不禁用**——`openInvoiceRequest` 自带服务端兜底；
 * - 读取失败时禁用并把原因写进 title；点击期间转圈防重复点。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import type { ReactElement, ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const contractMock = vi.hoisted(() => ({ getContract: vi.fn() }))
const oaMock = vi.hoisted(() => ({ openInvoiceRequest: vi.fn() }))
const takeoverMock = vi.hoisted(() => ({ BrowserTakeoverDialog: vi.fn() }))

/* 合同信息走办案域桶出口，与组件同一入口。真实 guid 解析 / OA 地址拼装由
   `workbench/api/oa-links.test.ts` 覆盖，这里只给最小桩，让桶不被整个拖进 jsdom。 */
vi.mock('@/features/workbench', () => ({
  getContract: contractMock.getContract,
  oaGuidFromUrl: () => null,
  oaInvoiceUrl: (guid: string) => `https://oa.example/invoice?ProjectID=${guid}`,
  openExternalTab: () => true,
  openInvoiceInOA: vi.fn(),
}))
/* 真实现里的 resolveOaGuid 保留：本文件的断言依赖它「契约字段优先」的口径。 */
vi.mock('@/lib/invoice-oa-open', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/invoice-oa-open')>()
  return { ...actual, openInvoiceRequest: oaMock.openInvoiceRequest }
})
vi.mock('@/features/browser-takeover', async () => {
  const React = await import('react')
  return {
    BrowserTakeoverDialog: (props: { open: boolean; sessionId?: string | null }) => {
      takeoverMock.BrowserTakeoverDialog(props)
      return props.open ? React.createElement('div', { 'data-testid': 'takeover-dialog' }) : null
    },
  }
})
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

import { toast } from 'sonner'

import { ConfirmedIntakeRow, type ConfirmedIntakeRowData } from './ConfirmedIntakeRow'

/** 行内有按合同取律所ID 的 react-query 查询，渲染必须包一层 Provider */
function renderRow(ui: ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } })
  return render(ui, {
    wrapper: ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    ),
  })
}

const row: ConfirmedIntakeRowData = {
  intakeId: 7,
  contractId: 160,
  contractName: '张某与某公司合同纠纷',
  amount: '5000.00',
}

beforeEach(() => {
  vi.clearAllMocks()
  contractMock.getContract.mockResolvedValue({ law_firm_oa_guid: 'guid-160', law_firm_oa_url: null })
  oaMock.openInvoiceRequest.mockResolvedValue({ ok: true, via: 'server', message: '已打开远程接管，请在页面核对并点保存', sessionId: 's1', url: 'https://ims.jtn.com/x', needOaLogin: false })
})

describe('payment-intake ConfirmedIntakeRow', () => {
  it('展示金额、合同名与已认领徽标', () => {
    renderRow(<ConfirmedIntakeRow row={row} />)
    expect(screen.getByText('¥5,000.00')).toBeTruthy()
    expect(screen.getByText('张某与某公司合同纠纷')).toBeTruthy()
    expect(screen.getByText('已认领')).toBeTruthy()
  })

  it('合同信息回来前按钮禁用（title 说明正在读取），就绪后可点并带合同 id/guid/url 走 openInvoiceRequest 并弹接管弹窗', async () => {
    let resolveContract: (v: unknown) => void = () => {}
    contractMock.getContract.mockReturnValue(new Promise((r) => (resolveContract = r)))
    renderRow(<ConfirmedIntakeRow row={row} />)

    const btn = screen.getByRole('button', { name: '申请开票' }) as HTMLButtonElement
    expect(btn.disabled).toBe(true)
    expect(btn.title).toBe('正在读取项目信息…')
    expect(contractMock.getContract).toHaveBeenCalledWith(160)

    resolveContract({ law_firm_oa_guid: 'guid-160', law_firm_oa_url: 'https://oa.example/project?keyid=guid-160' })
    await waitFor(() => expect(btn.disabled).toBe(false))

    fireEvent.click(btn)
    await waitFor(() =>
      expect(oaMock.openInvoiceRequest).toHaveBeenCalledWith({
        id: 160,
        oaGuid: 'guid-160',
        oaUrl: 'https://oa.example/project?keyid=guid-160',
      }),
    )
    await waitFor(() => expect(takeoverMock.BrowserTakeoverDialog).toHaveBeenCalled())
    const props = takeoverMock.BrowserTakeoverDialog.mock.calls[0]?.[0]
    expect(props).toMatchObject({ open: true, sessionId: 's1', url: 'https://ims.jtn.com/x' })
    expect(props.onClose).toBeTypeOf('function')
  })

  it('合同没有律所ID：按钮仍可用（服务端兜底），点击传 oaGuid null，失败结果走 error toast（不弹接管弹窗）', async () => {
    contractMock.getContract.mockResolvedValue({ law_firm_oa_guid: null, law_firm_oa_url: null })
    oaMock.openInvoiceRequest.mockResolvedValue({ ok: false, via: 'server', message: '打开开票页失败', sessionId: null, url: '', needOaLogin: false })
    renderRow(<ConfirmedIntakeRow row={row} />)

    const btn = screen.getByRole('button', { name: '申请开票' }) as HTMLButtonElement
    await waitFor(() => expect(btn.disabled).toBe(false))
    expect(btn.title).toBe('无律所ID：由服务端无头浏览器按案号搜案并预填（较慢）')

    fireEvent.click(btn)
    await waitFor(() => expect(oaMock.openInvoiceRequest).toHaveBeenCalledWith({ id: 160, oaGuid: null, oaUrl: null }))
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('打开开票页失败'))
    expect(toast.success).not.toHaveBeenCalled()
    expect(takeoverMock.BrowserTakeoverDialog).not.toHaveBeenCalled()
  })

  it('合同信息读取失败：按钮禁用且 title 说明原因', async () => {
    contractMock.getContract.mockRejectedValue(new Error('网络错误'))
    renderRow(<ConfirmedIntakeRow row={row} />)

    const btn = screen.getByRole('button', { name: '申请开票' }) as HTMLButtonElement
    await waitFor(() => expect(btn.title).toBe('项目信息读取失败，稍后重试'))
    expect(btn.disabled).toBe(true)
  })

  it('点击期间按钮禁用（防重复点），完成后恢复', async () => {
    let resolveOpen: (v: unknown) => void = () => {}
    oaMock.openInvoiceRequest.mockReturnValue(new Promise((r) => (resolveOpen = r)))
    renderRow(<ConfirmedIntakeRow row={row} />)

    const btn = screen.getByRole('button', { name: '申请开票' }) as HTMLButtonElement
    await waitFor(() => expect(btn.disabled).toBe(false))

    fireEvent.click(btn)
    await waitFor(() => expect(btn.disabled).toBe(true))
    fireEvent.click(btn)
    expect(oaMock.openInvoiceRequest).toHaveBeenCalledTimes(1)

    resolveOpen({ ok: true, via: 'server', message: '已打开远程接管，请在页面核对并点保存', sessionId: 's1', url: 'https://ims.jtn.com/x', needOaLogin: false })
    await waitFor(() => expect(btn.disabled).toBe(false))
  })
})
