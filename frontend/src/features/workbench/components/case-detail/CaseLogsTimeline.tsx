import { useMemo } from 'react'

import type { CaseListItem } from '../../types'

/**
 * 案件日志的横向时间线（仿 new-litigation-visualization V8 的「上面时间线」）：
 * 一条时间轴 + 年份刻度 + 每个日志一个点，点一下选中下方事实表对应的行。
 *
 * 设计纪律（visual-style.md）：
 * - 平面、无渐变无阴影；时间轴是一条细线，年份刻度是短竖线；
 * - 普通点用中性灰，**选中的点才用深红**（全图唯一的强调色，1–2 处）；
 * - 无日期的日志不进时间轴（列到「无日期」里），不猜一个日期放上去。
 */

interface LogPoint {
  id: number
  date: string
  time: string
  text: string
}

const AXIS_H = 74
const PAD_X = 28
const PAD_TOP = 30
const PAD_BOTTOM = 22

function dayNumber(s: string): number | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(s)
  if (!m) return null
  return Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3])) / 86400000
}

function fromDayNumber(n: number): { year: number; month: number; day: number } {
  const d = new Date(n * 86400000)
  return { year: d.getUTCFullYear(), month: d.getUTCMonth() + 1, day: d.getUTCDate() }
}

function fmtDay(n: number): string {
  const d = fromDayNumber(n)
  return `${d.year}.${String(d.month).padStart(2, '0')}.${String(d.day).padStart(2, '0')}`
}

export function CaseLogsTimeline({
  raw,
  selectedId,
  onSelect,
}: {
  raw: CaseListItem
  selectedId: number | null
  onSelect: (id: number) => void
}) {
  const points = useMemo<LogPoint[]>(() => {
    return (raw.logs ?? [])
      .flatMap((l) => {
        if (l.id == null) return []
        const created = l.created_at || ''
        const date = created.slice(0, 10)
        if (dayNumber(date) == null) return []
        return [{ id: l.id, date, time: created.slice(11, 16), text: l.content || '' }]
      })
      .sort((a, b) => a.date.localeCompare(b.date) || a.id - b.id)
  }, [raw.logs])

  const dated = useMemo(
    () => points.map((p) => ({ ...p, day: dayNumber(p.date) as number })),
    [points],
  )
  const bounds = useMemo(() => {
    if (dated.length === 0) return null
    const all = dated.map((p) => p.day)
    let lo = Math.min(...all)
    let hi = Math.max(...all)
    if (lo === hi) {
      lo -= 30
      hi += 30
    }
    // 给左右留点余量，别让首末两个点贴边
    const pad = Math.max(8, Math.round((hi - lo) * 0.08))
    return { lo: lo - pad, hi: hi + pad }
  }, [dated])

  if (!bounds || dated.length === 0) {
    return (
      <div className="rounded-ctl border border-dashed border-border px-4 py-5 text-center text-small text-muted-foreground/70">
        还没有带日期的日志，无法画时间线
      </div>
    )
  }

  const W = 1000
  const PW = W - PAD_X * 2
  const X = (day: number) => PAD_X + ((day - bounds.lo) / (bounds.hi - bounds.lo)) * PW

  const first = fromDayNumber(Math.ceil(bounds.lo))
  const last = fromDayNumber(Math.floor(bounds.hi))
  const years: number[] = []
  for (let y = first.year; y <= last.year; y += 1) years.push(y)
  const ticks = years.map((y) => {
    const d = Date.UTC(y, 0, 1) / 86400000
    return { year: y, x: X(Math.max(bounds.lo, Math.min(bounds.hi, d))) }
  })

  // 同一天多条的微调高度，避免点叠在一起
  const seenByDay = new Map<number, number>()
  const dots = dated.map((p) => {
    const k = (seenByDay.get(p.day) ?? 0) + 1
    seenByDay.set(p.day, k)
    return { ...p, x: X(p.day), offset: ((k - 1) % 3) * 9 }
  })

  return (
    <div
      className="overflow-x-auto rounded-ctl border border-border-light bg-background px-2 pt-1 pb-0"
      tabIndex={0}
      role="region"
      aria-label="案件日志时间线滚动区域"
    >
      <svg
        viewBox={`0 0 ${W} ${AXIS_H}`}
        role="img"
        aria-label="案件日志时间线"
        className="block w-full min-w-[540px] select-none overflow-visible"
      >
        {/* 年份刻度：细竖线 + 年份小字 */}
        {ticks.map((t) => (
          <g key={t.year}>
            <line
              x1={t.x}
              x2={t.x}
              y1={PAD_TOP - 12}
              y2={AXIS_H - PAD_BOTTOM + 6}
              className="stroke-border"
              strokeWidth={1}
            />
            <text
              x={t.x}
              y={AXIS_H - 4}
              textAnchor="middle"
              className="fill-muted-foreground"
              fontSize={11}
            >
              {t.year}
            </text>
          </g>
        ))}
        {/* 时间轴主体：一条细线 */}
        <line
          x1={PAD_X}
          x2={W - PAD_X}
          y1={PAD_TOP}
          y2={PAD_TOP}
          className="stroke-border"
          strokeWidth={1.5}
        />
        {/* 起止日期：左右端小字 */}
        <text x={PAD_X} y={AXIS_H - 4} textAnchor="start" className="fill-muted-foreground" fontSize={11}>
          {fmtDay(dated[0]!.day)}
        </text>
        <text x={W - PAD_X} y={AXIS_H - 4} textAnchor="end" className="fill-muted-foreground" fontSize={11}>
          {fmtDay(dated[dated.length - 1]!.day)}
        </text>
        {/* 日志点：普通 = 中性灰实心；选中 = 深红空心环（全图唯一强调） */}
        {dots.map((p) => {
          const selected = p.id === selectedId
          const label = p.text.length > 16 ? p.text.slice(0, 16) + '…' : p.text
          return (
            <g
              key={p.id}
              role="button"
              tabIndex={0}
              aria-label={`${p.date} ${p.text}`}
              onClick={() => onSelect(p.id)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' || e.key === ' ') {
                  e.preventDefault()
                  onSelect(p.id)
                }
              }}
              className="cursor-pointer outline-none"
            >
              {selected && (
                <circle
                  cx={p.x}
                  cy={PAD_TOP - p.offset}
                  r={7.5}
                  fill="none"
                  className="stroke-status-red-fg"
                  strokeWidth={1.6}
                />
              )}
              <circle
                cx={p.x}
                cy={PAD_TOP - p.offset}
                r={selected ? 4 : 3.5}
                className={selected ? 'fill-status-red-fg' : 'fill-muted-foreground/70'}
              />
              {/* 标签只画在选中点旁，避免一屏几十个标签打架 */}
              {selected && (
                <text
                  x={Math.min(Math.max(p.x, 60), W - 60)}
                  y={PAD_TOP - p.offset - 10}
                  textAnchor="middle"
                  fontSize={11.5}
                  className="fill-foreground"
                >
                  {label}
                </text>
              )}
            </g>
          )
        })}
      </svg>
    </div>
  )
}
