import { useQuery } from '@tanstack/react-query'
import { Loader2 } from 'lucide-react'

import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { useToday } from '@/hooks/use-today'
import { cn } from '@/lib/utils'
import { AUTOMATION_REPORTS_KEY, fetchAutomationReports, type AutomationReport } from '../api'
import { levelDot, reportDayLabel } from '../report-display'

/**
 * 机器人汇报的**历史**列表（最近 30 天，按天分组）。
 *
 * ## 为什么首页卡只有 3 行、明细放这里
 * 首页那张卡是「今天有哪几台机器干了什么」，它必须小；但「上周三那台机器到底报了什么」
 * 也是真需求——此前后端一直在返回 7 天数据，卡片却只画 3 行、剩下的只写一句
 * 「还有 N 条」（还是不可点的死字），等于历史看得见数字、点不进去。
 *
 * ## 为什么要单独发一次请求（days=30）而不是复用卡片的 7 天
 * 卡片的窗口决定「未读条数」的口径，改它会影响首页那个小红点；历史是另一件事，
 * 拉宽到后端上限（`MAX_WINDOW_DAYS = 30`）即可，互不干扰。日期越界由后端夹紧。
 *
 * 行与首页卡共用同一套展示口径（`levelDot` / `reportDayLabel`）：同一条汇报在两处
 * 长得不一样，是这类列表最容易被投诉的点。
 */
export function AutomationReportHistory({
  onClose,
  onOpen,
  onOpenDetail,
}: {
  onClose: () => void
  /** 普通条目（站内路由）：先关弹层再跳 */
  onOpen: (href: string) => void
  /** 带材料清单的条目：交给首页卡的详情抽屉 */
  onOpenDetail: (report: AutomationReport) => void
}) {
  const today = useToday()
  const { data, isLoading, isError } = useQuery({
    // 独立 key：与首页卡的 7 天窗口分开缓存，互不覆盖
    queryKey: [...AUTOMATION_REPORTS_KEY, 'history'],
    queryFn: () => fetchAutomationReports(30),
    staleTime: 60_000,
  })

  const reports = data?.items ?? []
  /** 按 report_date 分组的顺序即后端给的顺序（已按日期倒序），不重排 */
  const groups: Array<{ date: string; rows: AutomationReport[] }> = []
  for (const r of reports) {
    const last = groups.at(-1)
    if (last && last.date === r.report_date) last.rows.push(r)
    else groups.push({ date: r.report_date, rows: [r] })
  }

  return (
    <Dialog open onOpenChange={(v) => !v && onClose()}>
      <DialogContent className="max-h-[calc(var(--app-vh)*85)] max-w-[620px] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>机器人汇报 · 最近 30 天</DialogTitle>
          {/* 一行就够：「按天倒序」看分组标题就知道，「只看自己」是唯一需要写明的事。
              弹层里再堆一段解释，是让人先读文案才能看数据。 */}
          <DialogDescription>仅自己可见</DialogDescription>
        </DialogHeader>

        {isLoading && (
          <div className="flex items-center gap-2 py-6 text-small text-muted-foreground">
            <Loader2 className="size-3.5 animate-spin" /> 正在读取…
          </div>
        )}
        {isError && <div className="py-6 text-small text-muted-foreground">历史读取失败，稍后再试</div>}
        {!isLoading && !isError && reports.length === 0 && (
          <div className="py-6 text-small text-muted-foreground">最近 30 天没有机器人汇报</div>
        )}

        {groups.map((g) => (
          <div key={g.date} className="mb-3 last:mb-0">
            {/* 分组标题只给「今天 / 昨天 / 11月28日」：跨年时只到月日会歧义，
                但汇报窗口只有 30 天，跨年最多跨一次，不值得再叠一层年份 */}
            <div className="mb-1 px-1 text-meta font-[650] tracking-[0.06em] text-muted-foreground/80">
              {reportDayLabel(g.date, today)}
            </div>
            <div className="overflow-hidden rounded-card border border-border-light">
              {g.rows.map((r) => (
                <button
                  key={r.id}
                  type="button"
                  onClick={() => {
                    const href = r.items[0]?.href
                    const hasMaterials = r.items.some((i) => i.kind === 'download' || i.kind === 'material')
                    // 与首页卡的 opensDrawer 同口径：条目多于一条时列表只装得下 items[0]，
                    // 第 2 条起只能靠抽屉可达（无 href 的纯待办行也需要抽屉才点得动）
                    if (hasMaterials || r.items.length > 1) {
                      onOpenDetail(r)
                      return
                    }
                    if (href) onOpen(href)
                  }}
                  title={r.title}
                  className="flex w-full items-center gap-[9px] border-b border-border-light px-2.5 py-[9px] text-left transition-colors last:border-b-0 hover:bg-secondary/50"
                >
                  <span aria-hidden className={cn('h-[6px] w-[6px] flex-none rounded-full', levelDot(r.level))} />
                  {/* 与首页卡同一个口径：已阅 = 变灰 + 删除线（两处长得不一样是这类列表最容易被投诉的点） */}
                  <span
                    className={cn(
                      'min-w-0 flex-1 truncate text-small',
                      r.is_unread ? 'font-medium text-foreground' : 'text-muted-foreground/70 line-through',
                    )}
                  >
                    <b className="font-semibold">{r.source_label}</b> <span>{r.title}</span>
                  </span>
                  {r.run_count > 1 && (
                    <span className="flex-none text-micro text-muted-foreground tabular-nums">×{r.run_count}</span>
                  )}
                  {r.is_unread && <span aria-hidden className="h-[5px] w-[5px] flex-none rounded-full bg-status-blue" />}
                </button>
              ))}
            </div>
          </div>
        ))}
      </DialogContent>
    </Dialog>
  )
}
