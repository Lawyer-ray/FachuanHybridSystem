// @vitest-environment jsdom
/**
 * 单个附件的应用内查看器（jsdom）：PDF 逐页画、位图直接显示、其余只说明原因。
 *
 * 直接测 `AttachmentViewer` 而不是只经 `AttachmentPreview` 渲染，是因为这里有三处
 * 只有它自己负责的行为，整页测试里被弹窗外壳与翻页按钮盖住：
 *
 * 1. **切换附件时旧请求的响应必须被丢弃**（`alive` 守卫）。取字节是异步的，用户
 *    连点两张图是常态；旧响应后到时若照旧 `setState`，屏幕上是「B 的标题配 A 的
 *    内容」——预览里没有别的线索能让人发现拿错了件，这种错会一路带进归档。
 *    同理，旧请求**失败**也不能把新附件打成错误态（会让人以为这份坏了）。
 * 2. **渲染失败要说出「这一页渲染失败」**，而不是留一片空白：空白会被读成「这份
 *    PDF 是空的」，实际只是页码越界 / pdf.js 崩了。
 * 3. **图片的 object URL 必须有 MIME**：`content_type` 缺失时兜底 `image/*`，
 *    否则浏览器按二进制处理，`<img>` 显示裂图。
 */
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const pdfMock = vi.hoisted(() => ({
  loadPdfDocument: vi.fn(async (_key: string, _bytes: ArrayBuffer) => ({ numPages: 3 }) as unknown),
  renderPdfPage: vi.fn(async (_doc: unknown, _page: number, _width?: number) => document.createElement('canvas')),
}))
vi.mock('@/lib/pdf', () => pdfMock)

const bytesMock = vi.hoisted(() => ({ fetchAttachmentBytes: vi.fn(async () => new ArrayBuffer(32)) }))
vi.mock('../../api', () => ({ fetchAttachmentBytes: bytesMock.fetchAttachmentBytes }))

import { AttachmentViewer } from './AttachmentViewer'
import type { InboxAttachment } from '../types'

function att(over: Partial<InboxAttachment> = {}): InboxAttachment {
  return {
    filename: '起诉状.pdf',
    original_filename: '起诉状.pdf',
    custom_filename: null,
    size: 2048,
    content_type: 'application/pdf',
    part_index: 0,
    page_count: 3,
    expanded_from: null,
    ...over,
  }
}

const image = (over: Partial<InboxAttachment> = {}) =>
  att({ filename: '现场照片.png', original_filename: '现场照片.png', content_type: 'image/png', page_count: null, ...over })

/** 一个可以手动结算的 promise（用来把「在途」这个瞬间定住） */
function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason: unknown) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

const createdBlobs = vi.hoisted(() => [] as Blob[])

beforeEach(() => {
  vi.clearAllMocks()
  createdBlobs.length = 0
  Object.defineProperty(URL, 'createObjectURL', {
    configurable: true,
    writable: true,
    value: (blob: Blob) => {
      createdBlobs.push(blob)
      return `blob:${createdBlobs.length}`
    },
  })
  Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, writable: true, value: () => undefined })
})

describe('AttachmentViewer：三分支类型', () => {
  it('PDF：取字节 → 交给 pdf.js（缓存键带 messageId:partIndex，与阅读器同键）', async () => {
    render(<AttachmentViewer messageId={12} attachment={att()} page={1} />)

    await waitFor(() => expect(pdfMock.loadPdfDocument).toHaveBeenCalled())
    expect(pdfMock.loadPdfDocument.mock.calls[0]?.[0]).toBe('12:0')
    expect(bytesMock.fetchAttachmentBytes).toHaveBeenCalledWith(12, 0)
  })

  it('图片：不走 pdf.js，object URL 带上真实 MIME', async () => {
    render(<AttachmentViewer messageId={12} attachment={image()} page={1} />)

    const img = (await screen.findByAltText('现场照片.png')) as HTMLImageElement
    expect(img.src).toContain('blob:')
    expect(createdBlobs[0]?.type).toBe('image/png')
    expect(pdfMock.loadPdfDocument).not.toHaveBeenCalled()
  })

  it('图片的 content_type 缺失时兜底 image/*：否则浏览器按二进制处理，显示裂图', async () => {
    render(<AttachmentViewer messageId={12} attachment={image({ content_type: '' })} page={1} />)

    await screen.findByAltText('现场照片.png')
    expect(createdBlobs[0]?.type).toBe('image/*')
  })

  it('Word 等类型直说「该类型不支持在线预览」，且一次字节都不取', () => {
    render(
      <AttachmentViewer
        messageId={12}
        attachment={att({ filename: '判决书.docx', original_filename: '判决书.docx', content_type: 'application/msword' })}
        page={1}
      />,
    )

    expect(screen.getByText('该类型不支持在线预览')).toBeTruthy()
    expect(bytesMock.fetchAttachmentBytes).not.toHaveBeenCalled()
  })
})

