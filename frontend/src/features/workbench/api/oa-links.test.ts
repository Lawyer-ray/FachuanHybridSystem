// @vitest-environment jsdom
/**
 * 律所 OA 本机直开的链接推导。
 *
 * 关键一条：`law_firm_oa_guid` 不在 REST 契约里，但 **它就在 `law_firm_oa_url` 的
 * `keyid=` 参数里**（后端 `build_case_detail_url` 拼的）。这里钉住这个前提——
 * 哪天后端改了 URL 形态，抠不出 GUID 就会静默退回服务端链路（慢），必须有人知道。
 */
import { afterEach, describe, expect, it, vi } from 'vitest'

import { OA_STAMP_URL, oaGuidFromUrl, oaInvoiceUrl, openExternalTab } from './oa-links'

const GUID = 'e2871487-7f6f-4d31-9a9b-1c2d3e4f5a6b'
const OA_CASE_URL = `https://ims.jtn.com/project/projectView.aspx?keyid=${GUID}&FirstModel=PROJECT&SecondModel=PROJECT002`

afterEach(() => vi.restoreAllMocks())

describe('oaGuidFromUrl', () => {
  it('从合同已存的 OA 案件链接里抠出 keyid', () => {
    expect(oaGuidFromUrl(OA_CASE_URL)).toBe(GUID)
  })

  it('keyid 不在第一位也能抠到（参数顺序不固定）', () => {
    expect(oaGuidFromUrl(`https://ims.jtn.com/x.aspx?FirstModel=PROJECT&keyid=${GUID}`)).toBe(GUID)
  })

  it('没有 keyid / 空值 / 非 http(s) 一律返回 null（调用方退回服务端链路）', () => {
    expect(oaGuidFromUrl('')).toBeNull()
    expect(oaGuidFromUrl(null)).toBeNull()
    expect(oaGuidFromUrl('https://ims.jtn.com/project/projectView.aspx?keyid=not-a-guid')).toBeNull()
    expect(oaGuidFromUrl('javascript:alert(1)//keyid=' + GUID)).toBeNull()
  })
})

describe('oaInvoiceUrl', () => {
  it('与 admin 用同一串参数（ProjectID + FINANCE 三级菜单）', () => {
    const url = oaInvoiceUrl(GUID)
    expect(url).toContain('/invoice/FapiaoRequestReg.aspx')
    expect(url).toContain(`ProjectID=${GUID}`)
    expect(url).toContain('FirstModel=FINANCE')
    expect(url).toContain('SecondModel=FINANCE002')
    expect(url).toContain('ThirdModel=FINANCE002-04')
  })
})

describe('openExternalTab', () => {
  it('http(s) 才开新标签', () => {
    const spy = vi.spyOn(window, 'open').mockReturnValue(null)
    expect(openExternalTab(OA_CASE_URL)).toBe(true)
    expect(spy).toHaveBeenCalledWith(OA_CASE_URL, '_blank', 'noopener,noreferrer')
  })

  it('javascript: 之类不打开（返回 false，让调用方提示）', () => {
    const spy = vi.spyOn(window, 'open').mockReturnValue(null)
    expect(openExternalTab('javascript:alert(1)')).toBe(false)
    expect(openExternalTab(null)).toBe(false)
    expect(spy).not.toHaveBeenCalled()
  })
})

describe('OA_STAMP_URL', () => {
  it('用印登记页是无参数通用页（和服务端脚本打开的是同一页）', () => {
    expect(OA_STAMP_URL).toBe('https://ims.jtn.com/projdoc/officedocreg.aspx?&FirstModel=PROJECT&SecondModel=PROJECT005')
  })
})
