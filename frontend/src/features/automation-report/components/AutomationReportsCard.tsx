import { useQuery, useQueryClient } from '@tanstack/react-query'
import { parseISO } from 'date-fns'
import { ChevronRight } from 'lucide-react'
import { useNavigate } from 'react-router'

import { CardHead } from '@/components/shared/CardHead'
import {
  ContextMenu,
  ContextMenuContent,
  ContextMenuItem,
  ContextMenuTrigger,
} from '@/components/ui/context-menu'
import { PANEL } from '@/components/shared/panel-styles'
import { useToday } from '@/hooks/use-today'
import { todayKey } from '@/lib/date'
import { cn } from '@/lib/utils'
import {
  AUTOMATION_REPORTS_KEY,
  ackAllAutomationReports,
  deleteAutomationReport,
  ackAutomationReport,
  fetchAutomationReports,
  type AutomationReport,
  type AutomationReportLevel,
} from '../api'

/** 最多显示几行。首页第 4 块内容，超过就只报数，不允许它把侧栏撑长 */
const MAX_ROWS = 3

/** 调门 → 行首圆点配色：info 灰 / attention 琥珀 / error 红 */
const LEVEL_DOT: Record<AutomationReportLevel, string> = {
  info: 'bg-muted-foreground/40',
  attention: 'bg-status-yellow',
  error: 'bg-status-red',
}

/** 后端将来新增档位时别让圆点凭空消失，按 info 画（故入参按 string 收） */
function levelDot(level: string): string {
  return LEVEL_DOT[level as AutomationReportLevel] ?? LEVEL_DOT.info
}

/**
 * 汇报日期 → 「今天 / 昨天 / 11月28日」。
 *
 * 不用 `@/lib/format` 的 friendlyTime：它的口径是「今天 09:30」，而 report_date 是**日期**
 * （无时刻，parseISO 得本地零点），拼出来是「今天 00:00」，看着像凌晨跑的。
 * 这里只到天；今天/昨天的判定与首页其余部分同源（`@/lib/date` 的 dateKey 口径）。
 */
function reportDayLabel(reportDate: string, today: Date): string {
  const yesterday = new Date(today)
  yesterday.setDate(today.getDate() - 1)
  if (reportDate === todayKey(today)) return '今天'
  if (reportDate === todayKey(yesterday)) return '昨天'
  const d = parseISO(reportDate)
  return Number.isNaN(d.getTime()) ? reportDate : `${d.getMonth() + 1}月${d.getDate()}日`
}

/**
 * 首页「机器人」卡：所有自动化机器人当天的结果（这是首页第 4 块内容，**刻意极小**）。
 *
 * ## 没有汇报就整块不渲染
 * 没装机器人、今天都没报、正在载入、接口失败 —— 四种情况一律返回 `null`。
 * 首页不给附属模块留空态占位，也不为它弹错（红条会让人以为整页故障）；
 * 有数据才出现，这是「一行一台机器人」不被噪声淹没的前提。
 *
 * ## 一行 = 一条汇报
 * 后端口径是「一天一台机器一条」，所以行 = 汇报：`机器人 · 日期` + 一句话结论。
 * 点行先发已读回执（**不 await、失败静默**），再按 `items[0].href` 跳转——
 * 没有 href 的行点了只会被标已读，不跳页。
 */
