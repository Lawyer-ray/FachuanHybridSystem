import type { GuaranteeQuoteContext } from '../../api'

/**
 * 询价（财产保全担保报价）的**纯展示口径**：状态词、一句话摘要、金额格式。
 *
 * 抽成独立文件有两个原因：
 * 1. 抽屉的行（`CourtActionsGroup`）与弹窗（`GuaranteeDialog`）都要说「报了几家 / 推荐哪家」，
 *    两处各编一套必然漂成两种说法；
 * 2. `GuaranteeDialog.tsx` 只导出组件（react-refresh 的 `only-export-components`）。
 */

/** 后端英文枚举 → 中文（未收录原样透出，不吞未知状态） */
export const QUOTE_STATUS_LABELS: Record<string, string> = {
  pending: '等待中',
  running: '询价中',
  success: '询价成功',
  partial_success: '部分成功',
  failed: '询价失败',
}

/** 询价还在跑（`pending` / `running`）→ 弹窗要按 3 秒刷新报价 */
export function quoteInFlight(quote: GuaranteeQuoteContext | null | undefined): boolean {
  const status = quote?.status ?? ''
  return status === 'pending' || status === 'running'
}

/** 一句话概括「询价到哪一步了」——抽屉行与弹窗共用同一句话 */
export function quoteSummary(quote: GuaranteeQuoteContext | null | undefined): string {
  if (!quote) return '尚未询价'
  const parts = [
    `${QUOTE_STATUS_LABELS[quote.status] ?? quote.status} · 已获取报价 ${quote.success_count}/${quote.total_companies}`,
  ]
  if (quote.recommended_company) parts.push(`推荐 ${quote.recommended_company}`)
  return parts.join(' · ')
}

/** 报价区间：`¥1000 ~ ¥2000`；两个值相同时只显示一个 */
export function quoteRange(min: string, max: string): string {
  const lo = String(min || '').trim()
  const hi = String(max || '').trim()
  if (lo && hi) return lo === hi ? `¥${lo}` : `¥${lo} ~ ¥${hi}`
  if (lo) return `¥${lo}`
  return hi ? `~ ¥${hi}` : '-'
}

/** 最高可申请保全金额按「亿」显示（法院侧口径，与 admin 那一页一致） */
export function maxApplyAmountYi(raw: string): string {
  const value = Number(raw)
  if (!raw || !Number.isFinite(value)) return '-'
  return `¥${(value / 100000000).toFixed(2)}亿`
}
