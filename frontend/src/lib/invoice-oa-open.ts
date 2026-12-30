/**
 * 「申请开票」的唯一实现 —— 先调 `POST /api/v1/oa-archive/invoice-takeover`
 * 建「无头预填会话」，再让调用方打开 `BrowserTakeoverDialog` 接管该会话。
 *
 * ═══ 谁在用 ═══
 * - `workbench/components/deal-detail/rail-invoice.tsx`（右栏「收费」节的发票行）
 * - `workbench/components/deal-detail/ProjectOaGroup.tsx`（「办理」抽屉 → 按需办理）
 * - `invoice-intake/components/InvoiceIntakeRow.tsx`（首页「待认领发票」每行的「去开票」）
 * - `payment-intake/components/ConfirmedIntakeRow.tsx`（已认领款项的「申请开票」）
 *
 * 上提到 `lib/` 的原因：入口在多个 feature 里。原地不动就得让 invoice-intake /
 * payment-intake 深引办案域的内部文件，或者在首页**复制一份端点调用**——
 * 两者都会让开票入口漂成两套行为。这里从办案域的桶出口 `@/features/workbench`
 * 取端点（跨域只走 index）。
 *
 * ═══ 无头预填 + 5090 网页接管 ═══
 * `POST /api/v1/oa-archive/invoice-takeover` 让后端起**无头** Chromium：注入 OA 登录态
 * （缓存 cookies → 纯 HTTP 无感续期）→ 有律所ID 直达开票申请页、否则按案号搜案 →
 * 预填 发票类型=普票 / 发票金额（未开票金额优先，其次固定律师费）/ 备注（案号-案件名称），
 * **不点保存/不提交**。返回 `session_id` 后由入口挂 `<BrowserTakeoverDialog sessionId=…>`
 * 把无头页面推流到 5090 网页，律师核对后自己点「保存」。
 *
 * 登录态失效时后端不在无头会话里等扫码，直接可读 400（`OA_SESSION_MISSING`）：
 * 这里把它标成 `needOaLogin: true`，调用方提示先扫码登录 OA（`OaLoginDialog`）再重试。
 *
 * 旧有头链路 `POST /api/v1/oa-archive/open-invoice`（admin 财务页仍用）保留在
 * `archive.ts::openInvoiceInOA`，本文件不再调用它。
 *
 * 为什么不在这里弹 toast：各入口的呈现方式不同（发票行 toast、「办理」抽屉行内
 * ActionRun），结果只回给调用方，由它决定怎么说。
 */

import { errMessage } from '@/lib/errors'
import { oaGuidFromUrl } from '@/features/workbench'
import { startInvoiceTakeover } from '@/features/workbench'

/** OA 登录态失效的可读错误码（后端 `OASessionMissingError`） */
export const OA_SESSION_MISSING_CODE = 'OA_SESSION_MISSING'

/**
 * 律所ID 解析：契约字段（`law_firm_oa_guid`）优先，没落库才从 OA 链接的
 * `keyid=` 里抠（老数据只有 url 没有 guid，见 `api/oa-links.ts`）。
 */
export function resolveOaGuid(input: { oaGuid?: string | null; oaUrl?: string | null }): string {
  return (input.oaGuid ?? '').trim() || oaGuidFromUrl(input.oaUrl) || ''
}

/** 从后端错误体里取 code（ky HTTPError.data 为已解析 JSON） */
function errorCode(e: unknown): string {
  const data = (e as { data?: unknown } | null)?.data
  if (data && typeof data === 'object') {
    const code = (data as { code?: unknown }).code
    if (typeof code === 'string') return code
  }
  return ''
}

export interface InvoiceOaOpened {
  ok: boolean
  /** 给人看的一句话结果（成功话术 / 失败原因），调用方原样呈现即可 */
  message: string
  /** 固定 `server` = 服务端自动化（较慢，自动预填） */
  via: 'direct' | 'server'
  /** 成功时后端建好的无头接管会话 id：入口用它打开 `BrowserTakeoverDialog` */
  sessionId: string | null
  /** 成功时会话当前 URL（可作 `BrowserTakeoverDialog` 的 url 展示/兜底） */
  url: string
  /** OA 登录态失效（`OA_SESSION_MISSING`）：调用方应提示先扫码登录 OA 再重试 */
  needOaLogin: boolean
}

/**
 * 申请开票：建无头预填接管会话，返回 sessionId 交给入口打开接管弹窗。
 *
 * 有/无律所ID 仍由服务端按合同字段决定直达还是搜案号；金额/备注/不提交口径不变。
 */
export async function openInvoiceRequest(deal: {
  id: number
  oaGuid?: string | null
  oaUrl?: string | null
}): Promise<InvoiceOaOpened> {
  try {
    const r = await startInvoiceTakeover(deal.id)
    return {
      ok: true,
      via: 'server',
      message: '已打开远程接管，请在页面核对并点保存',
      sessionId: r.session_id,
      url: r.url || '',
      needOaLogin: false,
    }
  } catch (e) {
    const needOaLogin = errorCode(e) === OA_SESSION_MISSING_CODE
    return {
      ok: false,
      via: 'server',
      message: needOaLogin
        ? errMessage(e, 'OA 登录态失效，请先扫码登录 OA 后再试')
        : errMessage(e, '打开开票页失败'),
      sessionId: null,
      url: '',
      needOaLogin,
    }
  }
}
