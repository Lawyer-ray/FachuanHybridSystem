import { useCallback, useEffect, useMemo, useState } from 'react'
import { CalendarDays, Check, ChevronLeft, ChevronRight, ChevronUp } from 'lucide-react'

import { WEEKDAYS } from '../constants'
import type { CalendarEvent, CalendarStats } from '../api'
import { densityForWidth, maxRowsForWidth } from '../calendar-density'
import { buildMonthGrid, monthAgendaDays } from '../domain'
import { BTN, BTN_ICON, PANEL } from '../ui'
import { useElementWidth } from '@/hooks/use-element-width'
import { useMediaQuery } from '@/hooks/use-media'
import { cn } from '@/lib/utils'
import type { CalendarEventActions } from './DayEventRow'
import { DayCell } from './DayCell'
import { MonthAgenda } from './MonthAgenda'

export interface CalendarView {
  year: number
  /** 0-based 月（JS Date 口径：0 = 一月）；头部显示与查询边界各自 +1 */
  month: number
}

interface Props {
  today: string
  /** 当前视图月（受控：由 HomePage 持有并驱动取数，切月才会真正请求那一个月） */
  view: CalendarView
  onShiftMonth: (delta: number) => void
  onGoToday: () => void
  eventsByDay: Record<string, CalendarEvent[]>
  stats: CalendarStats
  loading: boolean
  /** 选中某天（桌面端高亮 / 移动端开当日抽屉由调用方决定） */
  onSelectDay: (key: string) => void
  /** 点日历格空白处 → 新增该日安排（弹窗由调用方挂载）。仅桌面端：手机端点格子一律开当日抽屉，新增走抽屉里的「＋新增」 */
  onOpenAdd: (key: string) => void
  /** 事件级动作（详情 / 勾完成 / 右键菜单）：整包传给格子与事件行，不再三层逐项透传 */
  eventActions: CalendarEventActions
  /**
   * 点某天是否会走「当日抽屉」：缩略模式的议程行、窄面板（紧凑档）的格子都是
   * 「点天=看这一天」，宽档完整日历才是「点空白=新增」。调用方据此决定 onSelectDay 的去向。
   * （旧名 onCompactChange 只覆盖了密度一半：缩略模式下密度可能仍是 wide，点天照样要开抽屉。）
   */
  onDaySheetModeChange?: (openSheet: boolean) => void
}

/** 空日的事件列表常量：`?? []` 每次渲染都造新数组，会让 DayCell 的 memo 恒失效 */
const NO_EVENTS: CalendarEvent[] = []

/** 大日历面板：月份切换 + 统计 + 两种形态——
 *  · **缩略模式（默认）** 月度议程：只列本月有安排的日子，一天一行（见 MonthAgenda）
 *  · **完整日历** 周一起点 7 列网格 + 事件行 + 悬停摘要（见 DayCell / DayEventRow）
 *  纯展示受控组件：视图月与数据都在 HomePage，本组件不 own 取数、不 own 弹窗；
 *  展开/收起只是本组件的视图态，不触发任何请求。 */
