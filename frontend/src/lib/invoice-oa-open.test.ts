/**
 * 「申请开票」触发纯逻辑（invoice-oa-open.ts）。
 *
 * 钉住：申请开票一律走后端无头预填 + 5090 远程接管（`startInvoiceTakeover`），
 * 无论合同有无律所ID 都不再本机 `window.open` 直开；成功返回 sessionId 给
 * 入口打开 `BrowserTakeoverDialog`；失败返回 ok:false + 可读文案（OA_SESSION_MISSING
 * 标 needOaLogin）；不再调旧的有头端点 `openInvoiceInOA`。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({
  openInvoiceInOA: vi.fn(),
  startInvoiceTakeover: vi.fn(),
  openExternalTab: vi.fn(),
  oaGuidFromUrl: vi.fn((url?: string | null) => {
    const m = /[?&]keyid=([0-9a-fA-F-]{8,})/.exec(url ?? '')
    return m?.[1] ?? null
  }),
}))

vi.mock('@/features/workbench', () => ({
  openInvoiceInOA: h.openInvoiceInOA,
  startInvoiceTakeover: h.startInvoiceTakeover,
  openExternalTab: h.openExternalTab,
  oaGuidFromUrl: h.oaGuidFromUrl,
}))

import { openInvoiceRequest, resolveOaGuid } from './invoice-oa-open'

beforeEach(() => {
  vi.clearAllMocks()
  h.startInvoiceTakeover.mockResolvedValue({
    session_id: 's1',
    status: 'running',
    url: 'https://ims.jtn.com/invoice/FapiaoRequestReg.aspx?ProjectID=g',
  })
})

describe('openInvoiceRequest', () => {
  it('有律所ID 走 startInvoiceTakeover（无头预填会话），不 window.open、不调旧端点', async () => {
    const r = await openInvoiceRequest({ id: 448, oaGuid: 'guid-448', oaUrl: null })
    expect(h.startInvoiceTakeover).toHaveBeenCalledWith(448)
    expect(h.openInvoiceInOA).not.toHaveBeenCalled()
    expect(h.openExternalTab).not.toHaveBeenCalled()
    expect(r.ok).toBe(true)
    expect(r.via).toBe('server')
    expect(r.sessionId).toBe('s1')
    expect(r.url).toContain('FapiaoRequestReg.aspx')
    expect(r.message).toContain('请')
  })

  it('无律所ID 同样调 startInvoiceTakeover', async () => {
    const r = await openInvoiceRequest({ id: 449, oaGuid: null, oaUrl: null })
    expect(h.startInvoiceTakeover).toHaveBeenCalledWith(449)
    expect(r.ok).toBe(true)
    expect(r.sessionId).toBe('s1')
    expect(r.needOaLogin).toBe(false)
  })

  it('请求失败返回 ok:false 与可读文案', async () => {
    h.startInvoiceTakeover.mockRejectedValue(new Error('OA 未登录'))
    const r = await openInvoiceRequest({ id: 450 })
    expect(r.ok).toBe(false)
    expect(r.via).toBe('server')
    expect(r.sessionId).toBeNull()
    expect(r.message).toContain('OA 未登录')
  })

  it('OA_SESSION_MISSING → needOaLogin=true，提示先扫码登录 OA', async () => {
    const err = Object.assign(new Error('HTTP 400'), {
      data: { code: 'OA_SESSION_MISSING', message: 'OA 登录态失效，请先扫码登录 OA 后再试' },
    })
    h.startInvoiceTakeover.mockRejectedValue(err)
    const r = await openInvoiceRequest({ id: 451 })
    expect(r.ok).toBe(false)
    expect(r.needOaLogin).toBe(true)
    expect(r.message).toContain('扫码登录 OA')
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
