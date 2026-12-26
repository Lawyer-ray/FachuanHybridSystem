/**
 * 收费节的无状态零件：统计格 / 小节眉头 / 开票状态徽标。
 *
 * 只描述「怎么显示」，不取数也不改数；与 RailFees 的取数和归属动作分开，
 * 改视觉时不必在一个 400 行的文件里翻找。
 */

import type { ReactNode } from 'react'

/** 统计格：灰标签 + 粗体金额；未收不可知（风险代理）时降为一字占位 */
export function StatCell({ label, value, muted = false }: { label: string; value: string; muted?: boolean }) {
  return (
    <div className="flex min-w-0 flex-col items-center gap-px px-1 py-[7px]">
      <span className="text-micro whitespace-nowrap text-muted-foreground/80">{label}</span>
      <b className={'max-w-full truncate text-body font-[680] tabular-nums ' + (muted ? 'text-muted-foreground/50' : 'text-secondary-foreground')}>
        {value}
      </b>
    </div>
  )
}

/**
 * 小节标题（收款/发票两条线各自的眉头）：标题 + 计数 + 行尾动作。
 *
 * 动作挂在小节自己的眉头而不是节头：写入口落在它所作用于的那一行旁边（收款行的 ＋），
 * 节头再摆一排文字按钮是同一件事说两遍，也逼着人先读一遍按钮再决定点哪个。
 */
export function Subhead({
  title,
  count,
  extra,
  action,
}: {
  title: string
  count: number
  extra?: string
  action?: ReactNode
}) {
  return (
    <div className="mt-[13px] mb-[5px] flex items-center gap-1.5">
      <span className="text-meta font-[650] text-muted-foreground/80">{title}</span>
      <span className="text-micro tabular-nums text-muted-foreground/60">· {count}</span>
      {extra && <span className="ml-auto text-micro font-[620] text-status-yellow-fg">{extra}</span>}
      {action && <span className="ml-auto flex flex-none items-center">{action}</span>}
    </div>
  )
}

/** 开票状态徽标：跟「这笔钱开没开票」走（票归属到收款，状态随之重算） */
export function InvoiceStatusBadge({ status, label }: { status: string; label?: string }) {
  const tone =
    status === 'INVOICED_FULL'
      ? 'bg-status-green/12 text-status-green-fg'
      : status === 'INVOICED_PARTIAL'
        ? 'bg-status-yellow/12 text-status-yellow-fg'
        : 'bg-secondary text-muted-foreground'
  return (
    <span className={'rounded-tag px-1.5 py-px text-micro font-[620] whitespace-nowrap ' + tone}>
      {label || '未开票'}
    </span>
  )
}
