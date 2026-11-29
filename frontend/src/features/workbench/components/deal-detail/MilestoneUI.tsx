import { AlertTriangle, Check, ChevronRight, Circle, Loader2 } from 'lucide-react'

import { cn } from '@/lib/utils'

import type { Milestone } from './next-action'
import type { ActionRun } from './use-action-session'
import { ActionButton } from './ui'

/** 里程碑行上的动作（done 的显示「重跑」，未完成的显示主动作） */
export interface MilestoneAction {
  text: string
  onAction: () => void
  running?: boolean
  disabled?: boolean
  title?: string
}

/**
 * 「办理」抽屉的两个展示件：**建议下一步卡** 与 **里程碑线**（每行可操作）。
 *
 * 视觉上刻意只让一张卡「亮」：下一步卡有底色 + 边框强调，里程碑线是安静的列表。
 * 旧版七个按钮平权，人得自己推演先做哪个；现在先给结论，再给依据。
 */

/**
 * 建议下一步：**推荐**，不是唯一入口。
 *
 * 顺序是建议（见 next-action.ts）：律师可能已经在 OA 立好案、只差导入，也可能先立案后补建卷。
 * 所以这张卡只回答「如果你不知道先做哪个，就做这个」；真正动手的按钮在下面的里程碑行上，
 * 每一行都有。
 */
export function NextActionCard({
  milestone,
  progress,
  actionText,
  disabledReason,
  run,
  onAction,
}: {
  /** null = 没有待办（里程碑都做完了） */
  milestone: Milestone | null
  progress: { done: number; total: number }
  actionText?: string
  /** 不可用原因（缺凭证 / 清单还在读）；有值则按钮禁用并显示原因 */
  disabledReason?: string
  run: ActionRun | null
  onAction: () => void
}) {
  if (!milestone) {
    return (
      <div className="rounded-[12px] border border-border bg-card px-3.5 py-3">
        <div className="flex items-center gap-2">
          <span className="grid size-[26px] flex-none place-items-center rounded-full border border-status-green/30 bg-status-green-bg text-status-green">
            <Check className="size-[13px]" aria-hidden />
          </span>
          <div className="min-w-0 flex-1">
            <p className="text-[12.5px] font-[640]">没有待办</p>
            <p className="mt-[1px] text-[11px] leading-[1.55] text-muted-foreground">
              {progress.done}/{progress.total} 个里程碑已完成。需要时可以在下面「按需办理」里重跑或补充。
            </p>
          </div>
        </div>
      </div>
    )
  }

  return (
    <div className="rounded-[12px] border border-foreground/15 bg-foreground/[0.035] px-3.5 py-3">
      <div className="flex items-start gap-2">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-baseline gap-x-1.5">
            <span className="text-[10px] font-[700] tracking-[0.06em] text-muted-foreground/80">建议下一步</span>
            <span className="rounded-[4px] border border-border-light bg-secondary px-1 text-[10px] leading-[1.6] text-muted-foreground">
              {milestone.scope}
            </span>
          </div>
          <p className="mt-[2px] text-[13.5px] leading-[1.5] font-[680] tracking-[-0.01em]">{milestone.title}</p>
          <p className="mt-[2px] text-[11.5px] leading-[1.55] text-muted-foreground">{milestone.fact}</p>
          {disabledReason && (
            <p className="mt-1 flex items-start gap-1 text-[11px] leading-[1.55] text-status-yellow">
              <AlertTriangle className="mt-[2.5px] size-[11px] flex-none" aria-hidden />
              <span className="min-w-0">{disabledReason}</span>
            </p>
          )}
          {run && (
            <p
              className={cn(
                'mt-1.5 flex items-start gap-1.5 rounded-[7px] bg-secondary/60 px-2 py-1 text-[11px] leading-[1.5] break-all',
                run.running ? 'text-status-blue' : 'text-secondary-foreground',
              )}
            >
              {run.running && <Loader2 className="mt-[2px] size-[11px] flex-none animate-spin" aria-hidden />}
              <span className="min-w-0">{run.text}</span>
            </p>
          )}
        </div>
        <ActionButton
          dark
          disabled={disabledReason != null || run?.running === true}
          onClick={onAction}
          title={disabledReason ?? milestone.title}
        >
          {actionText ?? '开始'}
        </ActionButton>
      </div>
      <div className="mt-2.5 flex items-center gap-2">
        <div className="h-[3px] min-w-0 flex-1 overflow-hidden rounded-full bg-foreground/10">
          <div
            className="h-full rounded-full bg-foreground/60 transition-[width] duration-300"
            style={{ width: `${progress.total ? (progress.done / progress.total) * 100 : 0}%` }}
          />
        </div>
        <span className="flex-none text-[10.5px] text-muted-foreground tabular-nums">
          {progress.done}/{progress.total}
        </span>
      </div>
    </div>
  )
}

