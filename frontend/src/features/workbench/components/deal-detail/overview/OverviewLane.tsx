import { ChevronRight, CornerDownRight } from 'lucide-react'

import { CELL_PAD_PX, gridTemplate, isCompact, type Lane, type StageColumn } from './lane-model'
import { OverviewCaseNode } from './OverviewCaseNode'

/**
 * 一条泳道 = 一桩事在整张程序图上的横排：左标签 + 每个程序阶段一格。
 *
 * ═══ 左标签为什么固定宽而不是自适应 ═══
 * 列宽一自适应，各行的阶段列就会错开，「同一列 = 同一阶段」这条唯一的读图依据
 * 当场作废。宽度由 `LANE_COL_PX` 一处给死，轴表头与每条泳道共用同一个网格模板。
 *
 * ═══ 整行悬停而不是整格悬停 ═══
 * 读者是横着读的（「这桩事走到哪了」），不是竖着读某一格。整行高亮，视线才有
 * 一条可跟的横线。
 */
export function OverviewLane({
  lane,
  columns,
  closed,
  warnIds,
  onToggle,
  onJump,
}: {
  lane: Lane
  columns: StageColumn[]
  closed: boolean
  /** 程序序待核的案件 id（`sequenceWarnings` 的结果） */
  warnIds: ReadonlySet<number>
  onToggle: () => void
  onJump: (caseId: number) => void
}) {
  const allDone = lane.done === lane.cases.length
  const compact = isCompact(columns.length)
  return (
    <div
      /* 泳道之间用 `border-border` 而不是 `border-light`：两档灰是这张图仅有的层次手段
         （全站无品牌色），浅到看不见时四条平行泳道会糊成一片。 */
      className="grid items-stretch border-b border-border transition-colors last:border-b-0 hover:bg-secondary/40"
      style={{ gridTemplateColumns: gridTemplate(columns.length) }}
    >
      <LaneLabel lane={lane} closed={closed} onToggle={onToggle} dim={allDone} />
      {columns.map((col, i) => {
        const cell = lane.cells[i]
        const cases = cell?.cases ?? []
        return (
          <div
            key={col.stage}
            className={
              'flex min-w-0 flex-col justify-center gap-1.5 py-2 ' +
              (i > 0 ? 'border-l border-border ' : '')
            }
            style={{ paddingLeft: CELL_PAD_PX, paddingRight: CELL_PAD_PX }}
          >
            {!closed &&
              cases.map((c) => (
                <OverviewCaseNode
                  key={c.id}
                  c={c}
                  /* 同列多案才补阶段前缀：一格独处时列头已经说过了 */
                  stageHint={cases.length > 1 ? col.stage : undefined}
                  linked={cell?.linked ?? false}
                  compact={compact}
                  warn={warnIds.has(c.id)}
                  onJump={onJump}
                />
              ))}
          </div>
        )
      })}
    </div>
  )
}

/**
 * 泳道左标签：案组名 / 程序链 / 标的额。
 *
 * 第三行**只在有标的额时出现**——「N 个案件」已经在 `chain`（`branchLabel` 原文）
 * 里说过一次，再说一遍就是同一句话占两行。
 */
function LaneLabel({
  lane,
  closed,
  onToggle,
  dim,
}: {
  lane: Lane
  closed: boolean
  onToggle: () => void
  dim: boolean
}) {
  const body = (
    <>
      <span
        className={
          'line-clamp-2 min-w-0 text-small leading-[1.35] font-[650] ' +
          (dim ? 'text-muted-foreground' : 'text-secondary-foreground')
        }
      >
        {lane.title}
      </span>
      {lane.chain && (
        // 允许两行：六七个阶段的线，`劳动仲裁 → 一审 → 二审 → 申请再审 → 再审一审 → 执行`
        // 一行装不下，只给一行会把后半段截掉——而「走到哪」正是这条线要回答的事
        <span className="line-clamp-2 min-w-0 text-micro leading-[1.4] text-muted-foreground tabular-nums">
          {lane.chain}
        </span>
      )}
      {lane.side && (
        // 支线只标一次来处：`承接 一审`——读者要的是「它从哪分出来的」，不是源案全名
        <span
          className="flex min-w-0 items-center gap-1 text-micro text-muted-foreground"
          title={'承接：' + lane.side.fromName}
        >
          <CornerDownRight className="size-[9px] flex-none" strokeWidth={2.5} />
          <span className="truncate">支线 · 承接{lane.side.fromStage}</span>
        </span>
      )}
      {lane.amount && (
        <span className="min-w-0 truncate text-micro font-[600] text-muted-foreground tabular-nums">
          {lane.amount}
        </span>
      )}
    </>
  )

  if (!lane.collapsible) {
    // 单案线没有子层：给个不可点的标签块。这里补一个与 chevron 同宽的透明占位，
    // 否则单案泳道的案名会比多案泳道左移一格，两条线的标签列就对不齐了
    return (
      <div className="flex min-w-0 items-start gap-1 py-2.5 pr-3 pl-1">
        <span aria-hidden className="size-3 flex-none" />
        <span className="flex min-w-0 flex-1 flex-col gap-[3px]">{body}</span>
      </div>
    )
  }
  return (
    <button
      type="button"
      aria-expanded={!closed}
      onClick={onToggle}
      title={(closed ? '展开 ' : '收起 ') + lane.title}
      className="flex min-w-0 cursor-pointer items-start gap-1 py-2.5 pr-3 pl-1 text-left pointer-coarse:min-h-11"
    >
      <ChevronRight
        className={
          'mt-[3px] size-3 flex-none text-muted-foreground/60 transition-transform ' + (closed ? '' : 'rotate-90')
        }
      />
      <span className="flex min-w-0 flex-1 flex-col gap-[3px]">{body}</span>
    </button>
  )
}
