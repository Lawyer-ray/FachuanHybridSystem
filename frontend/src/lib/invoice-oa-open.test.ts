/**
 * 「申请开票」触发纯逻辑（invoice-oa-open.ts）。
 *
 * 钉住：申请开票一律走服务端 Playwright 预填链路（`openInvoiceInOA`），
 * 无论合同有无律所ID 都不再本机 `window.open` 直开；失败返回 ok:false。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({
  openInvoiceInOA: vi.fn(),
  openExternalTab: vi.fn(),
  oaGuidFromUrl: vi.fn((url?: string | null) => {
    const m = /[?&]keyid=([0-9a-fA-F-]{8,})/.exec(url ?? '')
    return m?.[1] ?? null
  }),
}))

vi.mock('@/features/workbench', () => ({
  openInvoiceInOA: h.openInvoiceInOA,
  openExternalTab: h.openExternalTab,
  oaGuidFromUrl: h.oaGuidFromUrl,
}))

import { openInvoiceRequest, resolveOaGuid } from './invoice-oa-open'

beforeEach(() => {
  vi.clearAllMocks()
  h.openInvoiceInOA.mockResolvedValue({
    success: true,
    message: '浏览器已打开并已预填（发票类型/金额/备注），请核对后提交',
  })
})

describe('openInvoiceRequest', () => {
  it('有律所ID 也走服务端 openInvoiceInOA，不 window.open', async () => {
    const r = await openInvoiceRequest({ id: 448, oaGuid: 'guid-448', oaUrl: null })
    expect(h.openInvoiceInOA).toHaveBeenCalledWith(448)
    expect(h.openExternalTab).not.toHaveBeenCalled()
    expect(r).toEqual({
      ok: true,
      via: 'server',
      message: '浏览器已打开并已预填（发票类型/金额/备注），请核对后提交',
    })
  })

  it('无律所ID 同样调 openInvoiceInOA', async () => {
    h.openInvoiceInOA.mockResolvedValue({ success: true, message: '' })
    const r = await openInvoiceRequest({ id: 449, oaGuid: null, oaUrl: null })
    expect(h.openInvoiceInOA).toHaveBeenCalledWith(449)
    expect(r.ok).toBe(true)
    expect(r.via).toBe('server')
    expect(r.message).toContain('请核对后提交')
  })

  it('请求失败返回 ok:false 与可读文案', async () => {
    h.openInvoiceInOA.mockRejectedValue(new Error('OA 未登录'))
    const r = await openInvoiceRequest({ id: 450 })
    expect(r.ok).toBe(false)
    expect(r.via).toBe('server')
    expect(r.message).toContain('OA 未登录')
  })
})

describe('resolveOaGuid', () => {
  it('契约字段优先，缺失才从 oaUrl 的 keyid 抠', () => {
    const g1 = 'e2871487-5c3f-463f-98c8-876f3e11c995'
    const g2 = '9a8b7c6d-5e4f-4a3b-8c2d-1e0f9a8b7c6d'
    expect(resolveOaGuid({ oaGuid: g1, oaUrl: `https://ims.jtn.com/x?keyid=${g2}` })).toBe(g1)
    expect(resolveOaGuid({ oaGuid: null, oaUrl: `https://ims.jtn.com/x?keyid=${g2}` })).toBe(g2)
    expect(resolveOaGuid({ oaGuid: '  ', oaUrl: null })).toBe('')
  })
})
