import { useEffect, useRef, useState } from 'react'

import { cn } from '@/lib/utils'

import { collapseDismissed, nextFocusAfterRemove, orderIntakes, type PendingIntake } from './nonlit-intake'
import { Card, HeaderAction, SectionHead } from './ui'

/**
 * 非诉项目 · 「待确认来件」队列（human-in-the-loop 的第一层）。
 *
 * 来件必须由律师点「确认入台账」才落账；未确认前只是候选项，不写任何业务表。
 * 确认后该卡立即从待确认区消失（幂等状态机防双击，见 nonlit-intake.ts），
 * 并落进默认折叠的「已收起（N）」区，方便回头查。
 *
 * 视觉沿用非诉续签卡的口径：左侧 2px 竖条用 `foreground` 语义令牌（本仓没有
 * 独立的 `--brand` 令牌；DESIGN.md §3 只准用语义令牌，不硬编码 hex）。
 */

const BTN_BASE =
  'inline-flex flex-none items-center rounded-card border px-2.5 h-[27px] text-meta whitespace-nowrap transition-all outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-55 pointer-coarse:min-h-11'
const BTN_PRIMARY = cn(BTN_BASE, 'border-foreground bg-foreground font-semibold text-background hover:opacity-85')
const BTN_SECONDARY = cn(
  BTN_BASE,
  'border-border bg-card font-[550] text-secondary-foreground hover:border-input hover:bg-secondary',
)

const STATUS_LABEL: Record<Exclude<PendingIntake['status'], 'pending'>, string> = {
  confirmed: '已确认入台账',
  dismissed: '已忽略',
}

export function NonlitIntakePanel({
  intakes,
  onConfirm,
  onDismiss,
  onOpenLedger,
}: {
  intakes: PendingIntake[]
  onConfirm: (id: string, target?: string) => void
  onDismiss: (id: string) => void
  /** 可选：打开台账视图（页面有现成入口时传入；没有就不渲染这个动作） */
  onOpenLedger?: () => void
}) {
  const ordered = orderIntakes(intakes)
  const { active, collapsed } = collapseDismissed(ordered)
  const [announcement, setAnnouncement] = useState('')
  /** 待交接焦点的下一张卡 id：确认/忽略后由 effect 聚焦它的确认按钮 */
  const [focusId, setFocusId] = useState<string | null>(null)
  const confirmRefs = useRef(new Map<string, HTMLButtonElement>())

  useEffect(() => {
    if (!focusId) return
    confirmRefs.current.get(focusId)?.focus()
    setFocusId(null)
  }, [focusId])

  // 空态：整块不渲染（页面没有可直达的台账锚点，不做一个点了没反应的假动作）
  if (intakes.length === 0) return null

  const handoffFocus = (id: string) => {
    const next = nextFocusAfterRemove(active, id)
    if (next) setFocusId(next)
  }

  const handleConfirm = (it: PendingIntake) => {
    handoffFocus(it.id)
    setAnnouncement(`已确认入台账：${it.title}`)
    onConfirm(it.id, it.confirmedTarget)
  }

  const handleDismiss = (it: PendingIntake) => {
    handoffFocus(it.id)
    setAnnouncement(`已忽略：${it.title}`)
    onDismiss(it.id)
  }

  return (
    <Card className="px-4 py-4">
      <SectionHead
        title="待确认来件"
        count={active.length}
        action={onOpenLedger ? <HeaderAction onClick={onOpenLedger}>打开台账</HeaderAction> : undefined}
      />
      <p
        role="status"
        aria-live="polite"
        className={cn('text-meta text-muted-foreground', announcement ? 'mb-2' : 'sr-only')}
      >
        {announcement}
      </p>

      {active.length > 0 ? (
        <ul className="flex flex-col gap-3">
          {active.map((it) => (
            <li key={it.id} className="border-l-2 border-l-foreground pl-2.5">
              <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
                <h5 className="text-body font-[620] leading-[1.6] text-foreground">{it.title}</h5>
                <span className="text-meta text-muted-foreground tabular-nums">
                  {it.source} · {it.receivedAt}
                </span>
              </div>
              <p className="mt-1 text-small leading-[1.7] text-secondary-foreground">{it.summary}</p>
              <div className="mt-2 flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  ref={(el) => {
                    if (el) confirmRefs.current.set(it.id, el)
                    else confirmRefs.current.delete(it.id)
                  }}
                  className={BTN_PRIMARY}
                  aria-label={`确认入台账：${it.title}`}
                  disabled={it.status !== 'pending'}
                  onClick={() => handleConfirm(it)}
                >
                  确认入台账
                </button>
                <button
                  type="button"
                  className={BTN_SECONDARY}
                  aria-label={`忽略：${it.title}`}
                  disabled={it.status !== 'pending'}
                  onClick={() => handleDismiss(it)}
                >
                  忽略
                </button>
              </div>
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-meta text-muted-foreground">待确认的来件都已处理，可在下方已收起重看。</p>
      )}

      {collapsed.length > 0 ? (
        <details className="mt-3 border-t border-border-light pt-2.5">
          <summary className="cursor-pointer rounded-tag text-meta text-muted-foreground outline-none transition-colors hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring">
            已收起（{collapsed.length}）
          </summary>
          <ul className="mt-2 flex flex-col gap-1.5">
            {collapsed.map((it) => (
              <li key={it.id} className="flex items-baseline gap-2 text-small text-muted-foreground">
                <span className="min-w-0 truncate">{it.title}</span>
                <span className="ml-auto flex-none text-meta">
                  {STATUS_LABEL[it.status as Exclude<PendingIntake['status'], 'pending'>]}
                </span>
              </li>
            ))}
          </ul>
        </details>
      ) : null}
    </Card>
  )
}
