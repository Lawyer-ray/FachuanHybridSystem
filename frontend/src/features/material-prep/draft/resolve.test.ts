import { beforeEach, describe, expect, it, vi } from 'vitest'
import { resolveMats } from './resolve'
import type { AttachmentMeta, InboxMessageDetail } from '../types'

vi.mock('../api', () => ({ fetchAttachmentBytes: vi.fn() }))
vi.mock('@/lib/pdf', () => ({ loadPdfDocument: vi.fn() }))

const { fetchAttachmentBytes } = await import('../api')
const { loadPdfDocument } = await import('@/lib/pdf')

const mockedFetch = vi.mocked(fetchAttachmentBytes)
const mockedLoad = vi.mocked(loadPdfDocument)

function detail(attachments: AttachmentMeta[]): InboxMessageDetail {
  return { id: 384, attachments } as unknown as InboxMessageDetail
}

function pdfAtt(over: Partial<AttachmentMeta> = {}): AttachmentMeta {
  return {
    filename: 'a.pdf',
    original_filename: 'a.pdf',
    custom_filename: null,
    size: 100,
    content_type: 'application/pdf',
    part_index: 0,
    ...over,
  }
}

describe('resolveMats 页数解析', () => {
  beforeEach(() => {
    mockedFetch.mockReset()
    mockedLoad.mockReset()
  })

  it('后端带 page_count：直接采用，不下载附件', async () => {
    const mats = await resolveMats(detail([pdfAtt({ part_index: 0, page_count: 92 })]))
    expect(mats).toEqual([{ partIndex: 0, n: 'a.pdf', k: 'pdf', pages: 92 }])
    expect(mockedFetch).not.toHaveBeenCalled()
  })

  it('缺失 page_count：下载 PDF 用 pdf.js 数页数兜底', async () => {
    mockedFetch.mockResolvedValue(new ArrayBuffer(8))
    mockedLoad.mockResolvedValue({ numPages: 7 } as never)
    const mats = await resolveMats(detail([pdfAtt({ part_index: 3 })]))
    expect(mats).toEqual([{ partIndex: 3, n: 'a.pdf', k: 'pdf', pages: 7 }])
    expect(mockedFetch).toHaveBeenCalledWith(384, 3)
  })

  it('下载失败：页数回落为 1 并标 pagesUnknown，不抛错', async () => {
    // pages 保持 1 是为了让初始草稿至少有一段可渲染（0 会产出空 refs 的空段）；
    // pagesUnknown 才表达「这个 1 是猜的，别拿它做按页切分的判断」。
    mockedFetch.mockRejectedValue(new Error('network'))
    const mats = await resolveMats(detail([pdfAtt()]))
    expect(mats).toEqual([{ partIndex: 0, n: 'a.pdf', k: 'pdf', pages: 1, pagesUnknown: true }])
  })

  it('页数读得出来时不得带 pagesUnknown', async () => {
    // 标志位只在「真读不出来」时出现，否则会让归案永远走不切页的保守分支
    const mats = await resolveMats(detail([pdfAtt({ page_count: 12 })]))
    expect(mats[0]!.pages).toBe(12)
    expect(mats[0]!.pagesUnknown).toBeUndefined()
  })

  it('非 PDF 附件页数恒为 1，且不触发下载', async () => {
    const mats = await resolveMats(
      detail([pdfAtt({ filename: 'x.jpg', original_filename: 'x.jpg', content_type: 'image/jpeg' })]),
    )
    expect(mats).toEqual([{ partIndex: 0, n: 'x.jpg', k: 'photo', pages: 1 }])
    expect(mockedFetch).not.toHaveBeenCalled()
  })

  it('多附件并行解析：每个缺页数的 PDF 各自下载一次', async () => {
    mockedFetch.mockResolvedValue(new ArrayBuffer(8))
    mockedLoad.mockResolvedValue({ numPages: 2 } as never)
    const mats = await resolveMats(detail([pdfAtt({ part_index: 0 }), pdfAtt({ filename: 'b.pdf', part_index: 1 })]))
    expect(mats.map((m) => m.pages)).toEqual([2, 2])
    expect(mockedFetch).toHaveBeenCalledTimes(2)
  })
})

describe('resolveMats 内容指纹投影', () => {
  beforeEach(() => {
    mockedFetch.mockReset()
    mockedLoad.mockReset()
  })

  it('附件 meta 有 sha256 时原样投影到 BundleMat（按内容复用识别结果的前提）', async () => {
    const hash = 'c'.repeat(64)
    const mats = await resolveMats(detail([pdfAtt({ page_count: 3, sha256: hash })]))
    expect(mats[0]!.sha256).toBe(hash)
  })

  it('老附件没有 sha256 时保持 undefined：不拿文件名 / 大小凑一个假指纹', async () => {
    const mats = await resolveMats(detail([pdfAtt({ page_count: 3 })]))
    expect(mats[0]!.sha256).toBeUndefined()
  })
})
