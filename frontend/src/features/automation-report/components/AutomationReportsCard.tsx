import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ChevronRight } from 'lucide-react'
import { useState } from 'react'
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
import { cn } from '@/lib/utils'
import {
  AUTOMATION_REPORTS_KEY,
  ackAllAutomationReports,
  ackAutomationReport,
  fetchAutomationReports,
  type AutomationReport,
} from '../api'
import { levelDot, reportDayLabel } from '../report-display'
import { AutomationReportDrawer } from './AutomationReportDrawer'
import { AutomationReportHistory } from './AutomationReportHistory'

/** 最多显示几行。首页第 4 块内容，超过就只报数，不允许它把侧栏撑长 */
const MAX_ROWS = 3

/**
 * 这条汇报里有没有「材料清单」——有就开抽屉（一行根本列不下几份材料）。
 *
 * 两种都算：`download`（材料预处理那条路，带单段下载直链）与 `material`
 * （邮箱回传件那条路，文件已经在卷宗里，只列名字与落位）。
 */
function hasMaterialItems(report: AutomationReport): boolean {
  return report.items.some((item) => item.kind === 'download' || item.kind === 'material')
}

/**
 * 点这一行是开抽屉还是直接跳页。
 *
 * 两个条件任一成立开抽屉：
 * - 带材料清单条目（见 `hasMaterialItems`）；
 * - **条目多于一条**：首页那一行只落得进 `items[0]`，第 2..N 条在卡片上完全不可达。
 *   回传件汇报就是这种（它写的 items 不带 `kind`，只有抽屉能把每一条都列出来）。
 *
 * 单条仍然直接跳 `items[0].href`——那是旧行为，也是绝大多数汇报的形状。
 */
function opensDrawer(report: AutomationReport): boolean {
  return hasMaterialItems(report) || report.items.length > 1
}

/**
 * 首页「机器人」卡：所有自动化机器人当天的结果（这是首页第 4 块内容，**刻意极小**）。
 *
 * ## 常驻，不再「没汇报就消失」（2026-12 改）
 * 这张卡原先在「没汇报 / 载入中 / 接口失败」时整块返回 `null`。后果是**入口也跟着没了**：
 * 某天四台机器都没跑，律师连「历史」都点不开，想翻上周的汇报只能等有机器跑一次。
 * 现在卡片常驻，三种无数据状态各给一行小字（载入中 / 读取失败 / 最近 7 天没有汇报），
 * 仍然不弹错条：红条会让人以为整页故障。
 *
 * 与首页其它常驻卡（「待认领」「收件箱」）口径一致：**卡是入口，不该被数据量决定存不存在**。
 * 代价只是一行灰字，收益是任何时候都能进历史。
 *
 * ## 一行 = 一条汇报
 * 后端口径是「一天一台机器一条」，所以行 = 汇报：`机器人 · 日期` + 一句话结论。
 * 点行先发已读回执（**不 await、失败静默**），然后：
 * - 这条汇报带**材料清单条目**（可下载文件 / 已落位的材料）→ 开详情抽屉；
 * - 或者**条目多于一条** → 也开详情抽屉（见 `opensDrawer`）；
 * - 否则按 `items[0].href` 跳转（老行为）；没有 href 的行点了只会被标已读。
 *
 * 为什么拆分的汇报不直接跳页：律师拿到汇报的第一需求是「把文件存下来」，
 * 抽屉里一行一份、点了就下载；要逐份核对再走抽屉里的「打开拆分结果」。
 * 多条汇报同理：卡片一行装不下第 2 条起的内容，不给抽屉就等于把它们藏起来。
 */
