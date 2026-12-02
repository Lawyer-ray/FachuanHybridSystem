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
  /**
   * 「排队中」与「还没数出总数」这两种状态都没有可算的百分比：
   * 后端要等活动开始才会写 `total_count`，而活动在等执行器领取任务。
   * 旧实现把这两种情形一律画成 0% 静止条——现场看到的是一条永远不动的进度条，
   * 谁也分不清是「在排队」还是「卡死了」。所以这两种状态改成**流动条**，
   * 并在排队时明说可能在等什么。
   */
  const queued = activeSession != null && progressPct === 0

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
          {queued ? (
            <div
              className="mt-1.5 h-1 overflow-hidden rounded-full bg-border"
              role="progressbar"
              aria-label="进度（尚无可计算的百分比）"
              aria-valuetext="排队中，等待执行器领取任务"
            >
              {/* 流动条：不从 0 长到 100，但一直在动——「在排队」与「卡死」因此一眼可分 */}
              <div className="h-full w-1/3 animate-pulse rounded-full bg-foreground/70" />
            </div>
          ) : (
            <div
              className="mt-1.5 h-1 overflow-hidden rounded-full bg-border"
              role="progressbar"
              aria-label="同步进度"
              aria-valuenow={progressPct}
              aria-valuemin={0}
              aria-valuemax={100}
            >
              <div
                className="h-full rounded-full bg-foreground transition-all duration-500"
                style={{ width: `${progressPct}%` }}
              />
            </div>
          )}
          {queued ? (
            <p className="mt-1 text-[11px] text-muted-foreground">
              停在这里不动，通常是演示队列的执行器没在跑：确认 <code className="font-mono">make demo-worker</code> 已在另一个终端启动。
            </p>
          ) : null}
          {activeSession.error_message ? <p className="mt-1 text-status-red">{activeSession.error_message}</p> : null}
        </div>
      ) : null}
    </>
  )
}
