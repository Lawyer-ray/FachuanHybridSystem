/**
 * 常年顾问 · 服务期与工作量卡
 *
 * 常法卖的是「这一年随时找我」，所以这一页最该回答的是两个问题：
 * **服务期还剩多久**、**每个月实际忙不忙**。两样都画成条/柱，律师扫一眼就知道
 * 该不该去谈续签。
 *
 * ═══ 数据来源 ═══
 * 服务期 = 合同 `start_date` / `end_date`；逐月柱 = 合同文件夹里事项目录的日期。
 * 原来这里画的是「月度工时 + 20h/月配额」，那两样后端没有数据源（既没有工时
 * 台账，也没有配额字段），已整体下线；工时恢复成「事项数」——它是真的。
 *
 * 合同没填到期日时**不画进度条**，直接说「未设置到期日」：一个假的服务期
 * 比没有服务期更误导。
 */

import { CalendarClock, ListChecks } from 'lucide-react'

import { cn } from '@/lib/utils'

import { Card } from '../../ui'
import type { MonthBar, TermProgress } from './advisor-domain'

export function AdvisorTermCard({
  term,
  from,
  to,
  bars,
  totalItems,
  inferredEnd = false,
  topBarShown = false,
}: {
  /** null = 合同没有可用的起止日 */
  term: TermProgress | null
  from: string
  to: string
  bars: MonthBar[]
  totalItems: number
  /** 到期日是从合同名称推断来的（字段空着）——必须在界面上说清楚 */
  inferredEnd?: boolean
  /** 页顶周期轴是否已经画了这条服务期（`canDrawTermBar` 判的）。true 时本卡不再画第二条 */
  topBarShown?: boolean
}) {
  const tone = !term ? 'neutral' : term.expired ? 'red' : term.remainDays < 90 ? 'yellow' : 'green'
  const peak = bars.reduce((m, b) => (b.count > m ? b.count : m), 0)
  const peakMonths = bars.filter((b) => peak > 0 && b.count === peak).map((b) => b.label)
  const activeMonths = bars.filter((b) => b.count > 0).length

  return (
    <Card className="px-[18px] py-[15px]">
      <div className="flex flex-wrap items-baseline gap-2">
        <h3 className="text-body font-[620]">服务期与工作量</h3>
        <span className="text-meta text-muted-foreground">服务期进度 · 逐月事项数</span>
        <span
          className={cn(
            'ml-auto text-small font-[650] tabular-nums',
            tone === 'red'
              ? 'text-status-red-fg'
              : tone === 'yellow'
                ? 'text-status-yellow-fg'
                : tone === 'green'
                  ? 'text-status-green-fg'
                  : 'text-muted-foreground',
          )}
        >
          {!term
            ? '未设置到期日'
            : term.expired
              ? '服务期已届满'
              : `剩 ${term.remainDays} 天 / ${term.contractDays} 天`}
        </span>
      </div>

      {/* ① 服务期进度 */}
      <div className="mt-3">
        <div className="mb-1 flex flex-wrap items-baseline gap-x-2 gap-y-1 text-meta">
          <CalendarClock className="size-3 flex-none text-muted-foreground" />
          <span className="font-medium">年度服务期</span>
          {term ? (
            <span className="tabular-nums text-muted-foreground">
              已用 {term.usedDays} 天 / 共 {term.contractDays} 天
            </span>
          ) : (
            <span className="text-muted-foreground">合同未填起止日，无法计算进度</span>
          )}
          <span className="ml-auto flex flex-wrap items-baseline gap-1 tabular-nums text-muted-foreground max-[680px]:ml-0">
            {from || '—'} → {to || '—'}
            {inferredEnd ? (
              <span
                className="rounded-tag border border-status-yellow/50 bg-status-yellow-bg px-1 text-micro font-semibold text-status-yellow-fg"
                title="合同的「到期日期」字段是空的，这里用的是合同名称里写的区间。请到「编辑项目」里补上正式到期日。"
              >
                名称推断
              </span>
            ) : null}
          </span>
        </div>

        {term ? (
          /* 进度条只在**页顶那条周期轴画不出来的时候**才补一条。
             页顶 `NonLitTermBar` 要求合同起止日齐全，缺一个就整条不渲染；而这里能靠
             合同名里的区间兜底（并挂「名称推断」标签）。两条从不同时出现——
             同一个事实画两遍，读者会先去找它俩的差别（高度还差 1px：8 / 9）。
             页顶已经在画时，这一行只保留上面的文字读数，不再重复一条横条。 */
          topBarShown ? null : (
            <>
              <div
                className="relative h-[9px] overflow-hidden rounded-full bg-secondary"
                role="img"
                aria-label={`年度服务期已用 ${term.usedDays} 天，共 ${term.contractDays} 天`}
              >
                <div
                  className="h-full rounded-full bg-foreground/70 transition-[width] duration-500"
                  style={{ width: `${term.pct}%` }}
                />
                {/* 今天：与 TermBar 同口径的红竖线 */}
                <span className="absolute inset-y-0 w-[2px] bg-status-red" style={{ left: `calc(${term.pct}% - 1px)` }} />
              </div>
              <div className="mt-1 flex justify-between text-micro tabular-nums text-muted-foreground">
                <span>{term.pct}%</span>
                <span>{term.expired ? '服务期已结束' : `剩 ${term.remainDays} 天`}</span>
              </div>
            </>
          )
        ) : (
          <div className="rounded-card border border-dashed border-border-light bg-secondary/20 px-3 py-2 text-micro text-muted-foreground">
            填上合同的起始日与到期日后，这里会显示服务期进度与续签窗口。
          </div>
        )}
      </div>

      {/* ② 逐月事项数 */}
      <div className="mt-3">
        <div className="mb-1 flex flex-wrap items-baseline gap-2 text-meta">
          <ListChecks className="size-3 flex-none text-muted-foreground" />
          <span className="font-medium">逐月事项数</span>
          <span className="text-muted-foreground">
            {totalItems === 0
              ? '合同文件夹里还没有事项'
              : `共 ${totalItems} 项 · 分布在 ${activeMonths} 个月${peak > 0 ? ` · 峰值 ${peak} 项（${peakMonths.join('、')}）` : ''}`}
          </span>
        </div>

        {bars.length > 0 ? (
          <div className="mt-1.5">
            {/* 柱状图**不套框**：原来外面是 `rounded-card border bg-background`，在白卡里
                又开一个近白面。参考 new-litigation-visualization 的 `render_bar`
                （`charts.py:178-215`）：图只有一条基线、没有外框、没有竖轴；
                非重音柱全部同一个中灰，只有"那根要被看见的柱"上重音——一图一处重音。 */}
            <div className="flex h-[76px] items-end gap-[3px] border-b border-border">
              {bars.map((b) => {
                const isPeak = peak > 0 && b.count === peak
                return (
                  <div key={b.month} className="relative flex h-full min-w-0 flex-1 flex-col justify-end">
                    {/* 峰值柱上方标数值：一张图只标这一处，其余靠基线读高度 */}
                    {isPeak && (
                      <span className="mb-[1px] text-center text-micro leading-none font-[650] text-secondary-foreground tabular-nums">
                        {b.count}
                      </span>
                    )}
                    <div
                      className={cn(
                        'w-full rounded-t-tag transition-[height] duration-500',
                        isPeak ? 'bg-secondary-foreground' : b.count > 0 ? 'bg-secondary-foreground/25' : 'bg-border',
                      )}
                      style={{ height: b.count > 0 ? `${b.ratio * 100}%` : '2px' }}
                      title={`${b.label} · ${b.count} 项`}
                    />
                  </div>
                )
              })}
            </div>
            {/* 月份标签挪到基线之下、单独一行：原来挤在 92px 里、只有 8.5px，
                低于参考项目的 11px 字号地板（`charts.py:23` FLOOR），实测读不出来 */}
            <div className="mt-1 flex gap-[3px]">
              {bars.map((b) => (
                <span
                  key={b.month}
                  className={cn(
                    'min-w-0 flex-1 text-center text-micro tabular-nums',
                    peak > 0 && b.count === peak ? 'font-[650] text-secondary-foreground' : 'text-muted-foreground',
                  )}
                >
                  {b.month.slice(5)}
                </span>
              ))}
            </div>
          </div>
        ) : (
          <div className="rounded-card border border-dashed border-border-light bg-secondary/20 px-3 py-4 text-center text-micro text-muted-foreground">
            还没有可统计的事项。把每次服务的目录按 <code className="mx-1">2026.11.12-事项名</code>
            建在合同文件夹的 <code className="mx-1">2-办案/</code> 下，这里会自动出现。
          </div>
        )}
      </div>
    </Card>
  )
}
