// @vitest-environment jsdom
/** 流式抽取的 HTTP 包装与浏览器下载（`saveBlob`）。两者都容易写错且都不报错。 */
import { afterEach, describe, expect, it, vi } from 'vitest'

const kyMock = vi.hoisted(() => ({ post: vi.fn() }))
vi.mock('@/lib/api', () => ({
  API_BASE_URL: '/api/v1',
  createApiClient: () => kyMock,
  UPLOAD_TIMEOUT_MS: 60_000,
}))
vi.mock('@/lib/download-ticket', () => ({ withDownloadTicket: vi.fn() }))

import { extractDraftStream, saveBlob } from './api'

afterEach(() => {
  vi.restoreAllMocks()
  kyMock.post.mockReset()
})

describe('extractDraftStream', () => {
  it('把响应体按行喂给 readDraftStream 并返回 draft + recordId', async () => {
    const encoder = new TextEncoder()
    const chunks = [
      encoder.encode('{"stage":"读取文书…","percent":5}\n'),
      encoder.encode('{"draft":{"court_name":"示例法院"},"record_id":3}\n'),
    ]
    let i = 0
    const body = new ReadableStream<Uint8Array>({
      pull(controller) {
        if (i >= chunks.length) return controller.close()
        controller.enqueue(chunks[i++]!)
      },
    })
    kyMock.post.mockResolvedValue(new Response(body, { status: 200 }))

    const seen: string[] = []
    const result = await extractDraftStream([new File(['a'], 'a.pdf')], (p) => seen.push(p.stage), 12)

    expect(seen).toEqual(['读取文书…'])
    expect(result.recordId).toBe(3)
    expect(result.draft.court_name).toBe('示例法院')
    // multipart 字段名必须是 files（后端按列表收）
    const body2 = kyMock.post.mock.calls[0]![1].body as FormData
    expect(body2.getAll('files')).toHaveLength(1)
    // 关联案件走 case_id 表单字段（与 /extract 同口径）；不传的时候不带这个键
    expect(body2.get('case_id')).toBe('12')
  })

  it('没传 caseId 时不带 case_id（后端就不会去查案件联系人）', async () => {
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(new TextEncoder().encode('{"draft":{"court_name":"X"}}\n'))
        controller.close()
      },
    })
    kyMock.post.mockResolvedValue(new Response(body, { status: 200 }))

    await extractDraftStream([new File(['a'], 'a.pdf')], () => undefined)

    expect((kyMock.post.mock.calls[0]![1].body as FormData).has('case_id')).toBe(false)
  })

  it('浏览器不支持流式读取时明确报错', async () => {
    kyMock.post.mockResolvedValue(new Response(null, { status: 200 }))
    await expect(extractDraftStream([new File(['a'], 'a.pdf')], () => undefined)).rejects.toThrow(/流式/)
  })
})

describe('saveBlob', () => {
  it('创建临时链接触发下载，并在用完后释放 object URL', async () => {
    const createObjectURL = vi.fn(() => 'blob:fake')
    const revokeObjectURL = vi.fn()
    vi.stubGlobal('URL', { ...URL, createObjectURL, revokeObjectURL })
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => undefined)

    saveBlob(new Blob(['x']), '续封申请书.docx')

    expect(createObjectURL).toHaveBeenCalledTimes(1)
    expect(click).toHaveBeenCalledTimes(1)
    // 委派给 lib/download.saveBlob：revoke 延到下一个宏任务（Firefox 的 a.click() 异步派发）
    expect(revokeObjectURL).not.toHaveBeenCalled()
    await vi.waitFor(() => expect(revokeObjectURL).toHaveBeenCalledWith('blob:fake'))
  })
})
