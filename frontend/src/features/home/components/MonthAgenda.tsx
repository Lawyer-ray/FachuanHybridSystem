import { memo } from 'react'
import { Check } from 'lucide-react'

import type { CalendarEvent } from '../api'
import { briefLine, cardTitle, isKeyKind, rangeLabel } from '../api-meta'
import type { CalendarDensity } from '../calendar-density'
import { formatWeekdayCN, parseKey } from '../domain'
import { cn } from '@/lib/utils'
import type { CalendarEventActions } from './DayEventRow'

/**
 * 日历「缩略模式」的月度议程 —— CalendarPanel 的**默认**形态。
 *
 * 只列本月有安排的日子，一天一行；没有安排的日子不出行，底部用一行灰字交代
 * 「本月其余 N 天无安排」（不然用户会以为数据没加载）。
 *
 * 为什么不是「迷你月格」：网格保留 7 列后，空日仍要占位，宽屏下每个月仍有
 * 5~6 行；而 2026-11 这类月份只有 9 天有安排，79% 的格子是空的——空网格本身
 * 就是注意力成本，这才是这轮要砍掉的东西。一行一天则把高度摊平成「有几天内容
 * 就有几行」：9 天 ≈ 300px，是原来网格（≈1250px）的 1/4，且每个内容日的标题、
 * 时间、地点一个不少。
 *
 * 交互与「完整日历」对齐：点日期块 = 看这一天（调用方开当日抽屉），点事件行 = 详情，
 * 行首圆点 = 勾完成。本组件纯展示受控，数据与选中态都在 CalendarPanel。
 */

/** 一天最多平铺几条：再多折成「还有 N 条」，其余进当日抽屉 */
const MAX_LINES_PER_DAY = 3

/** 空事件列表常量：`?? []` 每次渲染都造新数组，会让 memo 恒失效 */
const NO_EVENTS: CalendarEvent[] = []

interface Props {
  /** 有安排的日子（dateKey 升序），由 CalendarPanel 用 monthAgendaDays 算好 */
  days: string[]
  today: string
  /** 当前选中日（dateKey），用于高亮 */
  selected: string
  eventsByDay: Record<string, CalendarEvent[]>
  /** 面板净宽档：compact 时每行只留「时间 + 标题」，不再塞地点/案号 */
  density: CalendarDensity
  /** 点某天（整行 / 日期块 / 「还有 N 条」）→ 调用方决定开抽屉还是只高亮 */
  onPick: (key: string) => void
  actions: CalendarEventActions
}

export function MonthAgenda({ days, today, selected, eventsByDay, density, onPick, actions }: Props) {
  return (
    <div data-calendar-agenda className="flex flex-col px-2.5 pt-[3px] pb-1">
      {days.map((key) => (
        <AgendaDay
          key={key}
          dayKey={key}
          today={today}
          selected={key === selected}
          events={eventsByDay[key] ?? NO_EVENTS}
          density={density}
          onPick={onPick}
          actions={actions}
        />
      ))}
    </div>
  )
}

interface DayProps {
  dayKey: string
  today: string
  selected: boolean
  events: CalendarEvent[]
  density: CalendarDensity
  onPick: (key: string) => void
  actions: CalendarEventActions
}

/** 议程里的一天：左「日期 + 周几」，右若干条事件行 */
const AgendaDay = memo(function AgendaDay({ dayKey, today, selected, events, density, onPick, actions }: DayProps) {
  const date = parseKey(dayKey)
  const isToday = dayKey === today
  const shown = events.slice(0, MAX_LINES_PER_DAY)
  const hidden = events.length - shown.length

  return (
    // 整行可点（空白处也算「看这一天」）；行内事件行的点击会 stopPropagation
    <div
      className={cn(
        'flex items-stretch gap-2 rounded-card border-b border-border-light py-[3px] last:border-b-0',
        selected && 'bg-secondary/60',
      )}
      onClick={() => onPick(dayKey)}
    >
      {/* 日期块本身是 button：键盘用户/读屏的入口（整行 div 不承载 role，避免嵌套 interactive） */}
      <button
        type="button"
        aria-label={`${date.getDate()} 日，${events.length} 个安排，查看该日全部`}
        title="查看这一天"
        className="tap-expand flex w-[62px] flex-none cursor-pointer items-center gap-1.5 rounded-ctl px-[6px] outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset @max-[420px]:w-[32px] @max-[420px]:justify-center @max-[420px]:px-1"
      >
        <span
          className={cn(
            'flex h-[24px] w-[24px] flex-none items-center justify-center rounded-full text-small leading-none font-semibold tabular-nums',
            isToday && 'bg-status-red font-bold text-white',
          )}
        >
          {date.getDate()}
        </span>
        {/* 极窄（<420px，≈320–390 手机）把周几藏起来，把 30px 还给事件标题 */}
        <span className="text-micro whitespace-nowrap text-muted-foreground @max-[420px]:hidden">{formatWeekdayCN(date)}</span>
      </button>

      <div className="flex min-w-0 flex-1 flex-col justify-center">
        {shown.map((e) => (
          <AgendaEventLine key={e.id} event={e} density={density} actions={actions} />
        ))}
        {hidden > 0 && (
          <button
            type="button"
            className="mt-[1px] cursor-pointer self-start rounded-ctl px-1.5 py-[1px] text-micro font-semibold text-muted-foreground hover:bg-secondary hover:text-foreground"
            onClick={(ev) => {
              ev.stopPropagation()
              onPick(dayKey)
            }}
          >
            还有 {hidden} 条
          </button>
        )}
      </div>
    </div>
  )
})

