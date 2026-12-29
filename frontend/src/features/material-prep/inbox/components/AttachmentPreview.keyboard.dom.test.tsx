// @vitest-environment jsdom
/**
 * 附件预览内联视图的**键盘语义**与页脚控件（jsdom）。
 *
 * 与 `AttachmentPreview.dom.test.tsx` 的分工：那份钉「打开就取字节 / 翻页真的把页码
 * 交给渲染器 / 下载走一次性票据」。这份钉三处只看代码看不出对错的地方：
 *
 * 1. **左右键的语义按当前能力走**：能翻页（多页 PDF）就翻页，否则（图片 / 单页 PDF）
 *    切附件。现场是「一条条看过去」的分诊流程，律师不会去点左边那栏窄条——他按右键。
 *    把一支箭头写死成翻页，图片就会「按了没反应」；写死成切附件，多页 PDF 就再也
 *    翻不了页。边界（第一份按左、最后一份按右）必须什么都不做，不能绕回去。
 * 2. **换附件 = 换文档：页码与缩放必须归零**。不归零就停在上一份的页码上，屏幕一片
 *    空白，用户以为附件坏了（这是 `useEffect` 里那三行存在的唯一理由）。
 * 3. **没有可预览的附件时不能崩**（下标越界）：预览入口是从别处传 index 进来的，
 *    传到一份已经被删掉的附件时，弹窗还得能正常关掉、下载按钮置灰。
 */
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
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

function att(partIndex: number, filename: string, over: Partial<InboxAttachment> = {}): InboxAttachment {
  const isPdf = filename.endsWith('.pdf')
  return {
    filename,
    original_filename: filename,
    custom_filename: null,
    size: 2048,
    content_type: isPdf ? 'application/pdf' : 'image/png',
    part_index: partIndex,
    page_count: isPdf ? 3 : null,
    expanded_from: null,
    ...over,
  }
}

function renderPreview(
  attachments: InboxAttachment[],
  index = 0,
  over: { messageId?: number; subject?: string } = {},
) {
  const onClose = vi.fn()
  const onSwitch = vi.fn()
  const target = {
    messageId: over.messageId ?? 12,
    subject: over.subject ?? '（20XX）粤0606执保XXXX号 - 告知书',
    attachments,
    index,
  }
  const utils = render(<AttachmentPreview target={target} onClose={onClose} onSwitch={onSwitch} />)
  const rerenderWith = (next: { attachments: InboxAttachment[]; index: number; subject?: string }) =>
    utils.rerender(
      <AttachmentPreview
        target={{ ...target, attachments: next.attachments, index: next.index, subject: next.subject ?? target.subject }}
        onClose={onClose}
        onSwitch={onSwitch}
      />,
    )
  return { ...utils, onClose, onSwitch, rerenderWith }
}

/** 预览根节点（内联 section）：左右键打在它上面（真实键盘事件也是从这里冒上去的） */
function previewRoot() {
  return screen.getByRole('region', { name: '附件预览' })
}

beforeEach(() => {
  vi.clearAllMocks()
  Object.defineProperty(URL, 'createObjectURL', { configurable: true, writable: true, value: () => 'blob:thumb' })
  Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, writable: true, value: () => undefined })
})

describe('AttachmentPreview：左右键语义', () => {
  it('多页 PDF：左右键翻页（把页码交给渲染器），不切附件', async () => {
    const { onSwitch } = renderPreview([att(0, '起诉状.pdf'), att(1, '证据清单.pdf')])
    await screen.findByText('1 / 3')

    fireEvent.keyDown(previewRoot(), { key: 'ArrowRight' })
    await waitFor(() => expect(screen.getByText('2 / 3')).toBeTruthy())
    expect(pdfMock.renderPdfPage.mock.calls.at(-1)?.[1]).toBe(2)

    fireEvent.keyDown(previewRoot(), { key: 'ArrowLeft' })
    await waitFor(() => expect(screen.getByText('1 / 3')).toBeTruthy())
    // 能翻页时箭头属于「翻页」这一层语义，不该同时切换附件
    expect(onSwitch).not.toHaveBeenCalled()
  })

  it('单页 PDF：翻不动，箭头改为切附件（页脚写「共 1 页」而不是 1 / 1）', async () => {
    pdfMock.loadPdfDocument.mockResolvedValueOnce({ numPages: 1 })
    const { onSwitch } = renderPreview([att(0, '受理通知书.pdf'), att(1, '证据清单.pdf')])
    await screen.findByText('共 1 页')

    fireEvent.keyDown(previewRoot(), { key: 'ArrowRight' })
    expect(onSwitch).toHaveBeenCalledWith(1)
  })

  it('图片：箭头切附件；在第一份按左、最后一份按右都不越界', async () => {
    const single = [att(0, '现场照片.png'), att(1, '户口本.png')]
    const { onSwitch, rerenderWith } = renderPreview(single, 1)

    await screen.findByAltText('户口本.png')
    fireEvent.keyDown(previewRoot(), { key: 'ArrowRight' })
    // 已经最后一份：什么都不做（不能绕回第一份，那会让「看完一遍」没有终点）
    expect(onSwitch).not.toHaveBeenCalled()

    rerenderWith({ attachments: single, index: 0 })
    await screen.findByAltText('现场照片.png')
    fireEvent.keyDown(previewRoot(), { key: 'ArrowLeft' })
    expect(onSwitch).not.toHaveBeenCalled()

    fireEvent.keyDown(previewRoot(), { key: 'ArrowRight' })
    expect(onSwitch).toHaveBeenCalledWith(1)
  })

  it('只有一份附件且不可翻页：箭头两边都不做事（没东西可切、也没页可翻）', async () => {
    const { onSwitch } = renderPreview([att(0, '现场照片.png')])
    await screen.findByAltText('现场照片.png')

    fireEvent.keyDown(previewRoot(), { key: 'ArrowRight' })
    fireEvent.keyDown(previewRoot(), { key: 'ArrowLeft' })

    expect(onSwitch).not.toHaveBeenCalled()
    expect(screen.getByAltText('现场照片.png')).toBeTruthy()
  })

  it('非方向键不做事（Tab / 空格 / 字母都必须留给控件自己）', async () => {
    const { onSwitch } = renderPreview([att(0, '起诉状.pdf'), att(1, '证据清单.pdf')])
    await screen.findByText('1 / 3')

    for (const key of ['a', 'Enter', 'Tab']) fireEvent.keyDown(previewRoot(), { key })

    expect(screen.getByText('1 / 3')).toBeTruthy()
    expect(onSwitch).not.toHaveBeenCalled()
  })
})

