/**
 * 非诉工作台汇总条（标题行 + 一格一数的统计条）。
 *
 * 非诉两条工作台（专项 / 跨境审查 / 常年顾问）的顶部汇总都是同一套排版，
 * 原先这三件私有小件长在 `nonlit-workbench.tsx` 里、不对外导出，拆分时若各自
 * 复制一份就等于埋三个口径。它不依赖任何场景的领域数据，所以直接放在
 * `nonlit/` 根层（2026-11 收口演示数据时从 `nonlit/special/special-stat.tsx`
 * 搬上来：专项那屏的演示子卡已整体下线，`nonlit/special/` 目录随之取消）。
 */

import type { ReactNode } from 'react'

import { cn } from '@/lib/utils'

/** 整卡标题 + 可选副标题 + 右侧动作槽 */
export function SectionHead({
  title,
  hint,
  action,
}: {
  title: string
  hint?: string
  action?: ReactNode
}) {
  return (
    <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
      <h3 className="text-body font-[620]">{title}</h3>
      {hint ? <span className="text-meta text-muted-foreground">{hint}</span> : null}
      {action ? <div className="ml-auto flex items-center gap-1.5">{action}</div> : null}
    </div>
  )
}

/**
 * 分格统计条：**没有底、没有外框**，只有格与格之间的一条竖线。
 *
 * 原来这里是 `rounded-card border border-border-light bg-secondary/30`——一个铺在
 * 白卡上的圆角灰盒，装五组数字。而 `bg-secondary/30` 落在 `#ffffff` 上约等于
 * `#fcfcfc`，与白卡只差 3 个 hex：既读不出"这是另一层"，又凭空多出一个框。
 *
 * 参考 new-litigation-visualization 的大数字排版（`charts.py:328-354` 的百点方阵图例）：
 * 标签在上、数字在下、**全部左对齐、零底色、零边框、零分隔块**，层次只靠字号与灰阶跳档。
 * 分隔改用一条竖线（`divide-x divide-border`）——线的分量远小于一个面。
 */
export function StatStrip({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <div
      className={cn(
        'grid divide-x divide-border max-sm:divide-x-0 max-sm:gap-x-3 max-sm:gap-y-2.5',
        className,
      )}
    >
      {children}
    </div>
  )
}

/**
 * 单格：小标签在上、大数字在下，左对齐。
 *
 * 字号从 14 提到 17：这五组数字是整屏最先该被读到的信息，而原来它们和白卡上
 * 任何一行正文一样大。参考项目的比例是 `label 16 / value 46`（约 1:2.9），
 * 我们这里 10.5 / 17 ≈ 1:1.6，是"版面里放得下的最大比例"。
 *
 * 语气色只上在数字上，标签一律灰——一个格子里只有一个彩色元素。
 */
export function StatCell({ label, value, tone }: { label: string; value: ReactNode; tone?: 'green' | 'red' | 'yellow' | 'blue' }) {
  const map = {
    green: 'text-status-green-fg',
    red: 'text-status-red-fg',
    yellow: 'text-status-yellow-fg',
    blue: 'text-status-blue',
  } as const
  return (
    <div className="min-w-0 px-3 first:pl-0 last:pr-0 max-sm:px-0">
      <div className="truncate text-micro leading-[1.5] text-muted-foreground">{label}</div>
      <div className={cn('mt-[3px] text-lead leading-[1.25] font-[650] tabular-nums', tone ? map[tone] : 'text-foreground')}>
        {value}
      </div>
    </div>
  )
}
