// @vitest-environment jsdom
/**
 * CalendarPanel 日历格交互 dom 测试（jsdom）。
 *
 * 用 matchMedia 替身切断点。覆盖手机端（≤760px）「点格子任意位置 = 选中该日开抽屉、
 * 绝不打开新增」与格内标题列表；桌面端「点空白新增 / 点事件行开详情 / 点勾选只切完成态」。
 * 手机端修复背景：以前事件在手机上只是不可交互的圆点，点圆点穿透成新增弹窗，详情永远开不了。
 */
import { fireEvent, render, screen, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { CalendarEvent } from '../api'
import { CalendarPanel } from './CalendarPanel'

function installMatchMedia(matches: Record<string, boolean>) {
  window.matchMedia = vi.fn((q: string) => ({
    matches: matches[q] ?? false,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  })) as unknown as typeof window.matchMedia
}

function ev(p: Partial<CalendarEvent> = {}): CalendarEvent {
  return {
    id: 1,
    kind: 'court',
    kind_label: '庭期',
    title: '张三诉李四合同纠纷开庭',
    content: '开庭',
    day: '2026-10-16',
    time: '09:30',
    time_range: '',
    place: '第三法庭',
    person: '',
    case_no: '',
    hearing_type: '',
    target_type: '案件',
    target_name: '张三诉李四合同纠纷',
    case_id: 7,
    is_today: true,
    is_overdue: false,
    is_completed: false,
    reminder_type: 'hearing',
    members: 1,
    member_ids: [1],
    can_delete: true,
    can_edit: false,
    ...p,
  }
}

const STATS = { today: 1, today_done: 0, deadline_in_7days: 1, month_court: 3 }

function renderPanel(events: CalendarEvent[], opts: { expanded?: boolean } = {}) {
  const handlers = {
    onShiftMonth: vi.fn(),
    onGoToday: vi.fn(),
    onSelectDay: vi.fn(),
    onOpenAdd: vi.fn(),
    onDaySheetModeChange: vi.fn(),
  }
  // 事件级动作以整包传入（CalendarPanel 不再逐项透传）
  const eventActions = {
    onOpenEvent: vi.fn(),
    onToggleComplete: vi.fn(),
    onEventContextMenu: vi.fn(),
  }
  const utils = render(
    <CalendarPanel
      today="2026-10-16"
      view={{ year: 2026, month: 9 }}
      eventsByDay={{ '2026-10-16': events }}
      stats={STATS}
      loading={false}
      {...handlers}
      eventActions={eventActions}
    />,
  )
  // 默认是缩略模式（月度议程）；网格相关的断言先点「完整日历」展开成 7 列网格
  if (opts.expanded) fireEvent.click(screen.getByRole('button', { name: '完整日历' }))
  return { ...handlers, ...eventActions, ...utils }
}

/** 紧凑档格内标题列表（纯展示块；不能按 aria-hidden 找——lucide 图标 svg 也带 aria-hidden） */
function mobileTitleList(cell: HTMLElement): HTMLElement {
  const list = cell.querySelector<HTMLElement>('[data-calendar-compact-titles]')
  if (!list) throw new Error('手机端标题列表未渲染')
  return list
}

describe('CalendarPanel 手机断点（≤760px）', () => {
  beforeEach(() => installMatchMedia({ '(max-width: 760px)': true }))

  it('点有安排的格子 = 选中该日（调用方开抽屉），绝不打开新增', () => {
    const { onSelectDay, onOpenAdd, onOpenEvent } = renderPanel([ev()], { expanded: true })
    const cell = screen.getByRole('button', { name: '16 日，1 个安排，点按查看该日安排' })

    fireEvent.click(cell)
    expect(onSelectDay).toHaveBeenCalledWith('2026-10-16')
    expect(onOpenAdd).not.toHaveBeenCalled()
    expect(onOpenEvent).not.toHaveBeenCalled()

    // 点在标题行上同样只是选中（标题是纯展示，整格一个点击目标）
    fireEvent.click(within(mobileTitleList(cell)).getByText('张三诉李四合同纠纷开庭'))
    expect(onSelectDay).toHaveBeenCalledTimes(2)
    expect(onOpenAdd).not.toHaveBeenCalled()
  })

  it('点没有安排的格子也只是选中，不新增（新增走抽屉里的「＋新增」）', () => {
    const { onSelectDay, onOpenAdd } = renderPanel([], { expanded: true })
    fireEvent.click(screen.getByRole('button', { name: '15 日，点按查看该日安排' }))
    expect(onSelectDay).toHaveBeenCalledWith('2026-10-15')
    expect(onOpenAdd).not.toHaveBeenCalled()
  })

  it('格子里直接显示事项标题，最多 2 条、余下折叠成 +N', () => {
    // content 与 title 保持一致：本用例只验「最多 2 条 + 折叠」，
    // 不掺入标题取值逻辑（cardTitle 对非庭期是 content 优先）
    renderPanel(
      [
        ev({ id: 1, title: '第一件', content: '第一件', member_ids: [1] }),
        ev({ id: 2, title: '第二件', content: '第二件', member_ids: [2], kind: 'meeting' }),
        ev({ id: 3, title: '第三件', content: '第三件', member_ids: [3] }),
      ],
      { expanded: true },
    )
    const cell = screen.getByRole('button', { name: '16 日，3 个安排，点按查看该日安排' })
    const list = within(mobileTitleList(cell))
    expect(list.getByText('第一件')).toBeTruthy()
    expect(list.getByText('第二件')).toBeTruthy()
    expect(list.queryByText('第三件')).toBeNull()
    expect(list.getByText('+1')).toBeTruthy()
  })

  it('键盘 Enter 只选中，不新增', () => {
    const { onSelectDay, onOpenAdd } = renderPanel([ev()], { expanded: true })
    fireEvent.keyDown(screen.getByRole('button', { name: '16 日，1 个安排，点按查看该日安排' }), { key: 'Enter' })
    expect(onSelectDay).toHaveBeenCalledWith('2026-10-16')
    expect(onOpenAdd).not.toHaveBeenCalled()
  })
})

describe('CalendarPanel 桌面断点', () => {
  beforeEach(() => installMatchMedia({}))

  it('点格子空白处 → 新增该日安排', () => {
    const { onSelectDay, onOpenAdd } = renderPanel([ev()], { expanded: true })
    fireEvent.click(screen.getByRole('button', { name: '16 日，1 个安排，回车新增该日安排' }))
    expect(onOpenAdd).toHaveBeenCalledWith('2026-10-16')
    expect(onSelectDay).not.toHaveBeenCalled()
  })

  it('点事件行 → 打开详情，不新增', () => {
    const { onOpenEvent, onOpenAdd, container } = renderPanel([ev()], { expanded: true })
    const row = container.querySelector<HTMLElement>('[data-calendar-event="1"]')
    if (!row) throw new Error('事件行未渲染')
    fireEvent.click(row)
    expect(onOpenEvent).toHaveBeenCalledTimes(1)
    expect(onOpenEvent.mock.calls[0]?.[0]).toMatchObject({ id: 1 })
    expect(onOpenAdd).not.toHaveBeenCalled()
  })

  it('点事件行首的勾选 → 只切换完成态，不开详情也不新增', () => {
    const { onToggleComplete, onOpenEvent, onOpenAdd } = renderPanel([ev()], { expanded: true })
    fireEvent.click(screen.getByRole('button', { name: '标记为完成' }))
    expect(onToggleComplete).toHaveBeenCalledTimes(1)
    expect(onOpenEvent).not.toHaveBeenCalled()
    expect(onOpenAdd).not.toHaveBeenCalled()
  })

  it('右键事件行 → onEventContextMenu 带上事件与光标坐标，且不开详情不新增', () => {
    const { onEventContextMenu, onOpenEvent, onOpenAdd, container } = renderPanel([ev()], { expanded: true })
    const row = container.querySelector<HTMLElement>('[data-calendar-event="1"]')
    if (!row) throw new Error('事件行未渲染')
    fireEvent.contextMenu(row, { clientX: 321, clientY: 222 })
    expect(onEventContextMenu).toHaveBeenCalledTimes(1)
    expect(onEventContextMenu.mock.calls[0]?.[0]).toMatchObject({ id: 1 })
    expect(onEventContextMenu.mock.calls[0]?.[1]).toEqual({ x: 321, y: 222 })
    expect(onOpenEvent).not.toHaveBeenCalled()
    expect(onOpenAdd).not.toHaveBeenCalled()
  })

  it('键盘 Enter = 选中 + 新增', () => {
    const { onSelectDay, onOpenAdd } = renderPanel([], { expanded: true })
    fireEvent.keyDown(screen.getByRole('button', { name: '15 日，回车新增该日安排' }), { key: 'Enter' })
    expect(onSelectDay).toHaveBeenCalledWith('2026-10-15')
    expect(onOpenAdd).toHaveBeenCalledWith('2026-10-15')
  })
})

describe('CalendarPanel 缩略模式（默认形态：月度议程）', () => {
  beforeEach(() => installMatchMedia({}))

  it('只列出本月有安排的日子，空日不出行', () => {
    renderPanel([ev({ day: '2026-10-16' })])
    expect(screen.getByRole('button', { name: '16 日，1 个安排，查看该日全部' })).toBeTruthy()
    // 没有安排的 15 日不该出现（这就是缩略模式要省掉的那部分）
    expect(screen.queryByRole('button', { name: /^15 日/ })).toBeNull()
    // …但要交代「其余是空的」，否则用户会以为数据没拉到
    expect(screen.getByText('本月其余 30 天无安排')).toBeTruthy()
  })

  it('点日期块 = 看这一天（调用方据此开当日抽屉），不弹新增', () => {
    const { onSelectDay, onOpenAdd } = renderPanel([ev()])
    fireEvent.click(screen.getByRole('button', { name: '16 日，1 个安排，查看该日全部' }))
    expect(onSelectDay).toHaveBeenCalledWith('2026-10-16')
    expect(onOpenAdd).not.toHaveBeenCalled()
  })

  it('点事件行 = 打开详情，且不连带选中该日', () => {
    const { onOpenEvent, onSelectDay, container } = renderPanel([ev()])
    const row = container.querySelector<HTMLElement>('[data-calendar-event="1"]')
    if (!row) throw new Error('议程事件行未渲染')
    fireEvent.click(row)
    expect(onOpenEvent).toHaveBeenCalledTimes(1)
    expect(onOpenEvent.mock.calls[0]?.[0]).toMatchObject({ id: 1 })
    expect(onSelectDay).not.toHaveBeenCalled()
  })

  it('点事件行首勾选 = 只切完成态（不开详情、不选中）', () => {
    const { onToggleComplete, onOpenEvent, onSelectDay } = renderPanel([ev()])
    fireEvent.click(screen.getByRole('button', { name: '标记为完成' }))
    expect(onToggleComplete).toHaveBeenCalledTimes(1)
    expect(onOpenEvent).not.toHaveBeenCalled()
    expect(onSelectDay).not.toHaveBeenCalled()
  })

  it('一天超过 3 条时折叠成「还有 N 条」，点它 = 看这一天', () => {
    const { onSelectDay } = renderPanel(
      [1, 2, 3, 4].map((n) => ev({ id: n, title: `第${n}件`, content: `第${n}件`, member_ids: [n] })),
    )
    expect(screen.queryByText('第4件')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: '还有 1 条' }))
    expect(onSelectDay).toHaveBeenCalledWith('2026-10-16')
  })

  it('「完整日历」展开网格，「收起」回到议程（都是本地视图态，不触发取数）', () => {
    renderPanel([ev()])
    expect(screen.queryByRole('button', { name: '16 日，1 个安排，回车新增该日安排' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: '完整日历' }))
    expect(screen.getByRole('button', { name: '16 日，1 个安排，回车新增该日安排' })).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '收起' }))
    expect(screen.getByRole('button', { name: '16 日，1 个安排，查看该日全部' })).toBeTruthy()
  })

  it('整月没有安排 → 空态 + 展开完整日历的入口，不再甩一屏空白格', () => {
    renderPanel([])
    expect(screen.getByText('10 月还没有安排')).toBeTruthy()
    expect(screen.queryByRole('button', { name: /^\d+ 日/ })).toBeNull()
    expect(screen.getByRole('button', { name: '打开完整日历' })).toBeTruthy()
  })
})

describe('CalendarPanel 交互口径回传（调用方据此决定点天开抽屉还是新增）', () => {
  it('手机视口 → true', () => {
    installMatchMedia({ '(max-width: 760px)': true })
    const { onDaySheetModeChange } = renderPanel([ev()])
    expect(onDaySheetModeChange).toHaveBeenLastCalledWith(true)
  })

  it('宽视口 + 完整日历（量不到面板宽 → 兜底 wide）→ false', () => {
    installMatchMedia({})
    const { onDaySheetModeChange } = renderPanel([ev()], { expanded: true })
    expect(onDaySheetModeChange).toHaveBeenLastCalledWith(false)
  })

  it('宽视口 + 缩略模式 → 仍是 true（议程行没有「空白格」可点新增）', () => {
    installMatchMedia({})
    const { onDaySheetModeChange } = renderPanel([ev()])
    expect(onDaySheetModeChange).toHaveBeenLastCalledWith(true)
  })
})