describe('AttachmentPreview：换附件归零', () => {
  it('翻到第 2 页再切附件：页码回 1、缩放回 100%（不能停在上一份的页码上）', async () => {
    const both = [att(0, '起诉状.pdf'), att(1, '证据清单.pdf')]
    const { rerenderWith } = renderPreview(both, 0)
    await screen.findByText('1 / 3')

    fireEvent.click(screen.getByRole('button', { name: '下一页' }))
    await waitFor(() => expect(screen.getByText('2 / 3')).toBeTruthy())
    fireEvent.click(screen.getByRole('button', { name: '放大' }))
    await waitFor(() => expect(screen.getByText('150%')).toBeTruthy())

    rerenderWith({ attachments: both, index: 1 })

    await waitFor(() => expect(screen.getByText('1 / 3')).toBeTruthy())
    expect(screen.getByText('100%')).toBeTruthy()
  })

  it('左侧栏标出当前选中的那一份（aria-current），点击把下标交给父级', async () => {
    const { onSwitch } = renderPreview([att(0, '起诉状.pdf'), att(1, '证据清单.pdf')], 0)

    await screen.findByText('2 个附件')
    // 附件名在标题栏也有一份，断言限定在左侧栏里
    const rail = screen.getByRole('complementary')
    expect(within(rail).getByText('起诉状.pdf').closest('button')?.getAttribute('aria-current')).toBe('true')
    expect(within(rail).getByText('证据清单.pdf').closest('button')?.getAttribute('aria-current')).toBe('false')

    fireEvent.click(within(rail).getByText('证据清单.pdf').closest('button') as HTMLButtonElement)
    expect(onSwitch).toHaveBeenCalledWith(1)
  })
})

describe('AttachmentPreview：缩放与页码控件', () => {
  it('缩放档位：100% 时「缩小」置灰，放大到 200% 后「放大」置灰', async () => {
    renderPreview([att(0, '起诉状.pdf')])
    await screen.findByText('1 / 3')

    expect((screen.getByRole('button', { name: '缩小' }) as HTMLButtonElement).disabled).toBe(true)

    fireEvent.click(screen.getByRole('button', { name: '放大' }))
    await waitFor(() => expect(screen.getByText('150%')).toBeTruthy())
    fireEvent.click(screen.getByRole('button', { name: '放大' }))
    await waitFor(() => expect(screen.getByText('200%')).toBeTruthy())
    expect((screen.getByRole('button', { name: '放大' }) as HTMLButtonElement).disabled).toBe(true)

    fireEvent.click(screen.getByRole('button', { name: '缩小' }))
    await waitFor(() => expect(screen.getByText('150%')).toBeTruthy())
  })

  it('图片不写页码（「1 / 1」这种噪音会让人以为能翻页）', async () => {
    renderPreview([att(0, '现场照片.png')])
    await screen.findByAltText('现场照片.png')

    expect(screen.queryByText(/\d+ \/ \d+/)).toBeNull()
    expect(screen.queryByText(/共 \d+ 页/)).toBeNull()
    expect((screen.getByRole('button', { name: '下一页' }) as HTMLButtonElement).disabled).toBe(true)
  })
})

describe('AttachmentPreview：越界与缺省值', () => {
  it('下标指到不存在的附件时不崩：标题回落到「附件」、下载置灰、不渲染查看器', () => {
    renderPreview([att(0, '起诉状.pdf')], 5)

    const root = previewRoot()
    expect(within(root).getByRole('heading', { name: '附件' })).toBeTruthy()
    expect((screen.getByRole('button', { name: '下载' }) as HTMLButtonElement).disabled).toBe(true)
    expect(bytesMock.fetchAttachmentBytes).not.toHaveBeenCalled()
  })

  it('没有主题时不渲染空主题行，文件名与预览区域仍在', () => {
    renderPreview([att(0, '起诉状.pdf')], 0, { subject: '' })

    const root = previewRoot()
    expect(within(root).getByRole('heading', { name: '起诉状.pdf' })).toBeTruthy()
    expect(root.querySelector('header p.truncate')).toBeNull()
  })

  it('按 Esc 关闭弹窗（关闭意图交给父级，弹窗自己不做跳转）', async () => {
    const { onClose } = renderPreview([att(0, '起诉状.pdf')])
    await screen.findByText('1 / 3')

    fireEvent.keyDown(previewRoot(), { key: 'Escape' })

    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1))
  })
})
