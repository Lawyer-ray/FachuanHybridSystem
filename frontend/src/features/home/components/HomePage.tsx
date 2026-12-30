import { useCallback, useMemo, useState } from 'react'
import { keepPreviousData, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link, useNavigate } from 'react-router'

import { calendarKeys, fetchCalendarMonth } from '../api'
import { formatCN, formatWeekdayCN, parseKey } from '../domain'
import { useEventActions } from '../hooks/use-event-actions'
import { CalendarPanel, type CalendarView } from './CalendarPanel'
import { EventContextMenu } from './EventContextMenu'
import { EventDetailDialog } from './EventDetailDialog'
import { materialPrepDetail, tools } from '@/app/paths'
import { useToday } from '@/hooks/use-today'
import { todayKey } from '@/lib/date'
import { errMessage } from '@/lib/errors'
import { ErrorBlock } from '@/components/shared/AsyncState'
import { InboxCard } from './InboxCard'
import { QuickAdd } from './QuickAdd'
import { PendingIntakeCard } from '@/features/payment-intake'
import { PendingInvoicesCard } from '@/features/invoice-intake'
import { AutomationReportsCard } from '@/features/automation-report'
import { CardHead } from '@/components/shared/CardHead'
import { PANEL } from '@/components/shared/panel-styles'
import { PendingSyncButton } from './PendingSyncButton'
import { TodayCard } from './TodayCard'
import { AddReminderDialog } from './AddReminderDialog'
import { DaySheet } from './DaySheet'
import type { InboxItem } from '../types'

/** 点新增时的默认时刻：点今天取"现在"，点其他日期取 09:00 */
function defaultTimeFor(day: string, today: string): string {
  if (day !== today) return '09:00'
  const now = new Date()
  return `${String(now.getHours()).padStart(2, '0')}:${String(now.getMinutes()).padStart(2, '0')}`
}

/**
 * 日历查询的重试口径：重试 2 次，间隔 0.8s → 1.6s（封顶 3s）。
 *
 * 首页首屏只有日历这一路实时数据，而它偶发瞬时失败（vite 代理到后端的连接被掐、
 * 后端重启窗口）——那时一次抖动就会把整块日历换成红条，律师以为系统坏了。留两次
 * 重试：抖动在 3s 内自愈，真故障也只是晚 3s 报错。
 */
const CALENDAR_RETRY = 2
const calendarRetryDelay = (attempt: number) => Math.min(800 * 2 ** attempt, 3000)

/**
 * 日历拉取失败时给律师看的话。**故意不把 error 对象交给 ErrorBlock**：
 * ky 的 NetworkError 的 message 原文是
 * `Request failed due to a network error: GET http://…/reminders/calendar?year=…`
 * （errMessage 只把人话化 HTTPError / TimeoutError），直接透传就会把一条带端口的
 * 英文请求串怼到首页顶部。横条只负责说「读不到、会自愈」，不说请求细节。
 */
const CALENDAR_ERROR_TEXT = '日历暂时读不到，稍后会自动刷新'

/**
 * 首页 · 今日工作台。
 * 布局：左栏（大日历 + 小工具入口卡）、右栏（今日 + 待处理），窄屏单列。
 *
 * 日历视图月（view）在这里持有：CalendarPanel 只负责展示，切月由 view 变化
 * 驱动 useQuery 真正请求那个月——此前视图月困在 CalendarPanel 内部，翻月
 * 永远是空日历。今日相关数据（统计 / 今日卡 / 抽屉）固定用「今天所在月」
 * 的查询；view 与今天同月时两个 query 共享同一个 key，react-query 自动去重。
 */
