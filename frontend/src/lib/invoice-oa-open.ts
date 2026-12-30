/**
 * 「申请开票」的唯一实现 —— 与 admin 合同财务页那颗按钮**同一条链路**
 * （`backend/apps/contracts/templates/admin/contracts/contract/partials/finance.html`
 * 的 `openInvoicePage`）。
 *
 * ═══ 谁在用 ═══
 * - `workbench/components/deal-detail/rail-invoice.tsx`（右栏「收费」节的发票行）
 * - `workbench/components/deal-detail/ProjectOaGroup.tsx`（「办理」抽屉 → 按需办理）
 * - `invoice-intake/components/InvoiceIntakeRow.tsx`（首页「待认领发票」每行的「去开票」）
 *
 * 上提到 `lib/` 的原因：第三个入口在**另一个 feature**里。原地不动就得让
 * invoice-intake 深引办案域的内部文件，或者在首页**复制一份端点调用**——
 * 两者都会让开票入口漂成两套行为。这里从办案域的桶出口 `@/features/workbench`
 * 取 OA 原语与端点（跨域只走 index）。
 *
 * ═══ 服务端 Playwright 半自动预填 ═══
 * 申请开票**一律**走服务端 Playwright 半自动链路：`POST /api/v1/oa-archive/open-invoice`
 * —— 服务端浏览器登录 OA（有律所ID 直达开票申请页，否则按案号搜案），自动预填
 * 发票类型=普票 / 发票金额（未开票金额优先，其次固定律师费）/ 备注（案号-案件名称），
 * 窗口留给律师核对后自己提交（不自动保存/不提交）。不再本机直开让用户手填。
 *
 * 为什么不在这里弹 toast：各入口的呈现方式不同（发票行 toast、「办理」抽屉行内
 * ActionRun），结果只回给调用方，由它决定怎么说。
 */

import { errMessage } from '@/lib/errors'
import { oaGuidFromUrl, openInvoiceInOA } from '@/features/workbench'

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
  /** 固定 `server` = 服务端浏览器自动化（较慢，自动预填） */
  via: 'direct' | 'server'
}

/**
 * 打开 OA 开票申请页并自动预填（发票类型=普票 / 金额 / 备注）。
 *
 * 始终走服务端 Playwright 链路；有/无律所ID 由服务端根据合同字段决定直达还是搜案号。
 */
export async function openInvoiceRequest(deal: {
  id: number
  oaGuid?: string | null
  oaUrl?: string | null
}): Promise<InvoiceOaOpened> {
  try {
    const r = await openInvoiceInOA(deal.id)
    return { ok: true, via: 'server', message: r.message || '已打开 OA 开票申请页并预填，请核对后提交' }
  } catch (e) {
    return { ok: false, via: 'server', message: errMessage(e, '打开开票页失败') }
  }
}
