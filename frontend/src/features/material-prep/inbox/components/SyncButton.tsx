import { ChevronDown, Loader2, RefreshCw } from 'lucide-react'

import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { cn } from '@/lib/utils'
import { SYNC_WINDOW_OPTIONS } from '../api'
import type { SyncWindowDays } from '../api'
import { inboxSourceLabel } from '../constants'
import type { SyncResult } from '../hooks/use-sync-sources'
import type { InboxSourceFilter } from '../types'

/**
 * 收件箱同步按钮 —— 在工具栏右端那一组（搜索框右侧），作用于**当前选中的档位**。
 *
 * ## 为什么带一个时间范围下拉
 *
 * 手动同步的预期是「点一下就看到最近的新消息」。此前无论点多少次，后端都按来源
 * 的 `sync_since` 走（实测某邮箱半年 290 封全拉，其中只有 2 封是关心的到账通知），
 * 又慢又污染收件箱。现在：
 *
 * - **主按钮**：按默认窗口（3 天）同步，一键完成，覆盖绝大多数场景；
 * - **下拉**：需要时切到 1 天（只看当天）。
 *
 * 30/90 天档位已按用户要求去掉：通知是时效件，放宽窗口只会灌入大量无关注销邮件。
 *
 * 后台定时任务不受此限制（首次建源仍会按 sync_since 完整回填）。
 *
 * ## 只显示图标，但可访问名仍带档位
 *
 * 以前按钮写「同步一张网」/「同步邮箱」，因为「选着邮箱却点了同步全部」这类歧义
 * 会变成投诉。现在这个信息已经由**左边的来源菜单标题**表达了（菜单写着「邮箱」），
 * 按钮再写一遍就是同一事实两处编码，也是工具栏变拥挤的主要来源——于是收成图标。
 *
 * 信息一点没丢，只是换了通道：`aria-label` 带完整档位（「同步邮箱」），`title`
 * 多给一个“最近几天”的窗口说明。看得见的人从菜单标题知道作用域，读屏的人从
 * 可访问名知道，两边都不需要按钮上的那截文字。
 *
 * 已知取舍：窄屏（<680px）工具栏右组会单独占一行，那时它和来源菜单不在同一行。
 * 试过在窄屏补回「同步邮箱」文字，结果必须用 `hidden max-[680px]:inline` 把它藏起来
 * 才能在宽屏保持纯图标——依赖媒体查询的隐藏文案在 jsdom 里既测不出也看不出，
 * 等于用一个不可验证的 hack 换一丁点移动端提示。这里选择诚实：保持纯图标，
 * 窄屏靠上面那行菜单标题（相邻一行）提供作用域。
 */
export function SyncButton({ source, sync }: { source: InboxSourceFilter; sync: SyncResult }) {
  const syncing = sync.state === 'syncing'
  // 档位名只有 `inboxSourceLabel` 一个真相（来源菜单标题也用它）；`spec` 只管「能不能同步」
  const name = inboxSourceLabel(source)

  // 只有 `INBOX_SYNC_SPEC[source].target === null` 才会走到这里（短信没有「拉取」语义），
  // 判定在 useSyncSources 里做（`enabled = spec.target !== null`），本组件只认 `enabled`。
  // 法院短信已不进来源菜单，所以这条分支现在在 UI 上不可达（也没有 `?source=` 深链接能把它打开）；
  // 保留是因为它是「不可同步」的唯一降级出口，删了只剩一个约定：下一个人把某个档位的
  // target 设成 null 时，会得到一个可点却什么都不做的按钮。有组件级用例对着它。
  if (!sync.enabled) {
    return (
      <button
        type="button"
        disabled
        aria-label={sync.disabledReason ?? `同步${name}`}
        title={sync.disabledReason}
        className="flex h-[28px] w-[28px] flex-none cursor-not-allowed items-center justify-center rounded-ctl border border-dashed border-border bg-secondary/40 text-muted-foreground pointer-coarse:h-11 pointer-coarse:w-11"
      >
        <RefreshCw className="h-3.5 w-3.5 flex-none opacity-40" aria-hidden />
      </button>
    )
  }

  return (
    <div className="flex flex-none items-stretch">
      <button
        type="button"
        onClick={() => sync.run()}
        disabled={syncing}
        // 可访问名必须带档位：图标本身说不出同步范围，而「点击前要知道范围」这个要求
        // 没有因为按钮变窄而取消。也是 `getByRole('button', { name: /同步邮箱/ })` 的锚点。
        // syncing 时按钮同时被 disabled，会退出 tab 序——可访问名的变化没人会念到，
        // 所以补 `aria-busy` 让读屏在轮询时也能报「忙」；名字里也不丢档位。
        aria-label={syncing ? `同步中：${name}` : `同步${name}`}
        aria-busy={syncing}
        title={syncing ? `正在同步${name}` : `同步${name} · 最近 ${sync.lastWindowDays} 天`}
        className={cn(
          'flex h-[28px] w-[28px] flex-none items-center justify-center rounded-l-ctl border border-r-0 transition-colors pointer-coarse:h-11 pointer-coarse:w-11',
          syncing
            ? 'cursor-wait border-border bg-secondary/40 text-muted-foreground'
            : 'border-input bg-background text-secondary-foreground hover:bg-secondary hover:text-foreground',
        )}
      >
        {syncing ? (
          <Loader2 className="h-3.5 w-3.5 flex-none animate-spin" aria-hidden />
        ) : (
          <RefreshCw className="h-3.5 w-3.5 flex-none" aria-hidden />
        )}
      </button>

      <DropdownMenu>
        <DropdownMenuTrigger
          disabled={syncing}
          aria-label="选择同步时间范围"
          className={cn(
            'flex h-[28px] w-[26px] items-center justify-center rounded-r-ctl border transition-colors pointer-coarse:h-11 pointer-coarse:w-11',
            syncing
              ? 'cursor-not-allowed border-border bg-secondary/40 text-muted-foreground'
              : 'border-input bg-background text-secondary-foreground hover:bg-secondary hover:text-foreground',
          )}
        >
          <ChevronDown className="h-3.5 w-3.5" aria-hidden />
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" className="min-w-[150px]">
          {SYNC_WINDOW_OPTIONS.map((days: SyncWindowDays) => (
            <DropdownMenuItem
              key={days}
              onClick={() => sync.run(days)}
              className="text-small"
            >
              最近 {days} 天
              {days === sync.lastWindowDays && (
                <span className="ml-auto text-micro text-muted-foreground">上次</span>
              )}
            </DropdownMenuItem>
          ))}
        </DropdownMenuContent>
      </DropdownMenu>
    </div>
  )
}
