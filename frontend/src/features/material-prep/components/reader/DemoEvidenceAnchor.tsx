/**
 * 第 7 步「证据回源」：在**真实预处理阅读器**里，把证据锚点做成「点一下就跳到原页那一行」。
 *
 * ## 为什么不再自己画一个「原件·第 N 页」的面板
 *
 * 之前那一版演示帧是另画的：左边列锚点、右边排一份带行号的高亮文本，底部还写着
 * 「行级锚点是本次演示的展示层」。它把「回源」这件事讲成了一张图，而产品里回源真正的
 * 样子就是**打开预处理那份材料、滚到那一页、把那一行框出来**——同一个阅读器、同一份
 * PDF、同一套坐标。所以这里只加一个窄侧栏：把当前段的锚点摆出来，点哪条，
 * 阅读器就 `onLocate(key)` 滚到原页并高亮对应块（复用右栏 Markdown ↔ 页面那套
 * 现成的双向定位）。
 *
 * ## 为什么是浮在右侧的窄栏，而不是页头的一条横条
 *
 * 横条试过，是真机缺陷：锚点**按块**列（一页对账单就是几十个块），`flex-wrap` 横条会
 * 折成十几行，而它是 `FixedReader`（`fixed inset-0 flex flex-col`）里的一个普通 flex
 * 子项——高度撑起来后把中栏页面流（`flex-1 min-h-0`）压成 0 高：锚点面板铺满视口，
 * 阅读器整个看不见，「回到那一行」也就无从看起。所以这里改成**不参与布局**的
 * `absolute` 窄栏（定宽 + `max-h` + 自己滚动），无论锚点多少都只占右缘一小块。
 *
 * ## 数据从哪来
 *
 * 只用**当前聚焦段的 `blocks`**（阅读器本来就有的东西，带页号与原文），不引演示包里的
 * 任何锚点常量——那会变成「两个真相源」，材料一换就必然对不上。锚点文案就是那块原文，
 * 页号就是它的真实页号，行号不编（阅读器的块坐标是块级，不是印刷行号）。
 *
 * ## 边界
 *
 * - 只在 URL 带 `?demoAnchor=evidence` 时挂载；正常办案路径零渲染、零副作用。
 * - 条本身不含跳转副作用：点锚点调的是 ReaderBody 传进来的 `onLocate`，
 *   与右栏 Markdown 点击走同一条路径（同一个高亮、同一份滚动实现）。
 */

import { Crosshair, FileSearch } from 'lucide-react'

import { cn } from '@/lib/utils'

export interface EvidenceAnchorChip {
  /** 阅读器的块键（`<segId>:<page>:<idx>`），直接喂给 `onLocateBlock` */
  key: string
  /** 真实页号 */
  page: number
  /** 这一块的原文（截断显示，完整文本在 title 里） */
  text: string
}

export function DemoEvidenceAnchor({
  segmentName,
  chips,
  activeKey,
  onLocate,
}: {
  segmentName: string
  chips: EvidenceAnchorChip[]
  activeKey: string | null
  onLocate: (key: string) => void
}) {
  // `absolute`：不占 FixedReader 的高度分配，锚点再多也压不到中栏页面流；
  // `top-[62px]` 贴在 54px 的阅读器顶栏下方，不压顶栏按钮。
  return (
    <div
      role="status"
      aria-label="证据回源锚点"
      className="absolute right-3 top-[62px] z-20 flex max-h-[58vh] w-[248px] flex-col gap-1.5 rounded-[10px] border border-border bg-card/95 p-2.5 text-[12px] shadow-[0_10px_28px_rgba(0,0,0,0.14)] backdrop-blur"
    >
      <div className="flex shrink-0 items-center gap-1.5 font-semibold text-foreground">
        <FileSearch className="size-4 shrink-0 text-status-amber" aria-hidden />
        <span className="shrink-0">证据回源</span>
        <span className="min-w-0 flex-1 truncate text-right font-normal text-muted-foreground">{segmentName}</span>
      </div>

      <div className="flex min-h-0 flex-1 flex-col gap-1 overflow-y-auto">
        {chips.length === 0 ? (
          <span className="text-[11.5px] text-muted-foreground">本段没有可回源的块坐标</span>
        ) : (
          chips.map((chip) => {
            const active = chip.key === activeKey
            return (
              <button
                key={chip.key}
                type="button"
                onClick={() => onLocate(chip.key)}
                title={chip.text}
                className={cn(
                  'flex w-full items-center gap-1.5 rounded-[7px] border px-2 py-1 text-left text-[11px] transition-colors',
                  active
                    ? 'border-status-amber/60 bg-status-yellow-bg font-medium text-foreground'
                    : 'border-border bg-background text-muted-foreground hover:border-foreground/30 hover:text-foreground',
                )}
              >
                <Crosshair className="size-3 shrink-0" aria-hidden />
                <span className="shrink-0 font-mono tabular-nums">第 {chip.page} 页</span>
                <span className="min-w-0 truncate">「{chip.text}」</span>
              </button>
            )
          })
        )}
      </div>

      <span className="shrink-0 text-[10.5px] leading-4 text-muted-foreground">点锚点 → 滚到原页并高亮该行</span>
    </div>
  )
}