describe('AttachmentViewer：取字节失败', () => {
  it('显示后端给的可读文案（不是「Request failed」那种技术描述）', async () => {
    bytesMock.fetchAttachmentBytes.mockRejectedValueOnce(
      Object.assign(new Error('Request failed'), { data: { message: '附件暂时取不到：法院 OSS 无响应' } }),
    )

    render(<AttachmentViewer messageId={12} attachment={att()} page={1} />)

    expect(await screen.findByText('附件暂时取不到：法院 OSS 无响应')).toBeTruthy()
    // 失败时不能同时留着 skeleton：一句话 + 一个「重试」就够了
    expect(screen.queryByText('正在读取附件…')).toBeNull()
    expect(screen.getByRole('button', { name: '重试' })).toBeTruthy()
  })

  it('后端没给文案时用兜底「附件读取失败」，不把空错误暴露给律师', async () => {
    // 空 message 的拒绝（网络层直抛、后端 204 空体）：errMessage 给不出东西时必须兜底
    bytesMock.fetchAttachmentBytes.mockRejectedValueOnce(new Error(''))

    render(<AttachmentViewer messageId={12} attachment={att()} page={1} />)

    expect(await screen.findByText('附件读取失败')).toBeTruthy()
  })

  it('点「重试」重新取字节，并把父级记的页数清回 0（「共 N 页」不能停在上一轮）', async () => {
    bytesMock.fetchAttachmentBytes
      .mockRejectedValueOnce(Object.assign(new Error('x'), { data: { message: '临时失败' } }))
      .mockResolvedValueOnce(new ArrayBuffer(32))
    const onDocLoaded = vi.fn()

    render(<AttachmentViewer messageId={12} attachment={att()} page={1} onDocLoaded={onDocLoaded} />)
    await screen.findByRole('button', { name: '重试' })
    fireEvent.click(screen.getByRole('button', { name: '重试' }))

    await waitFor(() => expect(pdfMock.loadPdfDocument).toHaveBeenCalledTimes(1))
    expect(onDocLoaded).toHaveBeenLastCalledWith(3)
    // 两轮都以「先清零」开头：第一轮挂载、第二轮重试
    expect(onDocLoaded.mock.calls.map((c) => c[0])).toEqual([0, 0, 3])
  })
})

