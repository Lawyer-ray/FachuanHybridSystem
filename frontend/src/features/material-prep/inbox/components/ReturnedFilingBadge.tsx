import { cn } from '@/lib/utils'
import type { ReturnedBadge } from '../types'

/**
 * 回传件归位状态徽标（收件箱行 / 卡片共用一份，别各写一套配色）。
 *
 * 颜色走仓库已有的 `status-green` / `status-yellow` 令牌（分别就是 emerald / amber
 * 那一档的浅底 + 主色），**不写死 `bg-emerald-50`**：暗色模式下
 * `--status-green-bg` 会换成深底，写死浅底会在深色界面里变成一块刺眼的亮斑。
 *
 * 尺寸（`h-[18px]` / `text-micro` / `px-1.5`）比「已转」那种 15px 行高的小胶囊
 * 略大一号：它承载的是案件名，而「已转」只是个无名词。
 */
const TONE_CLASS: Record<ReturnedBadge['tone'], string> = {
  done: 'bg-status-green-bg text-status-green-fg',
  wait: 'bg-status-yellow-bg text-status-yellow-fg',
}

export function ReturnedFilingBadge({ badge }: { badge: ReturnedBadge }) {
  return (
    <span
      className={cn(
        'inline-flex h-[18px] flex-none items-center rounded px-1.5 text-micro leading-none font-medium',
        TONE_CLASS[badge.tone],
      )}
    >
      {badge.text}
    </span>
  )
}