export function AutomationReportsCard() {
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const today = useToday()
  const { data, isLoading, isError } = useQuery({
    queryKey: AUTOMATION_REPORTS_KEY,
    queryFn: () => fetchAutomationReports(),
    staleTime: 60_000,
  })

  const reports = data?.items ?? []
  const unread = data?.unread ?? 0
  if (isLoading || isError || reports.length === 0) return null

  const rows = reports.slice(0, MAX_ROWS)
  const rest = reports.length - rows.length

  const openRow = (r: AutomationReport) => {
    // 回执故意不 await：它只是顺带记一笔，慢或失败都不该把跳转拖住
    void ackAutomationReport(r.id).catch(() => {})
    const href = r.items[0]?.href
    if (href) void navigate(href)
  }

  /**
   * 右键删除一条汇报。
   *
   * 为什么不做二次确认：汇报不是业务数据——它是「今天这台机器跑成什么样」的滚动结论，
   * 删掉之后下一次运行会原样重写出来，代价上限是「等下一轮」。为一次可逆的小操作
   * 弹一个确认框，比误删本身更烦人。
   */
  const deleteRow = (r: AutomationReport) => {
    void deleteAutomationReport(r.id)
      .then(() => queryClient.invalidateQueries({ queryKey: AUTOMATION_REPORTS_KEY }))
      .catch(() => {})
  }

  const ackAll = () => {
    void ackAllAutomationReports()
      // 已读态与未读数都在服务端，重取一次让符号与数字一起变
      .then(() => queryClient.invalidateQueries({ queryKey: AUTOMATION_REPORTS_KEY }))
      .catch(() => {})
  }

  return (
    <section className={`${PANEL} overflow-hidden`}>
      <CardHead
        title="机器人"
        count={unread > 0 ? `${unread} 条未读` : ''}
        action={
          unread > 0 ? (
            <button
              type="button"
              onClick={ackAll}
              className="cursor-pointer text-[11px] text-muted-foreground underline underline-offset-3 transition-colors hover:text-foreground"
            >
              全部已读
            </button>
          ) : undefined
        }
      />
      <div className="px-2.5 pt-1.5 pb-2">
        {rows.map((r) => (
          <ContextMenu key={r.id}>
            <ContextMenuTrigger asChild>
              <button
                type="button"
            // 行内是两个文本片段（机器名/日期 + 结论），读屏拼成一句才有意义
            aria-label={`${r.source_label} ${r.title}`}
            title={r.title}
            onClick={() => openRow(r)}
            className="flex w-full items-center gap-[9px] rounded-[10px] px-2 py-[9px] text-left transition-colors hover:bg-secondary/50"
          >
            <span aria-hidden className={cn('h-[6px] w-[6px] flex-none rounded-full', levelDot(r.level))} />
            <span
              className={cn(
                'min-w-0 flex-1 truncate text-[12.5px] leading-[1.4]',
                r.is_unread ? 'font-medium text-foreground' : 'text-secondary-foreground',
              )}
            >
              <b className="font-semibold">
                {r.source_label} · {reportDayLabel(r.report_date, today)}
              </b>{' '}
              <span className={r.is_unread ? undefined : 'text-muted-foreground'}>{r.title}</span>
            </span>
            {/* 未读标记：行尾小蓝点。与行首的调门圆点分工不同（那是严重度，这是未读），
                也不取红色——红色已被 error 档占住，两个红点会分不清哪个是出事 */}
            {r.is_unread && <span aria-hidden className="h-[5px] w-[5px] flex-none rounded-full bg-status-blue" />}
            {/* 箭头 =「点进去有下一层」。只有真带 href 时才画：没目标却画箭头，
                就是在承诺一个不存在的跳转（用户实测反馈「点不开呀」）。 */}
            {r.items[0]?.href ? (
              <ChevronRight aria-hidden className="h-3.5 w-3.5 flex-none text-muted-foreground" />
            ) : null}
              </button>
            </ContextMenuTrigger>
            {/* 右键才有：删除是低频的整理动作，不该占行内空间 */}
            <ContextMenuContent>
              <ContextMenuItem onSelect={() => deleteRow(r)}>删除这条汇报</ContextMenuItem>
            </ContextMenuContent>
          </ContextMenu>
        ))}
      </div>
      {rest > 0 && (
        <div className="border-t border-border px-3.5 pt-[9px] pb-[10px] text-[11px] text-muted-foreground">
          还有 {rest} 条
        </div>
      )}
    </section>
  )
}
