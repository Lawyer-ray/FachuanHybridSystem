// @vitest-environment jsdom
/**
 * 小工具页 · LPR 利息计算器块测试（jsdom，数字全部虚构）。
 *
 * mock 边界：`../api/lpr`（getLatestLprRate / calculateInterest）与 `sonner`。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const apiMock = vi.hoisted(() => ({
  getLatestLprRate: vi.fn(),
  calculateInterest: vi.fn(),
}))
const toastMock = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }))

vi.mock('../api/lpr', () => ({
  getLatestLprRate: apiMock.getLatestLprRate,
  calculateInterest: apiMock.calculateInterest,
}))
vi.mock('sonner', () => ({ toast: toastMock }))

import { LprInterestBlock } from './LprInterestBlock'

const LATEST = {
  id: 1,
  rate_1y: '3.00',
  rate_5y: '3.50',
  effective_date: '2024-10-21',
  source: 'mock',
  is_auto_synced: false,
  created_at: '2024-10-21T00:00:00Z',
  updated_at: '2024-10-21T00:00:00Z',
}

const OK_RESULT = {
  success: true,
  total_interest: '4500.00',
  total_principal: '100000.00',
  total_days: 365,
  start_date: '2025-01-01',
  end_date: '2025-12-31',
  periods: [
    {
      start_date: '2025-01-01',
      end_date: '2025-12-31',
      principal: '100000.00',
      rate: '3.00',
      rate_unit: 'percent',
      days: 365,
      year_days: 360,
      interest: '4500.00',
    },
  ],
  message: null,
  code: null,
  sync_info: null,
}

const FULL_TEXT =
  '以100,000.00元为基数，自2025年1月1日起至2025年12月31日止，按一年期LPR的1.5倍计算'

function setup() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <LprInterestBlock />
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  apiMock.getLatestLprRate.mockResolvedValue(LATEST)
  apiMock.calculateInterest.mockResolvedValue(OK_RESULT)
})

describe('LprInterestBlock 基础展示', () => {
  it('渲染标题与最新 LPR 利率', async () => {
    setup()
    expect(screen.getByText('LPR 利息计算器')).toBeTruthy()
    expect(screen.getByText('智能粘贴 · 分段计息')).toBeTruthy()
    expect(
      await screen.findByText('一年期 3.00% · 五年期 3.50% · 生效日 2024-10-21'),
    ).toBeTruthy()
  })

  it('最新 LPR 请求失败：显示小提示且不阻塞表单', async () => {
    apiMock.getLatestLprRate.mockRejectedValue(new Error('网络断了'))
    setup()
    expect(await screen.findByText('当前 LPR 利率暂不可用')).toBeTruthy()
    expect(screen.getByRole('button', { name: '识别并填入' })).toBeTruthy()
  })
})

describe('LprInterestBlock 智能粘贴', () => {
  it('完整句 → 识别并填入表单 + 自动计算 + 展示结果', async () => {
    setup()
    fireEvent.change(screen.getByLabelText('智能粘贴文本'), { target: { value: FULL_TEXT } })
    fireEvent.click(screen.getByRole('button', { name: '识别并填入' }))

    expect((screen.getByLabelText('本金') as HTMLInputElement).value).toBe('100000.00')
    expect((screen.getByLabelText('开始日期') as HTMLInputElement).value).toBe('2025-01-01')
    expect((screen.getByLabelText('结束日期') as HTMLInputElement).value).toBe('2025-12-31')
    expect(screen.getByText(/已识别：本金 ¥100,000\.00 · 2025-01-01 → 2025-12-31/)).toBeTruthy()

    await waitFor(() =>
      expect(apiMock.calculateInterest).toHaveBeenCalledWith({
        start_date: '2025-01-01',
        end_date: '2025-12-31',
        principal: '100000.00',
        rate_mode: 'lpr',
        rate_type: '1y',
        multiplier: 1.5,
        custom_rate_unit: 'percent',
        custom_rate_value: null,
        year_days: 360,
        date_inclusion: 'both',
      }),
    )
    expect((await screen.findAllByText('¥4,500.00')).length).toBeGreaterThan(0)
    expect(screen.getByText('365 天')).toBeTruthy()
    expect(screen.getByText('3.00%/年')).toBeTruthy()
    expect(screen.getByText('2025-01-01 ~ 2025-12-31')).toBeTruthy()
  })

  it('缺日期文本 → 显示 warnings 且不调用 calculateInterest', async () => {
    setup()
    fireEvent.change(screen.getByLabelText('智能粘贴文本'), { target: { value: '以100,000.00元为基数' } })
    fireEvent.click(screen.getByRole('button', { name: '识别并填入' }))

    expect(screen.getByText('· 未识别到起始日期，请手动填写')).toBeTruthy()
    expect(screen.getByText('· 未识别到结束日期，请手动填写')).toBeTruthy()
    expect(screen.getByText('· 未识别利率，请手动选择')).toBeTruthy()
    expect((screen.getByLabelText('本金') as HTMLInputElement).value).toBe('100000.00')
    expect(apiMock.calculateInterest).not.toHaveBeenCalled()
  })
})

describe('LprInterestBlock 手动计算与结果', () => {
  it('手动填写 + 点「计算利息」→ 调接口并展示结果', async () => {
    setup()
    fireEvent.change(screen.getByLabelText('本金'), { target: { value: '50000' } })
    fireEvent.change(screen.getByLabelText('开始日期'), { target: { value: '2025-01-01' } })
    fireEvent.change(screen.getByLabelText('结束日期'), { target: { value: '2025-06-30' } })
    fireEvent.change(screen.getByLabelText('利率模式'), { target: { value: 'delay' } })
    expect((screen.getByLabelText('迟延履行利率') as HTMLInputElement).value).toContain('1.75‱/天')

    fireEvent.click(screen.getByRole('button', { name: '计算利息' }))

    await waitFor(() =>
      expect(apiMock.calculateInterest).toHaveBeenCalledWith(
        expect.objectContaining({
          principal: '50000',
          rate_mode: 'custom',
          custom_rate_unit: 'permyriad',
          custom_rate_value: 1.75,
        }),
      ),
    )
    expect((await screen.findAllByText('¥4,500.00')).length).toBeGreaterThan(0)
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('success:false → 显示后端 message', async () => {
    apiMock.calculateInterest.mockResolvedValue({
      success: false,
      message: '未配置 LPR 利率数据',
      code: 'LPR_RATE_MISSING',
    })
    setup()
    fireEvent.change(screen.getByLabelText('本金'), { target: { value: '100000' } })
    fireEvent.change(screen.getByLabelText('开始日期'), { target: { value: '2025-01-01' } })
    fireEvent.change(screen.getByLabelText('结束日期'), { target: { value: '2025-03-01' } })
    fireEvent.click(screen.getByRole('button', { name: '计算利息' }))

    expect(await screen.findByText('未配置 LPR 利率数据')).toBeTruthy()
  })

  it('请求 reject → 显示错误文案且不崩', async () => {
    apiMock.calculateInterest.mockRejectedValue(new Error('服务暂不可用'))
    setup()
    fireEvent.change(screen.getByLabelText('本金'), { target: { value: '100000' } })
    fireEvent.change(screen.getByLabelText('开始日期'), { target: { value: '2025-01-01' } })
    fireEvent.change(screen.getByLabelText('结束日期'), { target: { value: '2025-03-01' } })
    fireEvent.click(screen.getByRole('button', { name: '计算利息' }))

    expect(await screen.findByRole('alert')).toBeTruthy()
    expect(screen.getByText(/服务暂不可用/)).toBeTruthy()
  })

  it('字段不全时「计算利息」禁用', () => {
    setup()
    const btn = screen.getByRole('button', { name: '计算利息' }) as HTMLButtonElement
    expect(btn.disabled).toBe(true)
  })
})
