/**
 * 输入区底部的状态行：免责声明 / 后台任务提示 / 压缩进度 / 上下文水位 / 轮次统计。
 *
 * 从 Composer 拆出（后者超软红线）：本行自取 store（compacting/contextUsage），
 * 对外只需要 bgMode 一个 prop 决定提示文案，边界干净。
 */

import { useCopilot } from '../store'
import { TurnStatsView } from './TurnStatsView'

export function ComposerFooter({
  bgMode,
  compactionEnabled = true,
}: {
  bgMode: boolean
  compactionEnabled?: boolean
}) {
  const sessionId = useCopilot((s) => s.sessionId)
  const streaming = useCopilot((s) => s.streaming)
  const compacting = useCopilot((s) => s.compacting)
  const contextUsage = useCopilot((s) => s.contextUsage)
  const compactContext = useCopilot((s) => s.compactContext)

  const hasUsage = contextUsage.used !== null && contextUsage.total !== null && contextUsage.total > 0
  const pct = hasUsage ? Math.round((contextUsage.used! / contextUsage.total!) * 100) : null
  const highUsage = hasUsage && contextUsage.used! / contextUsage.total! >= 0.8
  const canCompact = compactionEnabled && Boolean(sessionId) && !streaming
  const usageTone = highUsage ? 'text-amber-600 dark:text-amber-400' : ''

  return (
    // flex-wrap + 统计组 basis-full：窄容器（手机 / 拖窄的面板）下免责声明占满一行、
    // 水位与轮次统计落到下一行。同排硬挤时声明会被截成「我给的结论都要你复核；我不…」，
    // 而那是「我不替你签字」的合规话术，截半句就失去意义。宽容器（@min-[480px]，
    // 量的是 Composer 那个 @container 的净宽）仍是原来的一行。
    <p
      data-composer-footer
      className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 px-1 text-[11px] text-muted-foreground"
    >
      {/* 窄容器不截断（截了就只剩「我不替你签字」的半句）：宁可折成两行也要整句读得完 */}
      <span className="min-w-0 flex-1 @min-[480px]:truncate">
        {compacting
          ? '正在压缩上下文…'
          : bgMode
            ? '后台任务跑完会写入会话通知；高危操作会等你回来审批。'
            : '我给的结论都要你复核；我不替你签字，也不替你对外发送。'}
      </span>
      {/* 统计组：窄容器里独占一行并靠右（与左侧声明错开），宽容器回到行尾 */}
      <span className="flex shrink-0 basis-full items-center justify-end gap-2 @min-[480px]:basis-auto @min-[480px]:justify-start">
        {pct !== null && !compacting &&
          (canCompact ? (
            <button
              type="button"
              disabled={compacting}
              onClick={() => void compactContext()}
              className={`flex-none cursor-pointer rounded px-1 -mx-1 tabular-nums transition-colors hover:bg-secondary hover:text-foreground disabled:cursor-not-allowed disabled:opacity-50 ${usageTone}`}
              title={`上下文窗口占用：${contextUsage.used} / ${contextUsage.total} tokens；点击手动压缩上下文`}
            >
              上下文 {pct}%
            </button>
          ) : (
            <span
              className={`flex-none tabular-nums ${usageTone}`}
              title={`上下文窗口占用：${contextUsage.used} / ${contextUsage.total} tokens`}
            >
              上下文 {pct}%
            </span>
          ))}
        <TurnStatsView />
      </span>
    </p>
  )
}
