/**
 * OnlyOffice 接入层。
 *
 * 这一层薄，但每条都决定「请求打到哪、带什么」。尤其是编辑器配置必须由后端签发
 * （DS 的 JWT_SECRET 不能进浏览器），地址写错就等于把签名环节整个绕过。
 *
 * 这里按**实际契约**钉：配置与画布状态走 GET + query，ack 走 POST（`canvas-ack`）。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'

const kyMock = vi.hoisted(() => ({ post: vi.fn(), get: vi.fn() }))

vi.mock('@/lib/api', () => ({ createApiClient: () => kyMock }))

import { ackCanvasSynced, getCanvasState, getEditorConfig } from './api'

function chain<T>(value: T) {
  return { json: () => Promise.resolve(value) }
}

beforeEach(() => {
  kyMock.post.mockReset()
  kyMock.get.mockReset()
})

describe('onlyoffice api', () => {
  it('getEditorConfig：GET editor-config，四个参数进 query', async () => {
    const payload = { config: { document: {} } }
    kyMock.get.mockReturnValue(chain(payload))

    const result = await getEditorConfig('/media/a.docx', 'a.docx', 'review', 'v1')

    expect(result).toBe(payload)
    const path = kyMock.get.mock.calls[0]![0] as string
    expect(path.startsWith('editor-config?')).toBe(true)
    const qs = new URLSearchParams(path.split('?')[1])
    expect(qs.get('file_url')).toBe('/media/a.docx')
    expect(qs.get('file_name')).toBe('a.docx')
    expect(qs.get('mode')).toBe('review')
    expect(qs.get('version')).toBe('v1')
    // 没有 demoActor 时不该带 demo_actor（演示页才需要）
    expect(qs.has('demo_actor')).toBe(false)
  })

  it('getEditorConfig：demoActor 有值时附加 demo_actor', async () => {
    kyMock.get.mockReturnValue(chain({}))

    await getEditorConfig('/media/a.docx', 'a.docx', 'edit', '', 'client')

    const qs = new URLSearchParams((kyMock.get.mock.calls[0]![0] as string).split('?')[1])
    expect(qs.get('demo_actor')).toBe('client')
  })

  it('getCanvasState：GET canvas-state，file_url 进 query', async () => {
    kyMock.get.mockReturnValue(chain({ stale: true, reason: '磁盘更新', dropped_at: null }))

    const result = await getCanvasState('/media/a.docx')

    expect(result.stale).toBe(true)
    const qs = new URLSearchParams((kyMock.get.mock.calls[0]![0] as string).split('?')[1])
    expect(qs.get('file_url')).toBe('/media/a.docx')
  })

  it('ackCanvasSynced：POST canvas-ack，结果原样带回', async () => {
    kyMock.post.mockReturnValue(chain({ ok: false, reason: '文档已变更' }))

    expect(await ackCanvasSynced('/media/a.docx')).toEqual({ ok: false, reason: '文档已变更' })
    expect(kyMock.post.mock.calls[0]![0]).toBe('canvas-ack')
    expect(kyMock.post.mock.calls[0]![1].json).toEqual({ file_url: '/media/a.docx' })
  })
})