export function CalendarPanel({
  today,
  view,
  onShiftMonth,
  onGoToday,
  eventsByDay,
  stats,
  loading,
  onSelectDay,
  onOpenAdd,
  eventActions,
  onDaySheetModeChange,
}: Props) {
  const [selected, setSelected] = useState(today)
  // 视图形态：默认缩略（议程），点「完整日历」才展开 7 列网格。
  // 宽屏下完整网格要 6 行 × ~208px ≈ 1250px，而一个月往往只有八九天有安排——
  // 首屏交给「有我日程的那几天」，空日不再用整屏空白换注意力。
  const [expanded, setExpanded] = useState(false)
  // 跨零点跟随：useState(today) 只取初值，长开页面跨天后默认高亮会冻结在昨天。
  // today 是 HomePage useToday 的 dateKey（跨天才换引用），这里仅当用户没有
  // 选中别的日子（仍停在旧今天或更早）时跟着挪到新今天，不覆盖用户选择。
  useEffect(() => {
    setSelected((prev) => (prev <= today ? today : prev))
  }, [today])
  // 内容密度（每格几行、放不给放副标题）与每格最多行数，全部按**面板实测净宽**
  // 判定，不看视口：AI 助手并排让位后面板净宽比视口窄数百像素，视口量不到它——
  // 以前只在「最多几行」上按净宽、内容形态仍按视口，于是并排 / 分屏时日历在
  // ~90px 宽的格子里硬塞五行卡片（每行只剩一两个字）。阈值见 calendar-density.ts。
  const [sectionRef, sectionWidth] = useElementWidth<HTMLElement>()
  // 手机视口一律紧凑档：手机上面板必然窄，且「点格子开当日抽屉」是手机唯一的
  // 详情入口（格子只有 ~50px 宽，事件行放不下也点不准）。宽视口下再按净宽分三档。
  const isPhone = useMediaQuery('(max-width: 760px)')
  const density = isPhone ? 'compact' : densityForWidth(sectionWidth, 'wide')
  const maxRows = maxRowsForWidth(sectionWidth)
  const compact = density === 'compact'
  // 缩略模式下「点天」也是看这一天：密度可能是 wide（议程行不挤）但交互仍是开抽屉
  useEffect(() => {
    onDaySheetModeChange?.(compact || !expanded)
  }, [compact, expanded, onDaySheetModeChange])

  // 视图月网格按年月记忆：`cell` 对象身份稳定，DayCell 的 memo 才有意义
  const cells = useMemo(() => buildMonthGrid(view.year, view.month), [view.year, view.month])
  // 缩略模式只保留本月有安排的日子（空日不出行）
  const agendaDays = useMemo(() => monthAgendaDays(view.year, view.month, eventsByDay), [view.year, view.month, eventsByDay])
  const daysInMonth = useMemo(() => new Date(view.year, view.month + 1, 0).getDate(), [view.year, view.month])
  const quietDays = daysInMonth - agendaDays.length

  const pickDay = useCallback(
    (key: string) => {
      setSelected(key)
      onSelectDay(key)
    },
    [onSelectDay],
  )

  return (
    <section ref={sectionRef} className={`${PANEL} @container`}>
      {/* 头部：月份导航 + 统计。窄面板（助手并排 / 分屏 / 手机）下统计整行下沉并
          两端对齐，不再挤在月份右侧换来换去地折行 */}
      <div className="flex flex-wrap items-center gap-2 px-4 pb-3 pt-4 @max-[560px]:gap-x-1.5 @max-[560px]:px-3 @max-[560px]:pt-3">
        <button type="button" className={BTN_ICON} onClick={() => onShiftMonth(-1)} title="上个月" aria-label="上个月">
          <ChevronLeft className="h-3.5 w-3.5" />
        </button>
        <button type="button" className={BTN_ICON} onClick={() => onShiftMonth(1)} title="下个月" aria-label="下个月">
          <ChevronRight className="h-3.5 w-3.5" />
        </button>
        <div className="text-[16px] font-semibold tracking-[-0.01em]">
          {view.month + 1} 月<span className="ml-[7px] text-[12px] font-normal text-muted-foreground">{view.year}</span>
        </div>
        <button type="button" className={BTN} onClick={onGoToday} title="回到今天">
          今天
        </button>
        {/* 形态切换：默认缩略（只看有安排的日子），点开展开完整月历 */}
        <button
          type="button"
          className={cn(BTN, 'gap-1')}
          aria-pressed={expanded}
          onClick={() => setExpanded((v) => !v)}
          title={expanded ? '收起完整日历，只看有安排的日子' : '展开完整月历（含没有安排的日子）'}
        >
          {expanded ? <ChevronUp className="h-3.5 w-3.5" /> : <CalendarDays className="h-3.5 w-3.5" />}
          {expanded ? '收起' : '完整日历'}
        </button>

        {/* flex-wrap：三项统计各带 whitespace-nowrap，极窄时宁可折成两行也不横向溢出 */}
        <div className="ml-auto flex flex-wrap gap-x-4 gap-y-[2px] text-[11.5px] whitespace-nowrap text-muted-foreground @max-[560px]:ml-0 @max-[560px]:w-full @max-[560px]:justify-between @max-[560px]:gap-x-2 @max-[560px]:text-[11px]">
          <span className="flex items-baseline gap-1">
            今日 <b className="tabular-nums font-semibold text-status-red">{stats.today}</b> 件
          </span>
          <span>
            7 日内 <b className="tabular-nums font-semibold text-foreground">{stats.deadline_in_7days}</b> 件到期
          </span>
          <span>
            本月 <b className="tabular-nums font-semibold text-foreground">{stats.month_court}</b> 个庭
          </span>
        </div>
      </div>

      <div className="relative">
        {expanded ? (
          <>
            {/* 星期标题（周一起点） */}
            <div className="grid grid-cols-7 border-b border-border px-2.5">
              {WEEKDAYS.map((w, i) => (
                <span key={w} className={cn('py-[7px] text-center text-[10.5px] text-muted-foreground', i >= 5 && 'text-muted-foreground/60')}>
                  {w}
                </span>
              ))}
            </div>

            {/* 日期网格：行数按需自适应，避免切月时高度抖动 */}
            <div className="grid grid-cols-7 px-2.5 py-1 [&>div:nth-last-child(-n+7)]:border-b-0">
              {cells.map((cell) => (
                <DayCell
                  key={cell.key ?? `blank-${cell.day}`}
                  cell={cell}
                  today={today}
                  selected={cell.key === selected}
                  events={cell.key ? (eventsByDay[cell.key] ?? NO_EVENTS) : NO_EVENTS}
                  maxRows={maxRows}
                  density={density}
                  onPick={pickDay}
                  onOpenAdd={onOpenAdd}
                  actions={eventActions}
                />
              ))}
            </div>
          </>
        ) : agendaDays.length > 0 ? (
          <>
            <MonthAgenda
              days={agendaDays}
              today={today}
              selected={selected}
              eventsByDay={eventsByDay}
              density={density}
              onPick={pickDay}
              actions={eventActions}
            />
            {/* 交代「剩下的日子是空的」，而不是让用户怀疑数据没拉到 */}
            {quietDays > 0 && (
              <div className="px-4 pt-1 pb-2 text-[10.5px] text-muted-foreground">本月其余 {quietDays} 天无安排</div>
            )}
          </>
        ) : loading ? (
          // 首次载入就「还没有安排」会和 loading 遮罩同屏打架（半透明遮罩下两句叠在一起），
          // 先占一段空白让遮罩有地方呆，载入完再决定空态
          <div className="h-[140px]" />
        ) : (
          <div className="flex flex-col items-center gap-1.5 px-4 py-[44px] text-center">
            <span className="text-[12.5px] text-muted-foreground">{view.month + 1} 月还没有安排</span>
            <button
              type="button"
              className="cursor-pointer text-[11.5px] text-secondary-foreground underline underline-offset-2 hover:text-foreground"
              onClick={() => setExpanded(true)}
            >
              打开完整日历
            </button>
          </div>
        )}

        {loading && (
          <div className="absolute inset-0 grid place-items-center rounded-b-[14px] bg-card/60 text-[12px] text-muted-foreground">
            正在载入日程…
          </div>
        )}
      </div>

      {/* 图例（窄面板允许折行，不横向溢出） */}
      <div className="flex flex-wrap gap-x-[18px] gap-y-[3px] px-4 pb-[13px] text-[10.5px] text-muted-foreground @max-[560px]:px-3">
        <span className="flex items-center gap-1.5">
          <i className="h-[7px] w-[7px] flex-none rounded-full bg-status-red" />
          紧要 · 庭期 / 期限
        </span>
        <span className="flex items-center gap-1.5">
          <i className="h-[7px] w-[7px] flex-none rounded-full bg-input" />
          常规 · 日程 / 跟进
        </span>
        <span className="flex items-center gap-1.5">
          <i className="flex h-[11px] w-[11px] flex-none items-center justify-center rounded-full border-[1.5px] border-foreground bg-foreground text-background">
            <Check className="h-[7px] w-[7px]" strokeWidth={3} />
          </i>
          已完成
        </span>
      </div>
    </section>
  )
}
