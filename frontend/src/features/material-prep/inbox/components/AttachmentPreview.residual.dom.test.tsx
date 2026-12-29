// @vitest-environment jsdom
/**
 * 附件预览内联视图**页数未知**的那一格（`AttachmentPreview.dom.test.tsx` /
 * `.keyboard.dom.test.tsx` 未铺到的状态）。
 *
 * 换附件 = 换文档：页码与总页数一起归零（见组件里那段 `useEffect`），而新文档的
 * 页数要等 pdf.js 加载完才回来。这段时间里 `numPages` 是 0，翻页必须**整段禁用**：
 * - 「上一页」在 `page <= 1` 时本就该灰；
 * - 「下一页」若只按 `page >= numPages` 判断，`1 >= 0` 会把它点亮——点下去就是
 *   往一个还不知道有几页的文档翻页；
 * - 页脚也不许把 `1 / 0` 这种自相矛盾的页码写出来。
 *
 * 这道闸同时说明了 `goPage` 里 `numPages > 0` 的兜底半边为什么从界面走不到：
 * 唯一调用它的两处（翻页按钮、左右键）都以 `pageable`（`numPages > 1`）为前提。
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const pdfMock = vi.hoisted(() => ({
  loadPdfDocument: vi.fn(async () => ({ numPages: 3 })),
  renderPdfPage: vi.fn(async (_doc: unknown, _page: number, _width?: number) => document.createElement('canvas')),
}))
vi.mock('@/lib/pdf', () => pdfMock)

const bytesMock = vi.hoisted(() => ({ fetchAttachmentBytes: vi.fn(async () => new ArrayBuffer(32)) }))
vi.mock('../../api', () => ({ fetchAttachmentBytes: bytesMock.fetchAttachmentBytes }))

vi.mock('../api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../api')>()
  return {
    ...actual,
    fetchAttachmentThumbnail: vi.fn(async () => new Blob([new Uint8Array([9])], { type: 'image/jpeg' })),
  }
})
vi.mock('@/lib/download-ticket', () => ({ withDownloadTicket: vi.fn(async (u: string) => u) }))
vi.mock('@/lib/download', () => ({ downloadUrl: vi.fn() }))
vi.mock('sonner', () => ({ toast: { error: vi.fn(), success: vi.fn(), info: vi.fn(), warning: vi.fn() } }))

import { AttachmentPreview } from './AttachmentPreview'
import type { InboxAttachment } from '../types'

function att(partIndex: number, filename: string): InboxAttachment {
  return {
    filename,
    original_filename: filename,
    custom_filename: null,
    size: 2048,
    content_type: 'application/pdf',
    part_index: partIndex,
    page_count: 3,
    expanded_from: null,
  }
}

function renderPreview(attachments: InboxAttachment[], index: number) {
  const target = {
    messageId: 12,
    subject: '（20XX）粤0606执保XXXX号 - 告知书',
    attachments,
    index,
  }
  const utils = render(<AttachmentPreview target={target} onClose={vi.fn()} onSwitch={vi.fn()} />)
  const switchTo = (nextAttachments: InboxAttachment[], nextIndex: number) =>
    utils.rerender(<AttachmentPreview target={{ ...target, attachments: nextAttachments, index: nextIndex }} onClose={vi.fn()} onSwitch={vi.fn()} />)
  return { ...utils, switchTo }
}

const prevButton = () => screen.getByRole('button', { name: '上一页' }) as HTMLButtonElement
const nextButton = () => screen.getByRole('button', { name: '下一页' }) as HTMLButtonElement

beforeEach(() => {
  vi.clearAllMocks()
  Object.defineProperty(URL, 'createObjectURL', { configurable: true, writable: true, value: () => 'blob:thumb' })
  Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, writable: true, value: () => undefined })
})

describe('AttachmentPreview：换到一份「页数还没回来」的 PDF', () => {
  it('翻页键全灰、页脚不写「1 / 0」：不知道有几页时不许翻页', async () => {
    const { switchTo } = renderPreview([att(0, '起诉状.pdf'), att(1, '证据清单.pdf')], 0)
    await screen.findByText('1 / 3')

    // 先在第 2 页上（证明「下一页」原本是可点的）
    fireEvent.keyDown(screen.getByRole('region', { name: '附件预览' }), { key: 'ArrowRight' })
    await waitFor(() => expect(screen.getByText('2 / 3')).toBeTruthy())
    expect(nextButton().disabled).toBe(false)

    // 切到第二份 PDF：它的页数卡在加载中，numPages 一直是 0
    pdfMock.loadPdfDocument.mockReturnValueOnce(new Promise(() => {}))
    switchTo([att(0, '起诉状.pdf'), att(1, '证据清单.pdf')], 1)

    await waitFor(() => expect(prevButton().disabled).toBe(true))
    expect(nextButton().disabled).toBe(true)
    expect(screen.queryByText(/\d+ \/ 0/)).toBeNull()
    expect(screen.queryByText('1 / 3')).toBeNull()
  })
})
