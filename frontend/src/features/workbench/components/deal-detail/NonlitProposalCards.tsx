import { cn } from '@/lib/utils'

import type { ProgressProposal } from './nonlit-intake'
import { Card, SectionHead } from './ui'

/**
 * 非诉项目 · 「待确认推进建议」卡（human-in-the-loop 的第二层）。
 *
 * AI 生成的推进建议必须由律师点「应用」才生效；前提已变的建议带 `inactiveReason`，
 * 显示原因并禁用应用按钮（不给一个点了必然失败的动作）。加载/重试失败时给
 * `role="alert"` + 「重试」，不把失败藏成空列表。
 *
 * 竖条同样是语义令牌（本仓无 `--brand` 令牌，见 NonlitIntakePanel.tsx 头注释）。
 */

const BTN_BASE =
  'inline-flex flex-none items-center rounded-card border px-2.5 h-[27px] text-meta whitespace-nowrap transition-all outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-55 pointer-coarse:min-h-11'
const BTN_PRIMARY = cn(BTN_BASE, 'border-foreground bg-foreground font-semibold text-background hover:opacity-85')
const BTN_SECONDARY = cn(
  BTN_BASE,
  'border-border bg-card font-[550] text-secondary-foreground hover:border-input hover:bg-secondary',
)

export function NonlitProposalCards({
  proposals,
  onApply,
  onDismiss,
  onRetry,
  errorText,
}: {
  proposals: ProgressProposal[]
  onApply: (id: string) => void
  onDismiss: (id: string) => void
  /** 可选：重新拉取建议（后端端点上线后接这里）；错误态下才渲染 */
  onRetry?: () => void
  /** 可选：拉取/生成建议失败时的错误文案（非空即显示 role="alert"） */
  errorText?: string | null
}) {
  const active = proposals.filter((p) => p.status === 'pending')

  // 空态与错误态：两者都没有才整块不渲染；有错误即使没有建议也要把错误露出来
  if (!errorText && active.length === 0) return null

  return (
    <Card className="px-4 py-4">
      <SectionHead title="待确认推进建议" count={active.length} />

      {errorText ? (
        <div
          role="alert"
          className="mb-3 flex flex-wrap items-center gap-2 rounded-card border border-destructive/25 bg-destructive/5 px-3 py-2 text-small text-destructive"
        >
          <span className="min-w-0 break-words">{errorText}</span>
          {onRetry ? (
            <button type="button" className={BTN_SECONDARY} onClick={onRetry}>
              重试
            </button>
          ) : null}
        </div>
      ) : null}

      {active.length > 0 ? (
        <ul className="flex flex-col gap-3.5">
          {active.map((p) => {
            const inactive = Boolean(p.inactiveReason)
            return (
              <li key={p.id} className="border-l-2 border-l-foreground pl-2.5">
                <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
                  <h5 className="text-body font-[620] leading-[1.6] text-foreground">{p.title}</h5>
                </div>
                <ol className="mt-1.5 flex list-decimal flex-col gap-1 pl-4">
                  {p.steps.map((s, i) => (
                    <li key={`${p.id}-${i}-${s.label}`} className="text-small leading-[1.7] text-secondary-foreground">
                      <span className="font-[600] text-foreground">{s.label}</span>
                      {s.detail ? <span className="text-muted-foreground"> · {s.detail}</span> : null}
                    </li>
                  ))}
                </ol>
                {inactive ? (
                  <p className="mt-1.5 text-meta text-status-yellow-fg">已失效：{p.inactiveReason}</p>
                ) : null}
                <div className="mt-2 flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    className={BTN_PRIMARY}
                    aria-label={`应用：${p.title}`}
                    disabled={inactive}
                    onClick={() => onApply(p.id)}
                  >
                    应用
                  </button>
                  <button
                    type="button"
                    className={BTN_SECONDARY}
                    aria-label={`忽略：${p.title}`}
                    onClick={() => onDismiss(p.id)}
                  >
                    忽略
                  </button>
                </div>
              </li>
            )
          })}
        </ul>
      ) : null}
    </Card>
  )
}
