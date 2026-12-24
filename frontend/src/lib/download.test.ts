// @vitest-environment jsdom
/**
 * lib/download（saveBlob / downloadUrl）单测。
 *
 * 核心契约：blob 下载用完必须 revoke——收敛前 5 处手写副本全都漏了，
 * 每下载一次就泄漏一份 Blob 内存。这里锁住「revoke 确实发生、且发生在
 * click 之后（延到下一个宏任务）」以及「直链下载不创建 ObjectURL」。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { buildNativeDownloadEnvelope, downloadUrl, saveBlob } from './download'

/** 记录被点击的 <a>：href / download 属性 + 点击时它是否还在 DOM 里 */
interface Clicked {
  href: string
  download: string | null
  rel: string
  inDomAtClick: boolean
}

let clicked: Clicked[]
let createObjectURL: ReturnType<typeof vi.fn>
let revokeObjectURL: ReturnType<typeof vi.fn>

beforeEach(() => {
  clicked = []
  let seq = 0
  createObjectURL = vi.fn(() => `blob:fake-${seq++}`)
  revokeObjectURL = vi.fn()
  URL.createObjectURL = createObjectURL as unknown as typeof URL.createObjectURL
  URL.revokeObjectURL = revokeObjectURL as unknown as typeof URL.revokeObjectURL
  // jsdom 对未挂载/无 href 的 a 点击会走导航告警，这里拦下 click 记录行为
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (this: HTMLAnchorElement) {
    clicked.push({
      href: this.getAttribute('href') ?? '',
      download: this.getAttribute('download'),
      rel: this.getAttribute('rel') ?? '',
      inDomAtClick: document.body.contains(this),
    })
  })
})

afterEach(() => {
  vi.restoreAllMocks()
  vi.useRealTimers()
  delete window.nativeDownload
  // 清掉可能残留的宏任务回调
  document.body.innerHTML = ''
})

describe('buildNativeDownloadEnvelope', () => {
  it('单帧二进制信封：4B 大端 headerLen + UTF-8 JSON header + 原始字节（REVIEW §5）', () => {
    const bytes = new Uint8Array([0, 1, 2, 255, 128])
    const filename = '起诉状 "终版" \\ 一审\n.docx'
    const mime = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'

    const envelope = buildNativeDownloadEnvelope(filename, mime, bytes)
    const headerLen = new DataView(envelope).getUint32(0, false)
    const header = JSON.parse(new TextDecoder().decode(new Uint8Array(envelope, 4, headerLen))) as {
      filename: string
      mime: string
      size: number
    }

    // JSON.stringify 自动转义引号/反斜杠/换行；size 与实际字节一致
    expect(header).toEqual({ filename, mime, size: bytes.byteLength })
    expect(envelope.byteLength).toBe(4 + headerLen + bytes.byteLength)
    expect(new Uint8Array(envelope, 4 + headerLen)).toEqual(bytes)
  })

  it('headerLen 超过 1 字节时仍按大端写入（高字节在低地址）', () => {
    const envelope = buildNativeDownloadEnvelope('a'.repeat(300), 'text/plain', new Uint8Array())
    const view = new DataView(envelope)
    const headerLen = view.getUint32(0, false)
    expect(headerLen).toBeGreaterThan(255)
    expect([...new Uint8Array(envelope, 0, 4)]).toEqual([0, 0, (headerLen >>> 8) & 0xff, headerLen & 0xff])
  })

  it('空字节：size 为 0，信封只有 header', () => {
    const envelope = buildNativeDownloadEnvelope('空.txt', 'text/plain', new Uint8Array())
    const headerLen = new DataView(envelope).getUint32(0, false)
    const header = JSON.parse(new TextDecoder().decode(new Uint8Array(envelope, 4, headerLen))) as unknown
    expect(header).toEqual({ filename: '空.txt', mime: 'text/plain', size: 0 })
    expect(envelope.byteLength).toBe(4 + headerLen)
  })
})

describe('saveBlob', () => {
  it('创建 ObjectURL → 点击带 download 的 a → 下一个宏任务 revoke', () => {
    vi.useFakeTimers()
    const blob = new Blob(['hello'], { type: 'text/plain' })

    saveBlob(blob, '起诉状.txt')

    expect(createObjectURL).toHaveBeenCalledWith(blob)
    expect(clicked).toHaveLength(1)
    expect(clicked[0]).toMatchObject({
      href: 'blob:fake-0',
      download: '起诉状.txt',
      rel: 'noopener',
      inDomAtClick: true, // 点的时候必须已挂在 body 上，否则部分浏览器不触发下载
    })
    // 点完的 a 立即摘除，不留 DOM 残渣
    expect(document.querySelector('a')).toBeNull()
    // 同步就 revoke 会让 Firefox 取不到数据，必须延到宏任务
    expect(revokeObjectURL).not.toHaveBeenCalled()

    vi.runAllTimers()
    expect(revokeObjectURL).toHaveBeenCalledWith('blob:fake-0')
  })

  it('两次下载各自回收自己的 URL', () => {
    vi.useFakeTimers()
    saveBlob(new Blob(['a']), 'a.txt')
    saveBlob(new Blob(['b']), 'b.txt')
    vi.runAllTimers()
    expect(revokeObjectURL.mock.calls.map((c) => c[0])).toEqual(['blob:fake-0', 'blob:fake-1'])
  })

  it('window.nativeDownload 桥存在时发单帧二进制信封，不走 ObjectURL / <a download>（REVIEW §5）', async () => {
    const postMessage = vi.fn()
    window.nativeDownload = { postMessage }
    const blob = new Blob(['文书正文'], { type: 'text/markdown;charset=utf-8' })

    saveBlob(blob, '法穿问答.md')

    expect(createObjectURL).not.toHaveBeenCalled()
    expect(clicked).toHaveLength(0)
    await vi.waitFor(() => expect(postMessage).toHaveBeenCalledTimes(1))

    const envelope = postMessage.mock.calls[0]![0] as ArrayBuffer
    expect(envelope).toBeInstanceOf(ArrayBuffer)
    const headerLen = new DataView(envelope).getUint32(0, false)
    const header = JSON.parse(new TextDecoder().decode(new Uint8Array(envelope, 4, headerLen))) as {
      filename: string
      mime: string
      size: number
    }
    expect(header).toEqual({
      filename: '法穿问答.md',
      mime: 'text/markdown;charset=utf-8',
      size: new TextEncoder().encode('文书正文').byteLength,
    })
    expect(new TextDecoder().decode(new Uint8Array(envelope, 4 + headerLen))).toBe('文书正文')
    expect(revokeObjectURL).not.toHaveBeenCalled()
  })
})

describe('downloadUrl', () => {
  it('直链下载不创建 ObjectURL，filename 省略时不设 download（交给响应头）', () => {
    downloadUrl('/api/v1/files/7?ticket=abc')
    expect(createObjectURL).not.toHaveBeenCalled()
    expect(clicked).toHaveLength(1)
    expect(clicked[0]).toMatchObject({
      href: '/api/v1/files/7?ticket=abc',
      download: null,
      rel: 'noopener',
      inDomAtClick: true,
    })
    expect(revokeObjectURL).not.toHaveBeenCalled()
  })

  it('给了 filename 则设 download 属性', () => {
    downloadUrl('/media/x/合同.pdf', '合同.pdf')
    expect(clicked[0]?.download).toBe('合同.pdf')
  })
})