/**
 * 里程碑线：做完的安静下来，没做的说清现状，**每一行都能自己动手**。
 *
 * 顺序只是建议（见 next-action.ts）：律师可能已经在 OA 立好案，只差在前端导入；
 * 也可能先立案后补建卷。所以每行右侧都有自己的按钮，不把人锁在「下一步」上。
 */
export function MilestoneList({
  milestones,
  actions,
}: {
  milestones: Milestone[]
  /** 每行的动作；没给的键不渲染按钮（例如只读场景） */
  actions?: Partial<Record<Milestone['key'], MilestoneAction>>
}) {
  return (
    <ul className="divide-y divide-border-light overflow-hidden rounded-[12px] border border-border bg-card">
      {milestones.map((m) => (
        <li
          key={m.key}
          className={cn('flex items-start gap-2.5 px-3.5 py-2', m.state === 'done' && 'text-muted-foreground')}
        >
          <MilestoneIcon state={m.state} />
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-baseline gap-x-1.5">
              <span className={cn('text-[12.5px] leading-[1.5] font-[600]', m.state === 'done' && 'font-[550]')}>
                {m.title}
              </span>
              <span className="text-[10px] text-muted-foreground/70">{m.scope}</span>
            </div>
            <p
              className={cn(
                'mt-[1px] text-[11px] leading-[1.5]',
                m.state === 'blocked' ? 'text-status-yellow' : 'text-muted-foreground',
              )}
            >
              {m.fact}
            </p>
          </div>
          {actions?.[m.key] && (
            <ActionButton
              sm
              dark={m.state === 'current'}
              disabled={actions[m.key]!.disabled}
              title={actions[m.key]!.title}
              onClick={actions[m.key]!.onAction}
            >
              {actions[m.key]!.running ? <Loader2 className="mr-1 size-3 animate-spin" aria-hidden /> : null}
              {actions[m.key]!.text}
            </ActionButton>
          )}
        </li>
      ))}
    </ul>
  )
}

function MilestoneIcon({ state }: { state: Milestone['state'] }) {
  const base = 'mt-[2px] grid size-[15px] flex-none place-items-center rounded-full border'
  if (state === 'done') {
    return (
      <span className={cn(base, 'border-status-green/30 bg-status-green-bg text-status-green')} title="已完成">
        <Check className="size-[9px]" aria-hidden />
      </span>
    )
  }
  if (state === 'current') {
    return (
      <span className={cn(base, 'border-foreground bg-foreground text-background')} title="现在做这一步">
        <ChevronRight className="size-[9px]" aria-hidden />
      </span>
    )
  }
  if (state === 'blocked') {
    return (
      <span className={cn(base, 'border-status-yellow/40 bg-status-yellow-bg text-status-yellow')} title="被前置条件卡住">
        <AlertTriangle className="size-[9px]" aria-hidden />
      </span>
    )
  }
  return (
    <span className={cn(base, 'border-border bg-card text-muted-foreground/50')} title="未开始">
      <Circle className="size-[7px]" aria-hidden />
    </span>
  )
}
