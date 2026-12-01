import { ChevronRight, Download } from 'lucide-react'
import { useRef, useState } from 'react'
import { toast } from 'sonner'

import { DetailDrawer } from '@/components/shared/DetailDrawer'
import { SMALL_OUTLINE_BTN } from '@/components/shared/button-styles'
import { useToday } from '@/hooks/use-today'
import { downloadUrl } from '@/lib/download'
import { withDownloadTicket } from '@/lib/download-ticket'
import { errMessage } from '@/lib/errors'
import { cn } from '@/lib/utils'
import type { AutomationReport, AutomationReportLink } from '../api'
import { countsSummary, levelDot, reportDayLabel } from '../report-display'

/**
 * 一条汇报的详情抽屉：**这一趟机器人到底产出了什么**，以及怎么把文件拿走。
 *
 * ## 为什么是抽屉而不是跳页
 * 首页卡片一行一台机器人（`AutomationReportsCard`），行内塞不下材料清单；
 * 另开一个「汇报详情页」又得为它加路由、加面包屑，而这条内容只在点开的十几秒里有用。
 * 抽屉是这个仓库里「就地看详情 + 底部动作」的既有范式（`components/shared/DetailDrawer`）。
 *
 * ## 两种条目，两条路
 * - `kind === 'download'`：后端给的是**下载直链的纯路径**，必须先换 60 秒一次性票据
 *   （`withDownloadTicket`）再 `downloadUrl`——JWT 在 localStorage，裸链接必然 401
 *   （安全审计 M-2 那次事故就是这么来的）。
 * - 其余（含没有 `kind` 的老汇报）：站内路由，交给调用方 `navigate`。
 *
 * 下载按钮的状态是**本地**的：票据一次性 + 只活 60 秒，同一时刻只允许一次换票
 * （`inFlight` 用 ref 而不是 state，理由同 `use-segment-downloads`：setState 落到
 * DOM 之前用户还能再点一次，两次点击各换一张票，后一张会让前一次下载 401）。
 */
export function AutomationReportDrawer({
  report,
  onClose,
  onOpenPage,
}: {
  report: AutomationReport | null
  onClose: () => void
  onOpenPage: (href: string) => void
}) {
  const today = useToday()
  const [busyHref, setBusyHref] = useState<string | null>(null)
  const inFlight = useRef(false)

  const download = (href: string) => {
    if (inFlight.current) return
    inFlight.current = true
    setBusyHref(href)
    void (async () => {
      try {
        const signed = await withDownloadTicket(href)
        // `withDownloadTicket` 换票失败时自己吞异常、原样返回 url（设计如此），
        // 所以「没换到票」只能靠比较 URL 判断——放过去就是打开一个只写着 401 的标签页
        if (signed === href) throw new Error('未取到下载票据，登录状态可能已失效，请刷新后重试')
        downloadUrl(signed)
      } catch (error) {
        toast.error(errMessage(error, '下载失败，请稍后重试'))
      } finally {
        inFlight.current = false
        setBusyHref(null)
      }
    })()
  }

  if (report == null) return null
  const summary = countsSummary(report.counts)

  return (
    <DetailDrawer
      open
      onClose={onClose}
      title={`${report.source_label} · ${reportDayLabel(report.report_date, today)}`}
      subtitle={report.title}
      width={480}
    >
      {/* DetailDrawer 的内容区自带滚动与内边距，这里只管排版 */}
      <div className="flex flex-col gap-3">
        <div className="flex items-center gap-2 text-[11.5px] text-muted-foreground">
          <span aria-hidden className={cn('h-[6px] w-[6px] flex-none rounded-full', levelDot(report.level))} />
          <span className="min-w-0 flex-1 truncate">{summary || '这个机器人这一趟没有产出文件'}</span>
          {report.run_count > 1 ? <span className="flex-none">今天跑了 {report.run_count} 次</span> : null}
        </div>

        <ul className="space-y-1">
          {report.items.map((item, index) => (
            <li key={`${item.kind ?? 'page'}-${item.href ?? item.label}-${index}`}>
              <ReportItemRow
                item={item}
                busy={busyHref != null && busyHref === item.href}
                disabled={busyHref != null}
                onOpenPage={onOpenPage}
                onDownload={download}
              />
            </li>
          ))}
        </ul>
      </div>
    </DetailDrawer>
  )
}

/** 一条条目：下载条目带「下载」按钮，路由条目整行可点。 */
function ReportItemRow({
  item,
  busy,
  disabled,
  onOpenPage,
  onDownload,
}: {
  item: AutomationReportLink
  busy: boolean
  disabled: boolean
  onOpenPage: (href: string) => void
  onDownload: (href: string) => void
}) {
  const isDownload = item.kind === 'download' && Boolean(item.href)

  // 没有 href 的条目是**纯记录**（如「这份材料落进了案件的哪个子目录」）：
  // 渲染成不可点的行，不画箭头——画了就是在承诺一个不存在的跳转。
  if (!item.href) {
    return (
      <div className="flex w-full items-center gap-[9px] rounded-[9px] px-2.5 py-2">
        <span className="min-w-0 flex-1 truncate text-[12.5px]" title={item.label}>
          {item.label}
        </span>
        {item.hint ? (
          <span className="max-w-[45%] flex-none truncate text-[11px] text-muted-foreground" title={item.hint}>
            {item.hint}
          </span>
        ) : null}
      </div>
    )
  }

  if (!isDownload) {
    return (
      <button
        type="button"
        onClick={() => onOpenPage(item.href as string)}
        className="flex w-full items-center gap-[9px] rounded-[9px] px-2.5 py-2 text-left transition-colors hover:bg-secondary/60"
      >
        <span className="min-w-0 flex-1 truncate text-[12.5px]">{item.label}</span>
        <ChevronRight aria-hidden className="h-3.5 w-3.5 flex-none text-muted-foreground" />
      </button>
    )
  }

  return (
    <div className="flex items-center gap-[9px] rounded-[9px] border border-border px-2.5 py-1.5">
      {/* 文件名可能很长：截断交给 CSS，完整名字挂在 title 上 */}
      <span className="min-w-0 flex-1 truncate text-[12.5px]" title={item.label}>
        {item.label}
      </span>
      <button
        type="button"
        aria-label={`下载 ${item.label}`}
        disabled={disabled}
        onClick={() => item.href && onDownload(item.href)}
        className={cn(SMALL_OUTLINE_BTN, disabled && 'cursor-not-allowed opacity-50')}
      >
        <Download aria-hidden className="h-3.5 w-3.5" />
        {busy ? '准备中…' : '下载'}
      </button>
    </div>
  )
}