export function HomePage() {
  const queryClient = useQueryClient()
  // useToday 跨零点自动重算：整夜不关的工作台不会把「今天」冻结在昨天
  const todayDate = useToday()
  const today = useMemo(() => todayKey(todayDate), [todayDate])
  // 当日抽屉的开关口径：**点某天 = 看这一天**。两个来源：手机视口 / 面板被助手并排、
  // 分屏压窄（紧凑档），或日历处于缩略模式（议程行本来就没有「空白格」可点新增）。
  // 以前按视口 760px 判，助手并排把日历压到 ~80px 宽时视口仍很宽，格子里只剩
  // 一两个字的标题、点开却是「新增」弹窗，看不到该日详情；缩略模式同理。
  // 口径由 CalendarPanel 算好回传（密度见 calendar-density.ts），这里不重复判断。
  const [calendarSheetMode, setCalendarSheetMode] = useState(false)
  const [sheetDay, setSheetDay] = useState<string | null>(null)
  // 新增安排弹窗（day=null 关闭）；由日历空白格与手机抽屉「＋新增」共同打开
  const [adding, setAdding] = useState<{ day: string; time: string } | null>(null)

  const todayParts = useMemo(() => {
    const d = parseKey(today)
    return { year: d.getFullYear(), month: d.getMonth() + 1 } // month 为 1-based（后端 calendar 接口契约）
  }, [today])
  // 日历视图月：0-based（JS Date 口径，与 CalendarPanel 的 buildMonthGrid / 头部显示一致）。
  // 注意别把上面 1-based 的 todayParts 直接当 view 用——两者差 1，混用会把 9 月渲染成 10 月。
  const [view, setView] = useState<CalendarView>(() => {
    const d = parseKey(today)
    return { year: d.getFullYear(), month: d.getMonth() }
  })

  /* 视图月日历（CalendarPanel 渲染 + 手机抽屉数据源）；今日月日历（统计 + 今日卡）。
     后端 month 参数是 1-based：view 的 0-based 月在查询边界 +1；view 与今天同月时
     两个 query key 相同，react-query 自动去重为一次请求。 */
  const viewQuery = useQuery({
    queryKey: calendarKeys.month(view.year, view.month + 1),
    queryFn: () => fetchCalendarMonth(view.year, view.month + 1),
    staleTime: 60_000,
    placeholderData: keepPreviousData, // 切月时保留上月格子，避免整版闪空
    retry: CALENDAR_RETRY,
    retryDelay: calendarRetryDelay,
  })
  const todayQuery = useQuery({
    queryKey: calendarKeys.month(todayParts.year, todayParts.month),
    queryFn: () => fetchCalendarMonth(todayParts.year, todayParts.month),
    staleTime: 60_000,
    // 同一个后端接口、同一次抖动：重试口径与视图月查询保持一致，否则左侧日历还在
    // 自愈，右上「今日」已经先弹出错误行
    retry: CALENDAR_RETRY,
    retryDelay: calendarRetryDelay,
  })

  const viewEventsByDay = useMemo(() => viewQuery.data?.days ?? {}, [viewQuery.data])
  const todayEventsByDay = useMemo(() => todayQuery.data?.days ?? {}, [todayQuery.data])
  // 统计失败时这里仍是 0 兜底，但不再被当成真数据展示：问候行与今日卡
  // 在 todayQuery.isError 时改渲染错误占位（stats 只剩 CalendarPanel 头部在消费）
  const stats = useMemo(
    () => todayQuery.data?.stats ?? { today: 0, today_done: 0, deadline_in_7days: 0, month_court: 0 },
    [todayQuery.data],
  )
  // 后端已按「时间升序 + 紧要排前」排好，直接取
  const todayEvents = useMemo(() => todayEventsByDay[today] ?? [], [todayEventsByDay, today])

  const invalidateCalendar = useCallback(() => {
    void queryClient.invalidateQueries({ queryKey: calendarKeys.all })
  }, [queryClient])

  /* 事件级动作整包（详情弹窗 / 勾完成 / 删除 / 右键菜单）：见 hooks/use-event-actions.ts。
     快照保鲜按「视图月 + 今天月」两张日历一起查同 id——**不是**再查一次日历：
     从今日卡打开详情而视图月在别的月时，只传 viewEventsByDay 会找不到同 id，
     弹窗停在旧完成态。两查询同月时 key 相同、数据一致，今日月覆盖同键无副作用。 */
  const detailEventsByDay = useMemo(
    () => ({ ...viewEventsByDay, ...todayEventsByDay }),
    [viewEventsByDay, todayEventsByDay],
  )
  const { detail, closeDetail, ctxMenu, closeCtxMenu, openEvent, openCase, toggleComplete, deleteEvent, eventActions } =
    useEventActions(detailEventsByDay)

  const openAddDialog = useCallback(
    (day: string) => {
      setAdding({ day, time: defaultTimeFor(day, today) })
    },
    [today],
  )

  /* 日历点某天：缩略模式 / 窄日历开当日抽屉，宽档完整日历只高亮 */
  const handleSelectDay = useCallback((key: string) => {
    if (calendarSheetMode) setSheetDay(key)
  }, [calendarSheetMode])

  // 材料包 / 已转过的消息 → 直接进材料预处理的详情页。
  // 用 navigate 做 SPA 跳转，别用 window.location.assign（那是整页刷新，
  // 既丢状态也播不了过渡动画）。
  const navigate = useNavigate()
  const goPack = useCallback(
    (id: number) => {
      // 带 ?stage=todo：目标是材料包详情，不带 stage 时详情路由会回落成
      // 「收件箱」，打开瞬间先渲染一帧收件箱列表再被阅读器盖住（闪一下）。
      void navigate(`${materialPrepDetail(id)}?stage=todo`)
    },
    [navigate],
  )

  /* 收件箱点行：**不再跳收件箱列表**。
   *
   * 只有材料包（含早转过的消息）直接进阅读器——那时进去就是要看文档。
   * 其余全部就地展开（由 InboxCard 自己管展开态）：一张网告知书、判决书送达、
   * 邮件绝大多数是纯通知，读正文/下附件在侧栏里一步就能完成；而此前一律平转到
   * /material-prep，用户以为在看详情，落地却是一屏 300+ 条同质消息，还得靠标题
   * 再找一遍——法院送达里五条都叫「Attached Image」时根本无法区分。
   * 要横向浏览时走「查看全部」（CardHead 的 moreHref）。 */
  const handleInboxOpen = useCallback(
    (item: InboxItem) => {
      if (item.packId != null) goPack(item.packId)
    },
    [goPack],
  )

  const shiftMonth = useCallback((delta: number) => {
    setView((v) => {
      const m = v.month + delta
      if (m < 0) return { year: v.year - 1, month: 11 }
      if (m > 11) return { year: v.year + 1, month: 0 }
      return { year: v.year, month: m }
    })
  }, [])

  const goToday = useCallback(() => {
    const d = parseKey(today)
    setView({ year: d.getFullYear(), month: d.getMonth() }) // 0-based（JS Date 口径）
  }, [today])

  return (
    <>
      {/* 导航栏由 AppShell 常驻；入场过渡挂在 main 上，换页重挂才播一次。
          @container：布局断点改量 main 的净宽——Bot 并排让位（padding-right）
          后视口断点量不到被吃掉的宽度，会把日历挤成窄条（详见 AppShell 并排注释） */}
      <main className="app-page-enter @container mx-auto max-w-[1920px] px-6 pt-[26px] pb-20 min-[1280px]:px-8 max-[760px]:px-[14px] max-[760px]:pt-[18px]">
        {/* 问候 + 快速记一笔 */}
        <div className="mb-5 flex flex-wrap items-end gap-[18px]">
          <div className="min-w-0">
            <h1 className="text-hero leading-[1.2] font-bold tracking-[-0.025em] max-[760px]:text-display">
              {formatCN(parseKey(today))}{' '}
              <span className="text-title font-normal text-secondary-foreground max-[760px]:text-lead">
                {formatWeekdayCN(parseKey(today))}
              </span>
            </h1>
            <div className="mt-[3px] text-small text-secondary-foreground">
              {todayQuery.isError ? (
                /* 统计拉不到就不给全 0 假象：一行小标 + 重试出口（详见今日卡错误行） */
                <span className="text-destructive">
                  今日统计加载失败
                  <button
                    type="button"
                    className="ml-1.5 cursor-pointer underline underline-offset-3"
                    onClick={() => void todayQuery.refetch()}
                  >
                    重试
                  </button>
                </span>
              ) : (
                <>
                  今天 <b className="font-semibold text-status-red-fg">{stats.today}</b> 件事 ·{' '}
                  <b className="font-semibold text-status-red-fg">{stats.deadline_in_7days}</b> 件紧要事项 7 日内到期 ·
                  本月还有 <b className="font-semibold">{stats.month_court}</b> 个庭期
                </>
              )}
            </div>
          </div>
          <QuickAdd onAdded={invalidateCalendar} />
        </div>

        {/* 双栏阈值按容器净宽（960：平板横屏 1138×615 实测净宽 1074，原 1200 断点下
            整页 2229px、要滑三屏半）。右栏宽度分两档（2026-12-26 平板实测：340px 时
            左栏只剩 710、四列工具卡每张仅 160px 太窄）：
            · 960–1200（平板）→ 280px：左栏 770、四张卡各 ~175px
            · ≥1200（桌面）→ 340px：保持原样
            右栏（今日/机器人/待认领/收件箱）在 280 下标题行不折行、条目正常省略。
            助手并排让位后净宽不足 960 才回落单栏。 */}
        <div className="grid grid-cols-1 items-start gap-6 @min-[960px]:grid-cols-[minmax(0,1fr)_280px] @min-[1200px]:grid-cols-[minmax(0,1fr)_340px]">
          {/* 左：日历。@container 让日历密度按本栏宽度自适应 */}
          <div className="@container min-w-0">
            {viewQuery.isError ? (
              /* 视图月拉取失败：整块日历换错误条（占位旧数据/空格子都会被误读成「没安排」）。
                 竖直留白与日历卡相当，避免错误条把下方工具坞顶上去了 */
              <ErrorBlock
                // 固定人话文案（理由见 CALENDAR_ERROR_TEXT）：不显示原始 URL / 方法
                error={CALENDAR_ERROR_TEXT}
                retryText="重试"
                // 重试 = 失效整个日历域：同一接口的「今日」与统计一起重取，
                // 不只补视图月那一张卡
                onRetry={invalidateCalendar}
                className="rounded-panel px-5 py-[90px] text-body"
              />
            ) : (
              <CalendarPanel
                today={today}
                view={view}
                onShiftMonth={shiftMonth}
                onGoToday={goToday}
                eventsByDay={viewEventsByDay}
                stats={stats}
                loading={viewQuery.isLoading}
                onSelectDay={handleSelectDay}
                onOpenAdd={openAddDialog}
                eventActions={eventActions}
                // 交互口径回传：缩略模式 / 窄日历 = 点天开当日抽屉，宽档完整日历 = 点空白新增
                onDaySheetModeChange={setCalendarSheetMode}
              />
            )}
            {/* 快捷工具已集中到 /tools（四张卡在首页平板宽下已挤不开）；首页只留一张紧凑入口卡 */}
            <Link
              to={tools()}
              className={`${PANEL} mt-5 flex flex-wrap items-center gap-x-2 gap-y-0.5 px-4 py-3 text-left no-underline transition-colors hover:border-input hover:bg-secondary/40`}
            >
              <b className="text-body font-semibold text-foreground">小工具</b>
              <span className="min-w-0 flex-1 truncate text-meta text-muted-foreground">
                法院短信 · 文书转换 · 文档解析 · 续封申请书 · 查企业 · 身份证合并 · 利冲检查
              </span>
              <span className="flex-none text-meta text-secondary-foreground underline underline-offset-2">
                打开小工具 →
              </span>
            </Link>
          </div>

          {/* 右：今日 + 待处理 */}
          <div className="flex min-w-0 flex-col gap-5">
            <TodayCard
              events={todayEvents}
              loading={todayQuery.isLoading}
              error={todayQuery.isError ? errMessage(todayQuery.error, '今日安排加载失败') : null}
              onRetry={() => void todayQuery.refetch()}
              onOpenEvent={openEvent}
              onToggleComplete={toggleComplete}
            />
            {/* 机器人汇报：所有自动化机器人当天的结果，一行一台。自己拉数据，**不参与**
                上面那套 loading / error 判断（无汇报、加载中、失败都整块不渲染）。
                位置在「今日」之下、「待认领」之上：先看人今天要做什么，再看机器
                替人做成了什么、哪里挂了。 */}
            <AutomationReportsCard />
            {/* 待认领（款项 + 发票）：财务给我发了东西、等我确认，比消息优先级高，放收件箱之上。

                **一个外壳两张卡内容**（用户要求"节约空间"）：外层 section + CardHead 由
                首页提供，两个 feature 各自以 bare 模式只渲染内容区与自己的分组标题。
                这样两个 feature 互不 import（守住 feature 隔离），视觉上却是一张卡。

                常驻渲染（无待办时显示空态）——用户要求每次进首页都能看到。 */}
            <section className={`${PANEL} overflow-hidden`}>
              {/* 同步按钮放卡头右上：卡变空态时这里是唯一能主动拉取新到账/发票的出口，
                  否则用户只能等后台定时任务或绕去收件箱页点同步。 */}
              <CardHead title="待认领" action={<PendingSyncButton />} />
              <PendingIntakeCard bare />
              <PendingInvoicesCard bare />
            </section>
            <InboxCard onOpen={handleInboxOpen} onOpenPack={goPack} />
          </div>
        </div>
      </main>

      {/* 手机端当日安排抽屉 */}
      <DaySheet
        day={sheetDay}
        today={today}
        events={sheetDay ? (viewEventsByDay[sheetDay] ?? []) : []}
        onClose={() => setSheetDay(null)}
        onOpenEvent={openEvent}
        onToggleComplete={toggleComplete}
        onAdd={() => sheetDay && openAddDialog(sheetDay)}
      />

      {/* 新增安排弹窗：日历空白格 / 手机抽屉「＋新增」共用 */}
      <AddReminderDialog
        day={adding?.day ?? null}
        defaultTime={adding?.time ?? '09:00'}
        onClose={() => setAdding(null)}
        onSaved={invalidateCalendar}
      />

      {/* 事件详情弹窗：日历格 / 手机抽屉 / 今日卡共用（z-[130]，叠在 z-61 的抽屉之上）。
          编辑保存后 invalidate 重取日历（事件可能挪了日子 / 月份） */}
      <EventDetailDialog
        event={detail}
        onClose={closeDetail}
        onSaved={invalidateCalendar}
        onOpenCase={openCase}
        onToggleComplete={toggleComplete}
        onDelete={deleteEvent}
      />

      {/* 日历事件右键快捷菜单（标记完成 / 删除） */}
      <EventContextMenu
        target={ctxMenu}
        onClose={closeCtxMenu}
        onToggleComplete={toggleComplete}
        onDelete={deleteEvent}
      />
    </>
  )
}
