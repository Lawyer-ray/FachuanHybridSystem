import { Check, X } from 'lucide-react'

import { KIND_BADGE, KIND_LABEL } from '../constants'
import type { CalendarEvent } from '../api'
import { formatCN, parseKey } from '../domain'
import { cardTargetLine, cardTitle, rangeLabel } from '../api-meta'
import { cn } from '@/lib/utils'

interface Props {
  /** dateKey；null 表示关闭 */
  day: string | null
  today: string
  events: CalendarEvent[]
  onClose: () => void
  onOpenEvent: (e: CalendarEvent) => void
  /** 勾选完成 / 取消完成（合并事件的全部成员由调用方统一处理） */
  onToggleComplete: (e: CalendarEvent) => void
  onAdd: () => void
}

/** 手机端底部抽屉：展示某一天的全部安排（原型 .sheet） */
export function DaySheet({ day, today, events, onClose, onOpenEvent, onToggleComplete, onAdd }: Props) {
  const open = day != null

  return (
    <>
      {/* 抽屉遮罩：仅 pointer 点按关闭，键盘用户走右上「关闭」按钮（aria-hidden 不入 tab 序） */}
      <div
        aria-hidden
        className={`fixed inset-0 z-60 bg-foreground/40 backdrop-blur-[2px] transition-[opacity,visibility] duration-250 ${
          open ? 'visible opacity-100' : 'invisible opacity-0'
        }`}
        onClick={onClose}
      />
      <div
        // 宽视口（助手并排 / 分屏把日历压窄后仍可能视口很宽）居中限宽，
        // 否则一张 1400px 通屏底部抽屉比被它挡住的日历还难看清；手机上仍满宽
        className={`fixed inset-x-0 bottom-0 z-61 mx-auto flex w-full max-w-[640px] max-h-[calc(var(--app-vh)*72)] flex-col rounded-t-panel bg-card shadow-md transition-transform duration-300 ease-out ${
          open ? 'translate-y-0' : 'translate-y-[105%]'
        }`}
      >
        <div className="mx-auto mt-2.5 mb-1 h-1 w-10 flex-none rounded-ctl bg-input" />
        <div className="flex flex-none items-center gap-2.5 border-b border-border px-[18px] pt-2 pb-2.5">
          <b className="text-body font-semibold">
            {day ? formatCN(parseKey(day)) : ''}
            {day === today && <span className="ml-1 text-meta font-normal text-muted-foreground">· 今天</span>}
          </b>
          <span className="text-meta text-muted-foreground">
            {events.length ? `${events.length} 条安排` : '暂无安排'}
          </span>
          <button
            type="button"
            className="ml-auto cursor-pointer rounded-ctl border border-input bg-card px-[11px] py-1 text-meta text-secondary-foreground"
            onClick={onAdd}
          >
            ＋ 新增
          </button>
          <button type="button" onClick={onClose} className="text-muted-foreground" aria-label="关闭">
            <X className="h-4 w-4" />
          </button>
        </div>
        <div className="overflow-y-auto px-[18px] pb-5">
          {events.length === 0 && <div className="py-[30px] text-center text-small text-muted-foreground">这一天没有安排，点「＋ 新增」记一笔</div>}
          {events.map((e) => {
            const range = rangeLabel(e)
            return (
              // 外层不能是 button：勾选框是嵌套的交互元素，button 套 button 非法
              <div
                key={e.id}
                role="button"
                tabIndex={0}
                className={cn(
                  'flex w-full cursor-pointer items-start gap-3 border-b border-border py-[13px] text-left outline-none transition-colors last:border-b-0 hover:bg-secondary/50 focus-visible:ring-2 focus-visible:ring-ring',
                  e.is_completed && 'opacity-60',
                )}
                onClick={() => onOpenEvent(e)}
                onKeyDown={(ev) => {
                  if (ev.key !== 'Enter' && ev.key !== ' ') return
                  // 嵌套的勾选按钮自带键盘激活，按键冒泡上来不抢（与 click 的 stopPropagation 对齐）
                  if ((ev.target as HTMLElement).closest('button')) return
                  ev.preventDefault()
                  onOpenEvent(e)
                }}
              >
                <button
                  type="button"
                  aria-label={e.is_completed ? '标记为未完成' : '标记为完成'}
                  title={e.is_completed ? '标记为未完成' : '标记为完成'}
                  onClick={(ev) => {
                    ev.stopPropagation()
                    onToggleComplete(e)
                  }}
                  className={cn(
                    // 触屏用 tap-expand 把 17px 视觉勾选器的点击区扩到 44×44（不挤占行宽）
                    'tap-expand mt-[3px] flex h-[17px] w-[17px] flex-none items-center justify-center rounded-full border-[1.5px] transition-colors',
                    e.is_completed
                      ? 'border-foreground bg-foreground text-background'
                      : 'border-input text-transparent hover:border-ring/50',
                  )}
                >
                  <Check className="h-2.5 w-2.5" strokeWidth={3} />
                </button>
                <span className="w-[42px] flex-none pt-[2px] text-right text-small font-semibold tabular-nums text-secondary-foreground">
                  {e.time}
                </span>
                <span className="min-w-0 flex-1">
                  {/* 主标题行动项优先（cardTitle）；关联对象单列一行，不被长合同名挤掉 */}
                  <span className={cn('block text-body font-medium', e.is_completed && 'line-through')}>{cardTitle(e)}</span>
                  {cardTargetLine(e) && (
                    <span className="mt-[2px] block truncate text-meta text-secondary-foreground">{cardTargetLine(e)}</span>
                  )}
                  {/* 时段：与开始时刻不同才显示，避免「10:00 · 10:00-12:00」 */}
                  {range && range !== e.time && (
                    <span className="mt-[2px] block text-meta tabular-nums text-secondary-foreground">{range}</span>
                  )}
                  {e.place && <span className="mt-[2px] block text-meta text-secondary-foreground">{e.place}</span>}
                  {e.person && <span className="mt-[2px] block text-meta text-muted-foreground">律师：{e.person}</span>}
                  {e.hearing_type && (
                    <span className="mt-[2px] block text-meta text-muted-foreground">{e.hearing_type}</span>
                  )}
                  {e.case_no && (
                    <span className="mt-[2px] block font-mono text-micro text-muted-foreground">案号 {e.case_no}</span>
                  )}
                  <span className="mt-1.5 flex items-center gap-[7px]">
                    <span className={`rounded-tag border px-[7px] py-[2px] text-micro font-semibold ${KIND_BADGE[e.kind]}`}>
                      {KIND_LABEL[e.kind]}
                    </span>
                    <span className="text-meta text-muted-foreground">→ 查看详情</span>
                  </span>
                </span>
              </div>
            )
          })}
        </div>
      </div>
    </>
  )
}