describe('AttachmentViewer：切换附件时的竞态', () => {
  it('旧附件的字节后到：直接丢弃，不覆盖新附件的内容', async () => {
    const slow = deferred<ArrayBuffer>()
    bytesMock.fetchAttachmentBytes.mockReturnValueOnce(slow.promise).mockResolvedValueOnce(new ArrayBuffer(8))
    const onDocLoaded = vi.fn()

    const { rerender } = render(<AttachmentViewer messageId={12} attachment={att()} page={1} onDocLoaded={onDocLoaded} />)
    // 切到第二份附件（partIndex 变）→ 旧 effect 的 alive 置 false
    rerender(<AttachmentViewer messageId={12} attachment={att({ part_index: 1 })} page={1} onDocLoaded={onDocLoaded} />)
    await waitFor(() => expect(pdfMock.loadPdfDocument).toHaveBeenCalledTimes(1))

    // 旧请求现在才回来：不许再 setDoc / 再回报页数
    slow.resolve(new ArrayBuffer(16))
    await Promise.resolve()

    expect(pdfMock.loadPdfDocument).toHaveBeenCalledTimes(1)
    expect(onDocLoaded).toHaveBeenLastCalledWith(3)
  })

  it('切附件时 pdf.js 还在解析：旧文档不许落地（不画页、也不回报旧页数）', async () => {
    const slowDoc = deferred<{ numPages: number }>()
    pdfMock.loadPdfDocument.mockReturnValueOnce(slowDoc.promise)
    const onDocLoaded = vi.fn()

    const { rerender } = render(<AttachmentViewer messageId={12} attachment={att()} page={1} onDocLoaded={onDocLoaded} />)
    await waitFor(() => expect(pdfMock.loadPdfDocument).toHaveBeenCalledTimes(1))
    // 解析途中切到第二份附件
    rerender(<AttachmentViewer messageId={12} attachment={att({ part_index: 1 })} page={1} onDocLoaded={onDocLoaded} />)
    await waitFor(() => expect(pdfMock.loadPdfDocument).toHaveBeenCalledTimes(2))

    slowDoc.resolve({ numPages: 9 })
    // 等新附件文档落地并触发首帧渲染：旧文档若没被 alive 守卫拦住，会在此窗口
    // 额外回报 9 / 触发第二次 render；不能只做一次微任务就断言（CI 下偶发 0 次调用）。
    await waitFor(() => expect(pdfMock.renderPdfPage).toHaveBeenCalledTimes(1))

    // 旧文档的总页数 9 一次都不该被回报（否则「共 9 页」会挂在只有 3 页的新附件上）
    expect(onDocLoaded.mock.calls.map((c) => c[0])).not.toContain(9)
    expect(pdfMock.renderPdfPage).toHaveBeenCalledTimes(1)
  })

  it('旧附件的请求失败：不把新附件打成错误态（会让人以为这份坏了）', async () => {
    const slow = deferred<ArrayBuffer>()
    bytesMock.fetchAttachmentBytes.mockReturnValueOnce(slow.promise).mockResolvedValueOnce(new ArrayBuffer(8))

    const { rerender } = render(<AttachmentViewer messageId={12} attachment={att()} page={1} />)
    rerender(<AttachmentViewer messageId={12} attachment={att({ part_index: 1 })} page={1} />)
    await waitFor(() => expect(pdfMock.loadPdfDocument).toHaveBeenCalledTimes(1))

    slow.reject(Object.assign(new Error('x'), { data: { message: '上一份取不到了' } }))
    await Promise.resolve()

    expect(screen.queryByText('上一份取不到了')).toBeNull()
    expect(screen.queryByRole('button', { name: '重试' })).toBeNull()
  })
})

describe('AttachmentViewer：画页与缩放', () => {
  it('页面渲染失败要说出来（空白会被读成「这份 PDF 是空的」）', async () => {
    pdfMock.renderPdfPage.mockRejectedValueOnce(new Error('page out of range'))

    render(<AttachmentViewer messageId={12} attachment={att()} page={99} />)

    expect(await screen.findByText('这一页渲染失败，可能已超出文档页数')).toBeTruthy()
  })

  it('快速翻页：上一页的渲染失败不得打断当前页（只留一句报错会把新页盖掉）', async () => {
    const slowPage = deferred<HTMLCanvasElement>()
    pdfMock.renderPdfPage.mockReturnValueOnce(slowPage.promise)

    const { rerender } = render(<AttachmentViewer messageId={12} attachment={att()} page={1} />)
    await waitFor(() => expect(pdfMock.renderPdfPage).toHaveBeenCalledTimes(1))
    rerender(<AttachmentViewer messageId={12} attachment={att()} page={2} />)
    await waitFor(() => expect(pdfMock.renderPdfPage).toHaveBeenCalledTimes(2))

    slowPage.reject(new Error('cancelled page failed'))
    await Promise.resolve()

    expect(screen.queryByText('这一页渲染失败，可能已超出文档页数')).toBeNull()
  })

  it('缩放只在 CSS 上生效：document 不重建（缩放 150% 时不该重新取字节）', async () => {
    const { rerender, container } = render(<AttachmentViewer messageId={12} attachment={att()} page={1} zoom={1} />)
    await waitFor(() => expect(pdfMock.renderPdfPage).toHaveBeenCalled())

    rerender(<AttachmentViewer messageId={12} attachment={att()} page={1} zoom={1.5} />)

    // zoom=1 交给 CSS 自适应（不写内联宽度），放大后才按百分比撑开
    const host = container.querySelector('[class="hidden"]') ?? container.querySelector('div[style]')
    expect((host as HTMLElement | null)?.style.width).toBe('150%')
    expect(bytesMock.fetchAttachmentBytes).toHaveBeenCalledTimes(1)
    expect(pdfMock.renderPdfPage).toHaveBeenCalledTimes(1)
  })
})
