import { memo } from 'react'

import type { CalendarEvent } from '../api'
import { briefLine, cardTitle, isKeyKind } from '../api-meta'
import type { CalendarDensity } from '../calendar-density'
import { formatCN, parseKey } from '../domain'
import { cn } from '@/lib/utils'
import { DayEventRow, type CalendarEventActions } from './DayEventRow'

/**
 * 月历的单日格（从 CalendarPanel.tsx 拆出）：事件行（wide / medium）、
 * 圆点标题（compact）、完成勾选、悬停摘要。纯展示受控组件，
 * 选中态与数据都在 CalendarPanel。
 *
 * 三档密度全部由 CalendarPanel 按**面板净宽**算好传进来（见 calendar-density.ts），
 * 这里不再读视口——Bot 并排 / 分屏把面板压窄时视口依旧很宽，按视口判定就会
 * 在 ~50px 宽的格子里硬塞五行卡片。
 */

/** 格子高度：宽档随视口自适应；中档固定够放「日期 + 两行标题」；紧凑档压到 72px
 *  让整月基本一屏可见（原先手机上沿用桌面的 132px 起步，一屏只见两三周，还全是空白） */
const CELL_HEIGHT: Record<CalendarDensity, string> = {
  wide: 'min-h-[clamp(132px,12vw,208px)]',
  medium: 'min-h-[120px]',
  // compact：面板 <560px（每格 <77px）时标题行改圆点（见下方），格高同步压到 54
  compact: 'min-h-[72px] @max-[560px]:min-h-[54px]',
}

const CELL_PAD: Record<CalendarDensity, string> = {
  wide: 'p-[7px]',
  medium: 'p-[5px]',
  compact: 'p-[4px]',
}

/** 紧凑档格子里最多显示几条标题（再多折叠成 +N，全文进当日抽屉） */
const COMPACT_TITLE_ROWS = 2

interface CellProps {
  cell: { key: string | null; day: number | null; inMonth: boolean }
  today: string
  selected: boolean
  events: CalendarEvent[]
  maxRows: number
  /** 内容密度（按面板净宽）；compact 同时决定交互：整格点按 = 看这一天 */
  density: CalendarDensity
  onPick: (key: string) => void
  /** 点日历格空白处 → 新增该日安排（非 compact 档） */
  onOpenAdd: (key: string) => void
  /** 事件级动作（详情 / 勾完成 / 右键菜单），整包交给事件行，本层不再逐项声明 */
  actions: CalendarEventActions
}