export function AutomationReportsCard() {
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const today = useToday()
  /** 当前展开详情的汇报（null = 抽屉关着） */
  const [detail, setDetail] = useState<AutomationReport | null>(null)
  /** 历史弹层（最近 30 天） */
  const [historyOpen, setHistoryOpen] = useState(false)
  const { data, isLoading, isError } = useQuery({
    queryKey: AUTOMATION_REPORTS_KEY,
    queryFn: () => fetchAutomationReports(),
    staleTime: 60_000,
  })

  const reports = data?.items ?? []
  const unread = data?.unread ?? 0

  const rows = reports.slice(0, MAX_ROWS)
  const rest = reports.length - rows.length

  const openRow = (r: AutomationReport) => {
    // 回执故意不 await：它只是顺带记一笔，慢或失败都不该把跳转拖住
    void ackAutomationReport(r.id).catch(() => {})
    if (opensDrawer(r)) {
      setDetail(r)
      return
    }
    const href = r.items[0]?.href
    if (href) void navigate(href)
  }

  /** 抽屉里的站内路由条目：先关抽屉再跳，否则回来时抽屉还盖着 */
  const openPageFromDrawer = (href: string) => {
    setDetail(null)
    void navigate(href)
  }

  /**
   * 右键「已阅」：把这一条标为已读（不靠点行，也不会顺手跳走）。
   *
   * **为什么不再提供右键删除**：汇报是「这台机器今天跑成什么样」的记录，删掉不是
   * 处理完，只是把它藏起来——下次运行还会原样再写出来，而律师真正想做的是
   * 「这条我看过了」。已阅后行变灰并划一道删除线（见行样式），一眼能区分处理过的
   * 与待看的；删除接口仍留在后端（排查/管理用），但不再是首页的手势。
   */
  const ackRow = (r: AutomationReport) => {
    void ackAutomationReport(r.id)
      .then(() => queryClient.invalidateQueries({ queryKey: AUTOMATION_REPORTS_KEY }))
      .catch(() => {})
  }

  const ackAll = () => {
    void ackAllAutomationReports()
      // 已读态与未读数都在服务端，重取一次让符号与数字一起变
      .then(() => queryClient.invalidateQueries({ queryKey: AUTOMATION_REPORTS_KEY }))
      .catch(() => {})
  }

  /** 历史里点一条带材料清单的汇报：关弹层、开详情抽屉（与卡行的行为一致） */
  const openDetailFromHistory = (r: AutomationReport) => {
    void ackAutomationReport(r.id).catch(() => {})
    setHistoryOpen(false)
    setDetail(r)
  }

  return (
    <section className={`${PANEL} overflow-hidden`}>
      <CardHead
        title="机器人"
        count={unread > 0 ? `${unread} 条未读` : ''}
        action={
          <span className="flex items-center gap-3">
            {/* 历史入口常驻：卡只画 3 行，"上周三那台机器报了什么"得能点进去看 */}
            <button
              type="button"
              onClick={() => setHistoryOpen(true)}
              className="cursor-pointer text-[11px] text-muted-foreground underline underline-offset-3 transition-colors hover:text-foreground"
            >
              历史
            </button>
            {unread > 0 && (
              <button
                type="button"
                onClick={ackAll}
                className="cursor-pointer text-[11px] text-muted-foreground underline underline-offset-3 transition-colors hover:text-foreground"
              >
                全部已读
              </button>
            )}
          </span>
        }
      />
      {isLoading && (
        <div className="px-3.5 pt-1 pb-2.5 text-[11px] text-muted-foreground">正在读取…</div>
      )}
      {!isLoading && isError && (
        <div className="px-3.5 pt-1 pb-2.5 text-[11px] text-muted-foreground">汇报读取失败，稍后再试</div>
      )}
      {!isLoading && !isError && reports.length === 0 && (
        <div className="px-3.5 pt-1 pb-2.5 text-[11px] text-muted-foreground">最近 7 天没有机器人汇报</div>
      )}
      <div className={cn('px-2.5 pt-1.5 pb-2', reports.length === 0 && 'hidden')}>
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
            {/* 已阅 = 变灰 + 删除线：未读的重（深色加粗），已阅的一眼就能扫过去。
                这里的删除线不是「删掉了」，而是「这条我看过了」——所以不点删除
                而点已阅（见 ackRow 的注释）。 */}
            <span
              className={cn(
                'min-w-0 flex-1 truncate text-[12.5px] leading-[1.4]',
                r.is_unread ? 'font-medium text-foreground' : 'text-muted-foreground/70 line-through',
              )}
            >
              <b className="font-semibold">
                {r.source_label} · {reportDayLabel(r.report_date, today)}
              </b>{' '}
              <span>{r.title}</span>
            </span>
            {/* 未读标记：行尾小蓝点。与行首的调门圆点分工不同（那是严重度，这是未读），
                也不取红色——红色已被 error 档占住，两个红点会分不清哪个是出事 */}
            {r.is_unread && <span aria-hidden className="h-[5px] w-[5px] flex-none rounded-full bg-status-blue" />}
            {/* 箭头 =「点进去有下一层」。只有真带目标时才画（路由条目或抽屉）：
                没目标却画箭头，就是在承诺一个不存在的跳转（用户实测反馈「点不开呀」）。 */}
            {r.items[0]?.href || opensDrawer(r) ? (
              <ChevronRight aria-hidden className="h-3.5 w-3.5 flex-none text-muted-foreground" />
            ) : null}
              </button>
            </ContextMenuTrigger>
            {/* 右键才有：已阅是低频动作（平时点行就顺手标了），不该占行内空间 */}
            <ContextMenuContent>
              <ContextMenuItem onSelect={() => ackRow(r)}>
                {r.is_unread ? '标为已阅' : '已阅'}
              </ContextMenuItem>
            </ContextMenuContent>
          </ContextMenu>
        ))}
      </div>
      {rest > 0 && (
        <button
          type="button"
          onClick={() => setHistoryOpen(true)}
          className="block w-full cursor-pointer border-t border-border px-3.5 pt-[9px] pb-[10px] text-left text-[11px] text-muted-foreground transition-colors hover:text-foreground"
        >
          还有 {rest} 条 · 查看全部 →
        </button>
      )}
      <AutomationReportDrawer report={detail} onClose={() => setDetail(null)} onOpenPage={openPageFromDrawer} />
      {historyOpen && (
        <AutomationReportHistory
          onClose={() => setHistoryOpen(false)}
          onOpen={(href) => {
            setHistoryOpen(false)
            void navigate(href)
          }}
          onOpenDetail={openDetailFromHistory}
        />
      )}
    </section>
  )
}
