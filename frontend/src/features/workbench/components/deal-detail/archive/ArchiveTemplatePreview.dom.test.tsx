// @vitest-environment jsdom
/**
 * 模板项的**替换词预览**（第三种预览）。
 *
 * 钉三件事：
 * 1. 占位符逐条列出，取不到值的显示「/」并标黄——这是归档前唯一能看出「哪一格是空的」的地方；
 * 2. 人工改过的模板会提示，且能「撤销修改」（DELETE override）；
 * 3. 保存时**只提交改过的键**（没动的键要继续跟着合同自动变）。
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({
  getArchiveTemplatePreview: vi.fn(),
  getArchiveOverrides: vi.fn(),
  saveArchiveOverrides: vi.fn(),
  deleteArchiveOverrides: vi.fn(),
}))
vi.mock('../../../api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../../../api')>()),
  ...api,
}))
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

import { ArchiveTemplatePreviewDialog } from './ArchiveTemplatePreviewDialog'

function wrap(ui: React.ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(<QueryClientProvider client={qc}>{ui}</QueryClientProvider>)
}

const ROWS = [
  { key: '案件名称', value: '某银行诉某某金融借款合同纠纷', status: 'ok' as const },
  { key: '受诉法院', value: '', status: 'empty' as const },
  { key: '承办律师', value: '张三', status: 'ok' as const },
]

beforeEach(() => {
  vi.clearAllMocks()
  api.getArchiveTemplatePreview.mockResolvedValue({ success: true, data: ROWS, has_overrides: false })
  api.deleteArchiveOverrides.mockResolvedValue(undefined)
  api.saveArchiveOverrides.mockResolvedValue(undefined)
})

describe('ArchiveTemplatePreviewDialog', () => {
  it('逐条列出占位符；没取到值的显示「/」', async () => {
    wrap(
      <ArchiveTemplatePreviewDialog
        open
        onOpenChange={vi.fn()}
        contractId={448}
        itemName="案卷封面"
        templateSubtype="case_cover"
      />,
    )

    expect(await screen.findByText('案件名称')).toBeTruthy()
    expect(screen.getByText('某银行诉某某金融借款合同纠纷')).toBeTruthy()
    // 空值键：显示占位斜杠而不是空白（描述文案里也有一个「/」，所以要限定在这一行里）
    const emptyRow = screen.getByText('受诉法院').parentElement as HTMLElement
    expect(within(emptyRow).getByText('/')).toBeTruthy()
    // 请求的是 template 子类型，不是清单项 code
    expect(api.getArchiveTemplatePreview).toHaveBeenCalledWith(448, 'case_cover')
  })

  it('改过替换词时能撤销修改', async () => {
    api.getArchiveTemplatePreview.mockResolvedValue({ success: true, data: ROWS, has_overrides: true })
    wrap(
      <ArchiveTemplatePreviewDialog open onOpenChange={vi.fn()} contractId={448} itemName="案卷封面" templateSubtype="case_cover" />,
    )

    expect(await screen.findByText(/当前替换词被人工改过/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '撤销修改' }))
    await waitFor(() => expect(api.deleteArchiveOverrides).toHaveBeenCalledWith(448, 'case_cover'))
  })

  it('修改后只提交改动过的键', async () => {
    wrap(
      <ArchiveTemplatePreviewDialog open onOpenChange={vi.fn()} contractId={448} itemName="案卷封面" templateSubtype="case_cover" />,
    )
    await screen.findByText('案件名称')

    fireEvent.click(screen.getByRole('button', { name: '修改' }))
    const boxes = screen.getAllByRole('textbox')
    fireEvent.change(boxes[1]!, { target: { value: '佛山市顺德区人民法院' } })
    fireEvent.click(screen.getByRole('button', { name: /保存（1）/ }))

    await waitFor(() =>
      expect(api.saveArchiveOverrides).toHaveBeenCalledWith(448, 'case_cover', { 受诉法院: '佛山市顺德区人民法院' }),
    )
  })
})
