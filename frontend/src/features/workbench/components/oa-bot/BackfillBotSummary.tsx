import { friendlyTime } from '@/lib/format'
import type { OaBackfillBotSession, OaBackfillBotSummary as OaBackfillBotSummaryState } from '../../api/oa-backfill-bot'
import { progressPercent, summaryText } from '../../utils/backfill-bot'

/**
 * 已配置状态下的结果区：**上次运行在什么时候 / 回了多少 / 这一轮跑到哪了**。
 *
 * 只读展示，不含任何写操作；数据与轮询都在容器 `OaBackfillBotPanel` 里，
 * 摘要文案与进度百分比的口径在 `../../utils/backfill-bot.ts`。
 */
export interface BackfillBotSummaryProps {
  /** 上一轮开始时间；没跑过是空串 */
  lastRunAt: string
  lastSummary: OaBackfillBotSummaryState
  /** 正在跑的那一轮（`null` = 空闲） */
  activeSession: OaBackfillBotSession | null
}

export function BackfillBotSummary({ lastRunAt, lastSummary, activeSession }: BackfillBotSummaryProps) {
  const progressPct = progressPercent(activeSession)

  return (
    <>
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[12px]">
        <span className="text-muted-foreground">上次</span>
        <span className="tabular-nums">
          {lastRunAt ? friendlyTime(lastRunAt, { fallback: '—' }) : '还没有跑过'}
        </span>
        <span className="text-secondary-foreground tabular-nums">{summaryText(lastSummary)}</span>
      </div>

      {activeSession ? (
        <div className="rounded-[8px] border border-border bg-secondary px-2.5 py-2 text-[12px]">
          <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
            <span>{activeSession.progress_message || '正在扫描 OA…'}</span>
            <span className="text-muted-foreground tabular-nums">
              {activeSession.processed_count} / {activeSession.total_count || '—'}
            </span>
          </div>
          <div className="mt-1.5 h-1 overflow-hidden rounded-full bg-border">
            <div className="h-full rounded-full bg-foreground transition-all" style={{ width: `${progressPct}%` }} />
          </div>
          {activeSession.error_message ? <p className="mt-1 text-status-red">{activeSession.error_message}</p> : null}
        </div>
      ) : null}
    </>
  )
}