/** 单日格：列表项级 memo（42 格全量重渲只因为 HomePage 开了个抽屉/详情是纯浪费） */
export const DayCell = memo(function DayCell({ cell, today, selected, events, maxRows, density, onPick, onOpenAdd, actions }: CellProps) {
  const compact = density === 'compact'

  if (!cell.key || cell.day == null) {
    return <div className={cn(CELL_HEIGHT[density], 'border-r border-b border-border-light')} />
  }

  const key = cell.key
  const isToday = key === today
  const shown = events.slice(0, maxRows)
  const hidden = events.length - shown.length
  const compactHidden = events.length - Math.min(events.length, COMPACT_TITLE_ROWS)

  return (
    <div
      role="button"
      tabIndex={0}
      aria-label={`${cell.day} 日${events.length ? `，${events.length} 个安排` : ''}，${compact ? '点按查看该日安排' : '回车新增该日安排'}`}
      className={cn(
        'group relative cursor-pointer border-r border-b border-border-light transition-colors last:border-r-0 outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset',
        CELL_PAD[density],
        CELL_HEIGHT[density],
        !cell.inMonth && 'opacity-30',
        selected && 'bg-secondary/60',
        isToday && 'bg-status-red-bg/40',
      )}
      onClick={(ev) => {
        // 紧凑档（手机 / 面板被压窄）：格子里没有可点准的事件行，点哪儿都是
        // 「看这一天」→ 开当日抽屉，新增走抽屉里的「＋新增」。以前这里也走
        // 「点空白新增」：窄格里事件只是不可交互的圆点，点圆点穿透成新增弹窗，
        // 详情永远开不了
        if (compact) {
          onPick(key)
          return
        }
        // 点在事件行 / 「+N 更多」上不算"点空白处"，只选中该日（新增弹窗由 onOpenAdd 负责）
        const target = ev.target as HTMLElement
        if (target.closest('[data-calendar-event], [data-calendar-more]')) {
          onPick(key)
          return
        }
        onOpenAdd(key)
      }}
      onKeyDown={(ev) => {
        // 键盘可达：Enter / Space 等价于点格子（非紧凑档=打开该日新增；紧凑档=开抽屉）；事件行详情见事件行自身的 onKeyDown
        if (ev.key !== 'Enter' && ev.key !== ' ') return
        // 事件行里的勾选按钮自己激活（DayEventRow 对 button 直接放行冒泡）：不抢成格级快捷键
        if ((ev.target as HTMLElement).closest('button')) return
        ev.preventDefault()
        onPick(key)
        if (!compact) onOpenAdd(key)
      }}
      title={compact ? undefined : '点空白处新增该日安排'}
    >
      <div className="mb-[5px] flex items-center justify-center gap-[3px]">
        <span
          className={cn(
            'flex h-[22px] w-[22px] items-center justify-center rounded-full text-small leading-none font-medium tabular-nums',
            isToday && 'bg-status-red font-bold text-white',
          )}
        >
          {cell.day}
        </span>
        {/* 当日条数角标：与 admin 日历的 reminder-day-count 一致 */}
        {events.length > 0 && (
          <span className="rounded-full border border-border bg-secondary px-[5px] py-[1px] text-micro font-semibold tabular-nums text-muted-foreground">
            {events.length}
          </span>
        )}
      </div>

      {density !== 'compact' && shown.length > 0 && (
        <div className="flex flex-col gap-[2px]">
          {shown.map((e) => (
            <DayEventRow key={e.id} event={e} density={density} actions={actions} />
          ))}
          {hidden > 0 && (
            <span
              data-calendar-more
              className="mt-[1px] self-start rounded-ctl border border-input bg-secondary px-2 py-[2px] text-micro font-semibold text-secondary-foreground"
            >
              + {hidden} 更多
            </span>
          )}
        </div>
      )}

      {/* 紧凑档：圆点 + 标题截断。格子仅 ~50px 宽，只够看开头几个字和紧要色，
          全文进当日抽屉（点格子即开）；纯展示不拦点击，整格一个点击目标。
          面板 <560px（手机，每格 39–54px）：标题被截成 1–2 个字，等于噪音——
          改成一排圆点（红=紧要庭期/期限、灰=常规、淡=已完成），条数看日期旁角标，
          点格进当日抽屉看全文。 */}
      {compact && events.length > 0 && (
        <div aria-hidden data-calendar-compact-titles className="mt-[2px] flex flex-col gap-[2px]">
          {events.slice(0, COMPACT_TITLE_ROWS).map((e) => (
            <span key={e.id} className={cn('flex min-w-0 items-center gap-[3px] @max-[560px]:hidden', e.is_completed && 'opacity-40')}>
              <i className={cn('h-[5px] w-[5px] flex-none rounded-full', isKeyKind(e.kind) ? 'bg-status-red' : 'bg-input')} />
              <span className={cn('truncate text-micro leading-[1.3]', e.is_completed && 'line-through')}>{cardTitle(e)}</span>
            </span>
          ))}
          {compactHidden > 0 && <em className="text-micro leading-none text-muted-foreground @max-[560px]:hidden">+{compactHidden}</em>}
          <span className="hidden flex-wrap items-center gap-[3px] @max-[560px]:flex">
            {events.slice(0, 4).map((e) => (
              <i
                key={e.id}
                className={cn(
                  'h-[5px] w-[5px] flex-none rounded-full',
                  isKeyKind(e.kind) ? 'bg-status-red' : 'bg-input',
                  e.is_completed && 'opacity-40',
                )}
              />
            ))}
            {events.length > 4 && <em className="text-micro leading-none text-muted-foreground">+{events.length - 4}</em>}
          </span>
        </div>
      )}

      {/* 悬停摘要（紧凑档不弹：格子太窄，300px 浮层会盖住整块日历） */}
      {!compact && events.length > 0 && (
        <div className="pointer-events-none absolute bottom-[calc(100%+4px)] left-1/2 z-40 invisible w-[300px] max-w-[330px] -translate-x-1/2 scale-95 rounded-panel bg-foreground p-[11px_14px] text-meta leading-[1.5] text-background opacity-0 shadow-md transition-[opacity,transform,visibility] group-hover:visible group-hover:scale-100 group-hover:opacity-100 block">
          <div className="mb-1.5 text-micro text-background/60">
            {/* parseKey 而非 new Date(key)：后者按 UTC 零点解析，西半球时区会退一天 */}
            {(isToday ? '今天 · ' : '') + formatCN(parseKey(key))}
          </div>
          {events.map((e) => (
            <div key={e.id} className={cn('flex items-baseline gap-[7px]', e.is_completed && 'opacity-60')}>
              <span className="w-8 flex-none text-micro text-background/60 tabular-nums">{e.time}</span>
              <span className={cn('truncate font-medium', e.is_completed && 'line-through')}>{cardTitle(e)}</span>
              <span className="max-w-[110px] truncate text-micro text-background/50">{briefLine(e)}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  )
})
