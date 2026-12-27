import { memo } from 'react'
import { ArrowRight, Eye } from 'lucide-react'

import { relDue } from '../domain'
import type { WorkbenchDeal } from '../types'

interface DealRowProps {
  deal: WorkbenchDeal
  /** 右键行 / 👁 按钮：打开详情抽屉 */
  onOpenSheet: (deal: WorkbenchDeal) => void
  /** 左键行 / → 按钮：进项目详情页（单条 `/projects/:id`，诉讼/非诉由页内按 lit 选左栏） */
  onOpenDetail: (deal: WorkbenchDeal) => void
}

/**
 * 行容器结构类：尺寸 / 间距 / 边框 / 分隔线。
 *
 * 抽成常量是为了让骨架行（`DealRowSkeleton`）用**同一串**类。骨架与真行只要差
 * 1px 内边距，数据到位时整页就会跳一下——「加载中不跳」这件事就等于没做。
 * 只放结构类：`group`（交互状态标记）、`cursor-pointer` / `hover:bg-secondary` /
 * `transition-colors`（交互）留在 DealRow 自己身上，骨架不需要它们。
 */
export const DEAL_ROW_SHELL =
  'grid grid-cols-[7px_minmax(0,1fr)_auto_auto] items-center gap-x-[18px] border-b border-border px-4 py-3 last:border-b-0 ' +
  'max-[640px]:grid-cols-[7px_minmax(0,1fr)_auto] max-[640px]:items-start max-[640px]:gap-x-2.5 max-[640px]:gap-y-1.5 max-[640px]:px-3 max-[640px]:py-2.5'

/**
 * 列表行：名称主视觉 + 类型标签 / 我方 vs 对方副行 + 金额/到期右对齐。
 * 类型（民商事/刑事/常法…）只在行内做小标签，不参与分区——分区按争议解决 / 非诉。
 * 交互语义：左键 = 详情页、右键/👁 = 抽屉预览。
 *
 * memo：父级 isFetching 翻转 / 翻页 / 筛选时避免整页行全量 reconcile
 * （props 回调在 WorkbenchPage 已 useCallback 稳定）。
 */
export const DealRow = memo(function DealRow({ deal, onOpenSheet, onOpenDetail }: DealRowProps) {
  const today = deal.daysLeft === 0
  return (
    <div
      data-deal-id={deal.id}
      role="button"
      tabIndex={0}
      className={
        'group cursor-pointer transition-colors hover:bg-secondary active:bg-secondary ' +
        DEAL_ROW_SHELL +
        (today ? ' today' : '')
      }
      onClick={(e) => {
        if ((e.target as HTMLElement).closest('[data-prev]')) return
        onOpenDetail(deal)
      }}
      onKeyDown={(e) => {
        // 键盘可达：Enter / Space 等价左键行（进详情）；右键抽屉无键盘等价，走 👁 按钮
        if (e.key !== 'Enter' && e.key !== ' ') return
        // 行内按钮自身可激活：按键交给按钮，不重复触发行级动作
        if ((e.target as HTMLElement).closest('button')) return
        e.preventDefault()
        onOpenDetail(deal)
      }}
      onContextMenu={(e) => {
        e.preventDefault()
        onOpenSheet(deal)
      }}
    >
      {/* 状态点：今日到期红点脉冲，其余灰点 */}
      <span className="relative flex size-[7px] flex-none items-center justify-center max-[640px]:mt-[7px]">
        {today ? (
          <>
            <span className="absolute size-[7px] animate-ping rounded-full bg-status-red/40" />
            <span className="size-[7px] rounded-full bg-status-red" />
          </>
        ) : (
          <span className="size-[7px] rounded-full bg-border" />
        )}
      </span>

      <div className="min-w-0">
        <div
          title={deal.client}
          className={
            'line-clamp-2 text-lead leading-[1.45] font-[570] tracking-[-0.006em] break-all text-secondary-foreground transition-colors group-hover:text-foreground ' +
            (today ? 'text-foreground' : '')
          }
        >
          {deal.client}
        </div>
        <div className="mt-[3px] flex items-center gap-2 overflow-hidden text-meta whitespace-nowrap text-muted-foreground">
          {deal.ctype && (
            <span className="flex-none rounded-tag border border-border-light bg-secondary/60 px-[5px] text-micro leading-[1.6] font-[550] text-muted-foreground">
              {deal.ctype}
            </span>
          )}
          {/* min-w-0：flex 子项的自动最小宽度是内容宽，不加它 truncate 根本不生效，
              后面的 OA 编号（flex-none）就会顶出容器、压到右侧金额/到期那一列上 */}
          <span className="min-w-0 truncate">
            {deal.parties.client}
            {deal.parties.other && (
              <>
                <span className="mx-1.5 text-micro text-muted-foreground/45">vs</span>
                {deal.parties.other}
              </>
            )}
          </span>
          {/* 窄屏收起 OA 编号：副行的主角是「我方 vs 对方」，编号可在详情页看 */}
          {deal.no && (
            <span className="flex-none text-muted-foreground/70 tabular-nums max-[560px]:hidden">{deal.no}</span>
          )}
        </div>
      </div>

      {/* 金额 / 到期：桌面端占第 3 列右对齐竖排；手机窄屏落到第 2 行横向排布，
          把首行横向宽度全部让给项目名与当事人，空内容时不占行高 */}
      <div
        className={
          'flex flex-none flex-col items-end gap-0.5 text-right max-[640px]:col-span-2 max-[640px]:col-start-2 max-[640px]:row-start-2 max-[640px]:flex-row max-[640px]:flex-wrap max-[640px]:items-center max-[640px]:gap-x-3 max-[640px]:gap-y-0.5 max-[640px]:text-left ' +
          (!deal.amount && deal.daysLeft == null ? 'max-[640px]:hidden' : '')
        }
      >
        {deal.amount && <div className="text-body font-[620] tracking-[-0.01em] tabular-nums">{deal.amount}</div>}
        {deal.daysLeft != null && (
          <div className={'text-meta tabular-nums ' + (today ? 'font-[650] text-status-red-fg' : 'text-muted-foreground')}>
            {relDue(deal.daysLeft)}
          </div>
        )}
      </div>

      {/* 操作区：手机端整行点击即进详情，隐藏冗余的 → 按钮，仅保留 👁 快速预览（触屏无右键） */}
      <div className="flex flex-none gap-[5px] max-[640px]:col-start-3 max-[640px]:row-start-1">
        <button
          type="button"
          data-prev
          title="快速预览（右键行同效）"
          aria-label="快速预览"
          className="tap-expand flex size-[27px] items-center justify-center rounded-card text-muted-foreground/70 opacity-40 transition-all hover:bg-foreground hover:text-background hover:opacity-100 group-hover:opacity-100 max-[640px]:opacity-75"
          onClick={(e) => {
            e.stopPropagation()
            onOpenSheet(deal)
          }}
        >
          <Eye className="size-[14px]" />
        </button>
        <button
          type="button"
          title="打开详情"
          aria-label="打开详情"
          className="tap-expand flex size-[27px] items-center justify-center rounded-card text-muted-foreground/70 opacity-40 transition-all hover:bg-foreground hover:text-background hover:opacity-100 group-hover:opacity-100 max-[640px]:hidden"
          onClick={(e) => {
            e.stopPropagation()
            onOpenDetail(deal)
          }}
        >
          <ArrowRight className="size-[14px]" />
        </button>
      </div>
    </div>
  )
})
