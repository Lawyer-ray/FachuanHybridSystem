import { safeHttpUrl } from '@/lib/url'

/**
 * 律所 OA（金诚同达 IMS）的**本机直开**链接。  privacy-allow OA 对接名
 *
 * ═══ 为什么改成直开 ═══
 * 前后端跑在同一台电脑上，律师的浏览器本来就有 OA 的网关会话（飞连/SSO）。
 * 服务端 Playwright 那条链路（登录 → 查案号 → 搜案件 → 填表 → 停在那一页）要几十秒，
 * 而同样的页面用「案件 GUID 拼参数」在本机是**秒开**——admin 的「申请开票」早就这么干了。
 *
 * ═══ GUID 从哪来 ═══
 * 首选契约字段 `law_firm_oa_guid`（已在 `ContractOut` → `deal.oaGuid`）；历史合同
 * 可能只落了链接、没落 GUID，那种情况**它就在合同已有的 `law_firm_oa_url` 里**：
 * `https://ims.jtn.com/project/projectView.aspx?keyid=<GUID>&FirstModel=PROJECT&SecondModel=PROJECT002`
 * （后端 `JTNAdapter.build_case_detail_url` 拼的，见 `apps/oa_filing/.../adapter.py:626`）。
 * 所以前端从 URL 里抠 `keyid` 就等于拿到律所ID，不需要新增字段。
 *
 * ⚠️ 两个来源都没有（未建卷 / 链接里 `keyid` 不是标准 GUID 的脏数据）时抠不出来——
 * 那种情况一律退回服务端链路（`api/archive.ts` 的 `openInvoiceInOA` / `openArchiveInOA`），
 * 行为跟以前一样，不会更差。
 */

const OA_BASE = 'https://ims.jtn.com'

/**
 * 开票申请页 URL（ProjectID + FINANCE / FINANCE002 / FINANCE002-04）。
 *
 * 已不再用于开票入口：申请开票现统一走服务端 Playwright（`lib/invoice-oa-open.ts`
 * → `openInvoiceInOA`），此处仅保留导出兼容旧引用与单测。
 */
export function oaInvoiceUrl(guid: string): string {
  return (
    `${OA_BASE}/invoice/FapiaoRequestReg.aspx?ProjectID=${encodeURIComponent(guid)}` +
    '&FirstModel=FINANCE&SecondModel=FINANCE002&ThirdModel=FINANCE002-04'
  )
}

/**
 * 用印（所函盖章）登记页 —— **不带参数**的通用页面，进去后自己选案件。
 * 服务端 Playwright 也是打开这一页再自动搜案填表（`stamp/constants.py: STAMP_PAGE_URL`），
 * 所以本机直开能省掉「等服务端登录 + 搜案」的那几十秒，代价是要手动选一次案件。
 */
export const OA_STAMP_URL = `${OA_BASE}/projdoc/officedocreg.aspx?&FirstModel=PROJECT&SecondModel=PROJECT005`

/** 从 OA 案件详情链接里抠出案件 GUID（`keyid=` 参数）；抠不到返回 null */
export function oaGuidFromUrl(url: string | null | undefined): string | null {
  if (!url) return null
  const safe = safeHttpUrl(url, '')
  if (!safe) return null
  const m = /[?&]keyid=([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})/.exec(safe)
  return m?.[1] ?? null
}

/**
 * 在新标签打开外部页。
 *
 * 过一遍 `safeHttpUrl`：这些 URL 里可能掺了后端存的历史脏数据（`javascript:` 之类），
 * 直通 `window.open` 等于给它一个执行入口。非 http(s) 一律不打开，返回 false 让调用方提示。
 */
export function openExternalTab(url: string | null | undefined): boolean {
  const safe = safeHttpUrl(url, '')
  if (!safe) return false
  window.open(safe, '_blank', 'noopener,noreferrer')
  return true
}
