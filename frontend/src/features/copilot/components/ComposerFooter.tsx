/**
 * 输入区底部的状态行：后台任务提示 / 压缩进度 / 上下文水位 / 轮次统计。
 *
 * 从 Composer 拆出（后者超软红线）：本行自取 store（compacting/contextUsage），
 * 对外只需要 bgMode 一个 prop 决定提示文案，边界干净。
 *
 * **缺省态没有文案**：原来那句「我给的结论都要你复核；我不替你签字，也不替你
 * 对外发送。」已按产品要求整句删除。空出来的地方就该是空的——不要为了「看着不
 * 太空」再塞一句免责声明回来：缺省态下本行只剩上下文水位与轮次统计，两样都没有
 * 时整行是空的（只剩 6px 的呼吸间距）。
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

  /** 左侧状态句：只有「压缩中」「后台模式」才有话要说，其余状态为空 */
  const notice = compacting
    ? '正在压缩上下文…'
    : bgMode
      ? '后台任务跑完会写入会话通知；高危操作会等你回来审批。'
      : null

  return (
    // flex-wrap + 统计组 basis-full：窄容器（手机 / 拖窄的面板）下状态句占满一行、
    // 水位与轮次统计落到下一行并靠右。宽容器（@min-[480px]，量的是 Composer 那个
    // @container 的净宽）是一行，统计靠 ml-auto 贴右——没有左侧文案时也不会飘到左边。
    <p
      data-composer-footer
      className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 px-1 text-[11px] text-muted-foreground"
    >
      {notice && <span className="min-w-0 flex-1 @min-[480px]:truncate">{notice}</span>}
      <span className="flex shrink-0 basis-full items-center justify-end gap-2 @min-[480px]:ml-auto @min-[480px]:basis-auto @min-[480px]:justify-start">
        {pct !== null && !compacting && (
          canCompact ? (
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
          )
        )}
        <TurnStatsView />
      </span>
    </p>
  )
}
