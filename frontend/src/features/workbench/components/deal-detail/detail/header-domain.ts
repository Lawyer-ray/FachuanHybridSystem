import type { WorkbenchDeal } from '../../../types'
import type { MetaPart } from './case-section-domain'
import type { DueTone, NearestDeadline } from './rail-domain'
import { dueToneLabel } from './rail-domain'

/**
 * 页头 meta：类型 · 状态 · 建档编号（空值不渲染）。
 * 我方 → 对方与主办不再出现在页头——右栏「当事人」「办案团队」卡已完整展示，页头重复一遍只会把标题推得更长。
 */
export function headerMetaParts(deal: WorkbenchDeal): MetaPart[] {
  const parts: MetaPart[] = []
  if (deal.ctype) parts.push({ v: deal.ctype, strong: true })
  if (deal.statusLabel) parts.push({ v: deal.statusLabel, strong: true })
  if (deal.filingNo) parts.push({ k: '建档', v: deal.filingNo })
  return parts
}

/** 面包屑短名：全称动辄五六十字会顶满一整行，18 字足够定位；完整名在主标题和 hover title 里 */
export function crumbName(name: string, cap = 18): string {
  return name.length > cap ? name.slice(0, cap) + '…' : name
}

/** 页头「最近期限」chip 的可见文案与读屏全名（抽成纯函数，两处页头共用同一口径） */
export interface DeadlineChipView {
  tone: DueTone
  days: number
  /** 可见文案：「已逾期 2 天：开庭审理」/「今天到期：…」/「3 天后到期：…」 */
  text: string
  /** 读屏全名：「内容，YYYY-MM-DD，今天到期 / 3 天后 / 已逾期 2 天」 */
  ariaLabel: string
}

/**
 * 页头期限 chip：只给 7 天内与已逾期（`later` 返回 null，不占位；与 caseboard「≤7 天才出 chip」同口径）。
 * 正文截断到 12 字，完整名放 aria-label 与 title。
 */
export function deadlineChipView(near: NearestDeadline | null): DeadlineChipView | null {
  if (!near || near.tone === 'later') return null
  const label = dueToneLabel(near.tone, near.days)
  const prefix =
    near.tone === 'overdue'
      ? `已逾期 ${Math.max(0, -near.days)} 天`
      : near.tone === 'today'
        ? '今天到期'
        : `${Math.max(0, near.days)} 天后到期`
  return {
    tone: near.tone,
    days: near.days,
    text: `${prefix}：${crumbName(near.content, 12)}`,
    ariaLabel: `${near.content}，${near.due}，${label}`,
  }
}

/**
 * chip 的 tone → 外观类：颜色 + 形状双通道（逾期红虚线圈、今天红实点、3 天内黄实点、
 * 7 天内中性空心环）；颜色只用语义令牌。
 */
export function deadlineChipClasses(tone: DueTone): { box: string; dot: string } {
  if (tone === 'overdue')
    return {
      box: 'border-status-red bg-status-red-bg text-status-red-fg',
      dot: 'border-[1.5px] border-dashed border-status-red',
    }
  if (tone === 'today')
    return {
      box: 'border-status-red bg-status-red-bg text-status-red-fg',
      dot: 'bg-status-red',
    }
  if (tone === 'soon3')
    return {
      box: 'border-status-yellow/70 bg-status-yellow-bg text-status-yellow-fg',
      dot: 'bg-status-yellow',
    }
  return {
    box: 'border-border-light bg-card text-muted-foreground hover:bg-secondary',
    dot: 'border-[1.5px] border-muted-foreground bg-card',
  }
}
