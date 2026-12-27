import { Skeleton } from '@/components/shared/Skeleton'
import { cn } from '@/lib/utils'

import { DETAIL_PAGE_CLS } from './DealDocLayout'

/** 三个详情页各自的首屏加载骨架：结构同形，只有读屏文案与列块数微调。 */
export type DetailSkeletonVariant = 'deal' | 'nonlit' | 'case'

const STATUS_TEXT: Record<DetailSkeletonVariant, string> = {
  deal: '正在加载委托…',
  nonlit: '正在加载项目…',
  case: '正在加载案件…',
}

/** 与 DealDocLayout 的 COLUMNS_CLS 同断点：窄屏单列，宽屏左主列 + 右事实栏。 */
const SKELETON_COLUMNS_CLS =
  'grid items-start gap-[18px] grid-cols-1 ' +
  '@min-[820px]:grid-cols-[minmax(0,1fr)_320px] ' +
  '@min-[1100px]:grid-cols-[minmax(0,1fr)_340px] ' +
  '@min-[1400px]:grid-cols-[minmax(0,1fr)_360px] ' +
  '@min-[1520px]:grid-cols-[minmax(0,1fr)_400px]'

/** 单张占位卡的壳：与真 Card 同一串圆角 / 描边 / 底色 / 轻阴影，数据到位时框不跳。 */
const SKELETON_CARD_CLS = 'rounded-panel border border-border bg-card p-5 shadow-sm max-[680px]:px-3.5'

/** 灰条统一底色走 muted、脉冲在 reduced-motion 下停（圆角沿用 Skeleton 自带的 rounded-card）。 */
function Bar({ className }: { className?: string }) {
  return <Skeleton className={cn('bg-muted', className)} />
}

/** 一张卡的占位：卡标题条 + `lines` 行正文条。 */
function CardBlock({ lines, headWidth = 'w-32' }: { lines: number; headWidth?: string }) {
  return (
    <div className={SKELETON_CARD_CLS}>
      <Bar className={cn('h-4', headWidth)} />
      <div className="mt-4 space-y-2.5">
        {Array.from({ length: lines }, (_, i) => (
          <Bar key={i} className={cn('h-3', i === lines - 1 ? 'w-2/3' : i === 0 ? 'w-full' : 'w-5/6')} />
        ))}
      </div>
    </div>
  )
}

/**
 * 详情页加载骨架（委托 / 非诉 / 案件独立页共用）。
 *
 * 形状照着真页来：顶部面包屑 + 标题 + meta + 右侧动作块，下面左主列卡片 +
 * 右事实栏卡片；外框复用 `DETAIL_PAGE_CLS` 的宽度与内边距，最小高度取真内容
 * 的「一屏减页头」，数据到手换内容时纵向不跳。
 *
 * 无障碍：
 * - 装饰块全部 `aria-hidden`（`Skeleton` 自身也带），读屏不念一堆空 div；
 * - `sr-only` 的 `role="status" aria-live="polite"` 播报「正在加载…」，保留旧
 *   `LoadingBlock` 的播报，不倒退成静默；
 * - 外层容器 `aria-busy="true"`，等数据到位由页面整个换掉；
 * - 不出现 Loader2 / 转圈 spinner。
 *
 * `visual` 由调用方用 `useDelayedLoading(isLoading)` 控制：300ms 内只保留这个
 * 同底色空容器与 sr-only 播报（不闪灰块），到点才挂装饰骨架；加载完成时页面
 * 直接卸载本组件，隐藏不延迟。
 */
export function DetailLoadingSkeleton({
  variant,
  visual = true,
}: {
  variant: DetailSkeletonVariant
  /** 延迟门通过后才画灰块；仍在门槛内时保留空容器与读屏播报 */
  visual?: boolean
}) {
  // 三个变体共用的骨架框架；差异只体现在左栏是否多一条周期轴 / 页签条占位。
  const hasTermStrip = variant === 'nonlit'
  const hasTabStrip = variant === 'case'
  return (
    <div
      aria-busy="true"
      data-detail-skeleton={variant}
      className={cn(DETAIL_PAGE_CLS, 'min-h-[calc(var(--app-vh)*100-100px)]')}
    >
      <span role="status" aria-live="polite" className="sr-only">
        {STATUS_TEXT[variant]}
      </span>

      {visual ? (
        <div aria-hidden="true" data-detail-skeleton-visual="">
          {/* 页头：面包屑细条 / 标题粗条 + meta 细条 / 右侧动作块 */}
          <div className="flex items-center gap-2">
            <Bar className="h-3 w-12" />
            <Bar className="h-3 w-24" />
          </div>
          <div className="mt-3 mb-4 flex flex-wrap items-start gap-[18px] max-[680px]:gap-2.5">
            <div className="min-w-0 flex-1 space-y-2.5 max-[680px]:basis-full">
              <Bar className="h-7 w-60 max-w-full" />
              <Bar className="h-3 w-72 max-w-full" />
            </div>
            <div className="ml-auto flex flex-wrap gap-2 pt-1.5 max-[680px]:ml-0 max-[680px]:w-full max-[680px]:basis-full max-[680px]:pt-0">
              <Bar className="h-8 w-20" />
              <Bar className="h-8 w-16" />
              <Bar className="h-8 w-24" />
            </div>
          </div>

          {hasTermStrip ? (
            <div className={cn(SKELETON_CARD_CLS, 'mb-[18px]')}>
              <Bar className="h-4 w-28" />
              <Bar className="mt-3 h-2 w-full" />
            </div>
          ) : null}

          <div className={SKELETON_COLUMNS_CLS}>
            <div className="min-w-0 space-y-[18px]">
              {hasTabStrip ? (
                <div className="flex items-center gap-2">
                  <Bar className="h-7 w-16 rounded-card" />
                  <Bar className="h-7 w-16 rounded-card" />
                  <Bar className="h-7 w-16 rounded-card" />
                  <Bar className="h-7 w-16 rounded-card" />
                </div>
              ) : null}
              <CardBlock lines={3} headWidth="w-36" />
              <CardBlock lines={2} headWidth="w-28" />
            </div>
            <div className="min-w-0 space-y-[18px]">
              <CardBlock lines={3} headWidth="w-20" />
              <CardBlock lines={2} headWidth="w-24" />
            </div>
          </div>
        </div>
      ) : null}
    </div>
  )
}
