// @vitest-environment jsdom
/**
 * 演示专用真上传（jsdom）。
 *
 * 这条路径只在「第 1 幕不走复用包」时才被走到，但它是全场唯一一次**真往收件箱写数据**的
 * IO，所以形状必须与 `material-prep/api/inbox-packs.ts` 一字不差，否则演示当场静默失败：
 * 上传返回 null → 调用方只记一条 note 就跳过这一拍，观众看到的是「拖进去了，什么都没发生」。
 *
 * 下面每条断言钉的都是「错了不会报错、只会少演一下」的地方：
 * ① 端点与字段（`messages/upload` + `files`，不是 `/inbox/upload` 之类猜出来的路径）；
 * ② token 有就带 Bearer、没有就不带（不带时不能写出 `Bearer null`）；
 * ③ 三种取 id 的形状（`{id}` / `{data:{id}}` / 都没有）；
 * ④ 失败一律返回 `null` 而不是抛——调用方没写 try，抛了整幕就卡死。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({
  getAccessToken: vi.fn(),
  fetch: vi.fn(),
}))

vi.mock('@/lib/token', () => ({ getAccessToken: h.getAccessToken }))

import { uploadDemoPdf } from './upload-demo-pdf'

/** 取字节那一步的假响应：只要 ok + blob */
function fileResponse(): Response {
  return { ok: true, blob: async () => new Blob(['%PDF-1.4'], { type: 'application/pdf' }) } as unknown as Response
}

/** 建消息那一步的假响应 */
function createdResponse(body: unknown): Response {
  return { ok: true, json: async () => body } as unknown as Response
}

function uploadOptions(): { body: FormData; headers?: Record<string, string> } {
  const call = h.fetch.mock.calls[1] as [string, { body: FormData; headers?: Record<string, string> }]
  return call[1]
}

beforeEach(() => {
  vi.stubGlobal('fetch', h.fetch)
  h.getAccessToken.mockReturnValue('tok-demo')
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('uploadDemoPdf', () => {
  it('按 inbox-packs 的形状上传：取字节 → `messages/upload` + files 字段 + Bearer，返回新消息 id', async () => {
    h.fetch.mockResolvedValueOnce(fileResponse()).mockResolvedValueOnce(createdResponse({ id: 77 }))

    const id = await uploadDemoPdf('/media/demo/scan-45p.pdf', '恒晟五金-证据材料扫描件-45页.pdf', '证据材料', () => true)

    expect(id).toBe(77)
    expect(h.fetch).toHaveBeenCalledTimes(2)
    expect(h.fetch.mock.calls[0]?.[0]).toBe('/media/demo/scan-45p.pdf')
    expect(h.fetch.mock.calls[1]?.[0]).toBe('/api/v1/inbox/messages/upload')
    expect((h.fetch.mock.calls[1]?.[1] as { method?: string }).method).toBe('POST')

    const { body, headers } = uploadOptions()
    expect(body).toBeInstanceOf(FormData)
    const file = body.get('files') as File
    expect(file.name).toBe('恒晟五金-证据材料扫描件-45页.pdf')
    // MIME 必须是 pdf：后端按它决定走不走 OCR
    expect(file.type).toBe('application/pdf')
    expect(body.get('subject')).toBe('证据材料')
    expect(headers).toEqual({ Authorization: 'Bearer tok-demo' })
  })

  it('没有主题就不 append subject（后端按文件名兜底，不要写空串）', async () => {
    h.fetch.mockResolvedValueOnce(fileResponse()).mockResolvedValueOnce(createdResponse({ id: 12 }))

    await uploadDemoPdf('/media/demo/scan.pdf', 'a.pdf', undefined, () => true)

    const { body } = uploadOptions()
    expect(body.has('subject')).toBe(false)
  })

  it('没有登录态就不带 Authorization（不能写成 `Bearer null`）', async () => {
    h.getAccessToken.mockReturnValue(null)
    h.fetch.mockResolvedValueOnce(fileResponse()).mockResolvedValueOnce(createdResponse({ id: 13 }))

    await uploadDemoPdf('/media/demo/scan.pdf', 'a.pdf', 'x', () => true)

    expect(uploadOptions().headers).toBeUndefined()
  })

  it('后端把 id 套在 data 里也能取到（两种返回形状都见过）', async () => {
    h.fetch.mockResolvedValueOnce(fileResponse()).mockResolvedValueOnce(createdResponse({ data: { id: 5 } }))

    await expect(uploadDemoPdf('/media/demo/scan.pdf', 'a.pdf', 'x', () => true)).resolves.toBe(5)
  })

  it('两种形状都没有 id → null（调用方据此跳过这一拍，而不是跳去 /material-prep/undefined）', async () => {
    h.fetch.mockResolvedValueOnce(fileResponse()).mockResolvedValueOnce(createdResponse({}))

    await expect(uploadDemoPdf('/media/demo/scan.pdf', 'a.pdf', 'x', () => true)).resolves.toBeNull()
  })

  it('取不到字节（res.ok=false）→ null，且不去 POST 一个空文件', async () => {
    h.fetch.mockResolvedValueOnce({ ok: false } as unknown as Response)

    await expect(uploadDemoPdf('/media/demo/missing.pdf', 'a.pdf', 'x', () => true)).resolves.toBeNull()
    expect(h.fetch).toHaveBeenCalledTimes(1)
  })

  it('token 已作废（观众按了 ▶ / 接管了鼠标）→ null，且不再发写请求', async () => {
    h.fetch.mockResolvedValueOnce(fileResponse())

    await expect(uploadDemoPdf('/media/demo/scan.pdf', 'a.pdf', 'x', () => false)).resolves.toBeNull()
    expect(h.fetch).toHaveBeenCalledTimes(1)
  })

  it('建消息失败（created.ok=false）→ null（宁可少演一次上传，也不把整幕卡死）', async () => {
    h.fetch.mockResolvedValueOnce(fileResponse()).mockResolvedValueOnce({ ok: false } as unknown as Response)

    await expect(uploadDemoPdf('/media/demo/scan.pdf', 'a.pdf', 'x', () => true)).resolves.toBeNull()
  })

  it('断网 / 4xx 抛错 → null，不把异常抛给剧本执行器', async () => {
    h.fetch.mockRejectedValueOnce(new TypeError('Failed to fetch'))

    await expect(uploadDemoPdf('/media/demo/scan.pdf', 'a.pdf', 'x', () => true)).resolves.toBeNull()
  })
})
