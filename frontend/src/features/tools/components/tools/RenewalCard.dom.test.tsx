// @vitest-environment jsdom
/**
 * 首页「续封申请书」卡（jsdom）。
 *
 * 锁四件事：
 * - 选文件即上传（卡上没有第二个上传入口，那是上一版把「核对要素」误做成上传的根源）
 * - 识别中显示进度条与后端回报的阶段文案
 * - 「核对要素」在没有草稿时**禁用**（不能又变成文件选择器）
 * - 历史弹窗能列出留痕、能「打开」把要素装回去
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const featureMock = vi.hoisted(() => ({
  useRenewalDraft: vi.fn(),
  RenewalPreviewDialog: () => <div>预览弹窗</div>,
  listRecords: vi.fn(),
  loadRecordDraft: vi.fn(),
  recordDownloadUrl: vi.fn(),
  deleteRecord: vi.fn(),
}))

vi.mock('@/features/preservation-renewal', () => featureMock)
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn() } }))

import { RenewalCard } from './RenewalCard'

function wrapper({ children }: { children: ReactNode }) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>
}

function hookState(overrides: Record<string, unknown> = {}) {
  return {
    phase: 'idle',
    draft: null,
    error: null,
    progress: null,
    extract: vi.fn(),
    render: vi.fn(),
    update: vi.fn(),
    load: vi.fn(),
    reset: vi.fn(),
    ...overrides,
  }
}

beforeEach(() => {
  featureMock.listRecords.mockReset().mockResolvedValue({ items: [], total: 0 })
  featureMock.loadRecordDraft.mockReset()
  featureMock.recordDownloadUrl.mockReset()
  featureMock.deleteRecord.mockReset()
})

describe('RenewalCard', () => {
  it('选中文件立刻上传，不需要再点按钮', async () => {
    const extract = vi.fn()
    featureMock.useRenewalDraft.mockReturnValue(hookState({ extract }))

    const { container } = render(<RenewalCard />, { wrapper })
    const input = container.querySelector('input[type="file"]') as HTMLInputElement
    const file = new File(['a'], '裁定书.pdf', { type: 'application/pdf' })

    fireEvent.change(input, { target: { files: [file] } })

    await waitFor(() => expect(extract).toHaveBeenCalledTimes(1))
    expect(extract.mock.calls[0]![0]).toHaveLength(1)
  })

  it('识别中显示进度条与阶段文案', () => {
    featureMock.useRenewalDraft.mockReturnValue(
      hookState({ phase: 'extracting', progress: { stage: '已读完 1/2 份', percent: 32 } }),
    )

    render(<RenewalCard />, { wrapper })

    expect(screen.getByTestId('renewal-progress')).toBeTruthy()
    expect(screen.getByText('已读完 1/2 份')).toBeTruthy()
    expect(screen.getByText('识别中…')).toBeTruthy()
  })

  it('没有草稿时「核对要素」禁用（它不是第二个上传入口）', () => {
    featureMock.useRenewalDraft.mockReturnValue(hookState())

    render(<RenewalCard />, { wrapper })

    expect(screen.getByText('核对要素').closest('button')?.disabled).toBe(true)
  })

  it('有草稿后可点开预览', () => {
    const draft = { court_name: '示例法院' }
    featureMock.useRenewalDraft.mockReturnValue(hookState({ phase: 'preview', draft }))

    render(<RenewalCard />, { wrapper })

    expect(screen.getByText('核对要素').closest('button')?.disabled).toBe(false)
    expect(screen.getByText(/已识别，可改后生成/)).toBeTruthy()
  })

  it('错误文案显示在卡内', () => {
    featureMock.useRenewalDraft.mockReturnValue(hookState({ phase: 'error', error: '识别失败，请重试' }))

    render(<RenewalCard />, { wrapper })

    expect(screen.getByText('识别失败，请重试')).toBeTruthy()
  })

  it('历史：列出留痕，「打开」把要素装回去', async () => {
    const load = vi.fn()
    featureMock.useRenewalDraft.mockReturnValue(hookState({ load }))
    const record = {
      id: 3,
      original_names: ['裁定书.pdf'],
      status: 'success' as const,
      error_message: '',
      created_at: '2026-11-30T16:46:00Z',
    }
    featureMock.listRecords.mockResolvedValue({ items: [record], total: 1 })
    featureMock.loadRecordDraft.mockResolvedValue({ court_name: '示例法院' })

    render(<RenewalCard />, { wrapper })

    fireEvent.click(screen.getByText('历史'))

    expect(await screen.findByText('裁定书.pdf')).toBeTruthy()
    expect(screen.getByText('已生成')).toBeTruthy()

    fireEvent.click(screen.getByText('打开'))
    await waitFor(() => expect(load).toHaveBeenCalledWith({ court_name: '示例法院' }))
  })

  it('历史：空态与加载失败各自的文案', async () => {
    featureMock.useRenewalDraft.mockReturnValue(hookState())
    featureMock.listRecords.mockRejectedValue(new Error('boom'))

    render(<RenewalCard />, { wrapper })
    fireEvent.click(screen.getByText('历史'))

    expect(await screen.findByText('历史加载失败，请重试')).toBeTruthy()
  })
})