interface LineProps {
  event: CalendarEvent
  density: CalendarDensity
  actions: CalendarEventActions
}

/** 议程里的一条事件：勾选 + 时间 + 标题 +（宽档）地点/人物 */
const AgendaEventLine = memo(function AgendaEventLine({ event: e, density, actions }: LineProps) {
  const { onOpenEvent, onToggleComplete, onEventContextMenu } = actions
  const brief = briefLine(e)
  /** 手机紧凑档只显示开始时刻（时段在当日抽屉里看），把 22px 还给标题 */
  const time = density === 'compact' ? e.time : rangeLabel(e) || e.time

  return (
    <div
      data-calendar-event={e.id}
      role="button"
      tabIndex={0}
      className={cn(
        'group/line flex min-w-0 items-center gap-2 rounded-ctl px-[6px] py-[2px] transition-colors outline-none hover:bg-secondary/80 focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset',
        e.is_completed && 'opacity-50',
      )}
      onClick={(ev) => {
        ev.stopPropagation()
        onOpenEvent(e)
      }}
      onKeyDown={(ev) => {
        if (ev.key !== 'Enter' && ev.key !== ' ') return
        // 行首完成勾选自身可激活，按键交给按钮，不重复触发详情
        if ((ev.target as HTMLElement).closest('button')) return
        ev.preventDefault()
        ev.stopPropagation()
        onOpenEvent(e)
      }}
      onContextMenu={onEventContextMenu
        ? (ev) => {
            ev.preventDefault()
            ev.stopPropagation()
            onEventContextMenu(e, { x: ev.clientX, y: ev.clientY })
          }
        : undefined}
    >
      <button
        type="button"
        aria-label={e.is_completed ? '标记为未完成' : '标记为完成'}
        title={e.is_completed ? '标记为未完成' : '标记为完成'}
        onClick={(ev) => {
          // 勾选只切换完成态：不冒泡到事件行（详情）与议程行（看这一天）
          ev.stopPropagation()
          onToggleComplete(e)
        }}
        className={cn(
          // 触屏用 tap-expand 把 13px 视觉勾选器的点击区扩到 44×44（不挤占行宽）
          'tap-expand flex h-[13px] w-[13px] flex-none items-center justify-center rounded-full border-[1.5px] transition-colors',
          e.is_completed ? 'border-foreground bg-foreground text-background' : 'border-input hover:border-foreground',
        )}
      >
        <Check className="h-[8px] w-[8px]" strokeWidth={3} />
      </button>
      {/* 紧要（庭期 / 期限）红点，与图例、完整日历里的圆点同一套语言 */}
      <i className={cn('h-[5px] w-[5px] flex-none rounded-full', isKeyKind(e.kind) ? 'bg-status-red' : 'bg-input')} />
      <span
        className={cn(
          'flex-none text-micro whitespace-nowrap text-muted-foreground tabular-nums',
          density === 'compact' ? 'w-[40px]' : 'w-[62px]',
        )}
      >
        {time}
      </span>
      {/* 主标题用 cardTitle（行动项优先），与完整日历的卡片口径一致 */}
      <span className="min-w-0 flex-1 truncate text-small font-medium">{cardTitle(e)}</span>
      {density !== 'compact' && brief && (
        <span className="hidden max-w-[240px] flex-none truncate text-micro text-muted-foreground @min-[720px]:block">{brief}</span>
      )}
    </div>
  )
})
