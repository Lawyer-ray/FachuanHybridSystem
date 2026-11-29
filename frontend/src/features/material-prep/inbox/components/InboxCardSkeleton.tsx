import { Skeleton } from '@/components/shared/Skeleton'

import { INBOX_CARD_SHELL } from './InboxCardItem'

/**
 * 收件箱卡片墙的骨架（首屏加载态）。
 *
 * 照 `InboxCardItem` 的盒子画，**共用 `INBOX_CARD_SHELL`**：卡片墙的栅格行高
 * 由同排最高的卡决定，骨架与实体的盒子一旦不一致，数据到位那一刻整墙会跳一次。
 * 行版 `InboxRowSkeleton` 与本文件是同一条规矩的两份实现——两形态各认自己那串
 * 结构常量，不要把两种盒子塞进同一个。
 *
 * 占位块按「字号 + 行高倍数」写（`h-[1.35em] text-[13px]`），真卡改字号时骨架
 * 跟着变；两行主题的 `min-h-[2.7em]` 与真卡一致，否则骨架比真卡矮一截。
 */
export function InboxCardSkeleton({ count }: { count: number }) {
  return (
    <>
      {Array.from({ length: count }, (_, i) => (
        // `pointer-events-none`：shell 里带着 hover 的过渡类，骨架不该看起来可点
        <div
          key={i}
          data-skeleton-card="inbox"
          className={`${INBOX_CARD_SHELL} pointer-events-none`}
          aria-hidden
        >
          <div className="flex items-center gap-1.5">
            {/* 来源图标位：24px 圆角方块（含 1px 描边，border-box） */}
            <Skeleton className="h-6 w-6 flex-none rounded-[7px]" />
            {/* 来源徽章：10px × 1.5 + py-px 2 + 上下描边 2 = 19px */}
            <Skeleton className="h-[19px] w-12 flex-none rounded-[4px]" />
            {/* 时间：11px × 1.5 = 16.5 */}
            <Skeleton className="ml-auto h-[1.5em] w-10 flex-none text-[11px]" />
          </div>
          {/* 主题两行（真卡 min-h-[2.7em]） */}
          {/* 两行主题：与真卡的 `min-h-[2.7em]`（= 2 × leading-[1.35]）严格等高 */}
          <div className="min-h-[2.7em] text-[13px]">
            <Skeleton className="h-[1.35em] w-[86%]" />
            <Skeleton className="h-[1.35em] w-[54%]" />
          </div>
          {/* 发件人：11px × 1.5 */}
          <Skeleton className="h-[1.5em] w-[64%] text-[11px]" />
          {/* 附件胶囊：10px × 1.5 + py-px 2 = 17 */}
          <span className="mt-auto flex pt-0.5">
            <Skeleton className="h-[17px] w-9 rounded-[4px]" />
          </span>
        </div>
      ))}
    </>
  )
}
