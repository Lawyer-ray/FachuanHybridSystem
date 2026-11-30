/**
 * 「申请开票」的唯一实现 —— 与 admin 合同财务页那颗按钮**同一条链路**
 * （`backend/apps/contracts/templates/admin/contracts/contract/partials/finance.html`
 * 的 `openInvoicePage`）。
 *
 * ═══ admin 的两条链路，这里一对一对齐 ═══
 * 1. **合同有律所ID（`law_firm_oa_guid`）** → 本机浏览器直拼 OA 的
 *    `FapiaoRequestReg.aspx?ProjectID=<GUID>` 新标签打开。律师浏览器本来就有 OA
 *    网关会话（飞连/SSO），秒开。
 * 2. **没有律所ID** → 服务端 Playwright（登录 → 查案号 → 搜到案件 → 打开开票页），
 *    几十秒，且窗口开在跑后端的那台机器上，不是本机。
 *
 * 两个入口共用本模块，避免「抽屉里直开、收费节里走服务端」这种同屏两套行为：
 * - `RailFees`（右栏「收费」节的发票行，日常入口）
 * - `ProjectOaGroup`（「办理」抽屉 → 按需办理 → 申请开票，补充入口）
 *
 * 为什么不在这里弹 toast：两个入口的呈现方式不同（一个 toast、一个行内 ActionRun），
 * 结果只回给调用方，由它决定怎么说。
 */

import { errMessage } from '@/lib/errors'

import { oaGuidFromUrl, oaInvoiceUrl, openExternalTab, openInvoiceInOA } from '../../api'

/**
 * 律所ID 解析：契约字段（`law_firm_oa_guid`）优先，没落库才从 OA 链接的
 * `keyid=` 里抠（老数据只有 url 没有 guid，见 `api/oa-links.ts`）。
 */
export function resolveOaGuid(input: { oaGuid?: string | null; oaUrl?: string | null }): string {
  return (input.oaGuid ?? '').trim() || oaGuidFromUrl(input.oaUrl) || ''
}

export interface InvoiceOaOpened {
  ok: boolean
  /** 给人看的一句话结果（成功话术 / 失败原因），调用方原样呈现即可 */
  message: string
  /** `direct` = 本机新标签页（秒开）· `server` = 服务端浏览器自动化（较慢） */
  via: 'direct' | 'server'
}

/**
 * 打开 OA 开票申请页。
 *
 * `direct` 分支必须在**用户点击的同一个同步栈**里调 `window.open`，否则会被弹窗拦截
 * —— 所以这里先判 guid、同步开窗，只有降级到服务端时才 `await`。
 */
export async function openInvoiceRequest(deal: {
  id: number
  oaGuid?: string | null
  oaUrl?: string | null
}): Promise<InvoiceOaOpened> {
  const guid = resolveOaGuid(deal)

  if (guid) {
    const ok = openExternalTab(oaInvoiceUrl(guid))
    return {
      ok,
      via: 'direct',
      message: ok ? '已在新标签页打开 OA 申请开票页' : 'OA 开票地址不是 http(s)，已阻止打开',
    }
  }

  try {
    const r = await openInvoiceInOA(deal.id)
    return { ok: true, via: 'server', message: r.message || '已在服务端浏览器打开开票页' }
  } catch (e) {
    return { ok: false, via: 'server', message: errMessage(e, '打开开票页失败') }
  }
}
