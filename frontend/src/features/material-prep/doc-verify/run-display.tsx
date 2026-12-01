/**
 * 一条核对发现项的渲染（档位徽标 + 标题 + `expected → actual`）。
 *
 * 严重度三档是三种**处置**（红线不得放行 / 疑似待确认 / 无法核对），不是三种装饰，
 * 所以档位映射只此一份；覆盖度文案这类纯换算在 `run-coverage.ts`（组件文件只导出组件，
 * 是 `react-refresh` 的硬要求）。
 */

import { cn } from '@/lib/utils'

import { diffPair } from './diff-pair'

import type { FindingOut } from './api'

interface SeverityStyle {
  /** 给律师看的档位名，与后端 `domain/contracts.py` 的 Severity 一一对应 */
  label: string
  chip: string
  title: string
}

const SEVERITY_RED: SeverityStyle = {
  label: '红线',
  chip: 'bg-red-50 text-red-700 ring-red-200',
  title: 'text-red-700',
}
const SEVERITY_YELLOW: SeverityStyle = {
  label: '疑似',
  chip: 'bg-amber-50 text-amber-700 ring-amber-200',
  title: 'text-amber-800',
}
const SEVERITY_GRAY: SeverityStyle = {
  label: '无法核对',
  chip: 'bg-zinc-100 text-zinc-600 ring-zinc-200',
  title: 'text-zinc-600',
}

/**
 * severity → 展示样式。三档是三种处置（红线不得放行 / 疑似待确认 / 无法核对），
 * 不是三种装饰。未知值按 gray 渲染：把不认识的档位画成红线会制造假警报。
 */
function severityStyle(severity: string): SeverityStyle {
  if (severity === 'red') return SEVERITY_RED
  if (severity === 'yellow') return SEVERITY_YELLOW
  return SEVERITY_GRAY
}

/** 一条发现项：档位徽标 + 标题 + `expected → actual`（后端为空串时不渲染箭头）。 */
/**
 * 一条差异的**可视化对照**：出站基线 vs 客户回传，两侧各一栏，差异段用红框圈出来。
 *
 * 为什么要做成这样而不是继续用一句「A → B」：律师要判断的是「这个改动我认不认」，
 * 而认不认取决于**改在哪、改了多少**。「违约金 26,928.87 / 标的 374,928.87 →
 * 违约金 20,000.00 / 标的 368,000.00」读起来像两串数字，看不出只有数字被换掉、
 * 文字骨架没动；并排 + 框出差异段，一眼就是「他把两个数改了」。
 *
 * 差异段用 `diffPair` 的连续夹逼（不是逐字符 LCS）：LCS 会把「26」「928」「87」
 * 拆成互不相邻的碎片，满屏红点反而不如「这一截被改了」清楚。
 */
/** 纯数值（金额/页数/比例）：这类值整段圈更好读——夹逼会把「26,928.87」切成「2」+「6,928.87」两截 */
const NUMERIC_ONLY = /^[\d\s,.，。¥%％元页天日()（）/-]+$/

export function FindingDiff({ finding }: { finding: FindingOut }) {
  const raw = { expected: finding.expected ?? '', actual: finding.actual ?? '' }
  const numericPair = NUMERIC_ONLY.test(raw.expected.trim()) && NUMERIC_ONLY.test(raw.actual.trim())
  const { before, after, same } = numericPair
    ? {
        before: { prefix: '', changed: raw.expected, suffix: '' },
        after: { prefix: '', changed: raw.actual, suffix: '' },
        same: raw.expected === raw.actual,
      }
    : diffPair(finding.expected, finding.actual)
  if (same && !finding.expected && !finding.actual) return null
  const box = 'rounded-[3px] bg-status-red-bg px-0.5 font-semibold text-status-red ring-1 ring-status-red/50'
  const cell = (label: string, side: { prefix: string; changed: string; suffix: string }, tone: string) => (
    <div className="min-w-0 rounded-[8px] border border-border bg-background px-2.5 py-2">
      <div className={cn('mb-1 text-[10.5px] font-medium', tone)}>{label}</div>
      <div className="break-all text-[11.5px] leading-relaxed text-foreground">
        {side.prefix}
        {side.changed ? <span className={box}>{side.changed}</span> : null}
        {side.changed ? null : <span className="text-muted-foreground">（未改动）</span>}
        {side.suffix}
      </div>
    </div>
  )
  return (
    <div className="mt-2 grid gap-2 sm:grid-cols-2" data-testid="finding-diff">
      {cell('出站基线', before, 'text-muted-foreground')}
      {cell('客户回传', after, 'text-status-red')}
    </div>
  )
}

export function FindingLine({
  finding,
  onOpen,
  expanded,
}: {
  finding: FindingOut
  /** 有 `expected`/`actual` 时给一个展开对照的入口 */
  onOpen?: () => void
  expanded?: boolean
}) {
  const style = severityStyle(finding.severity)
  const pair =
    finding.expected || finding.actual
      ? `${finding.expected || '（空）'} → ${finding.actual || '（空）'}`
      : ''
  const body = (
    <div className="flex items-start gap-1.5 text-[11.5px] leading-relaxed">
      <span
        className={cn(
          'mt-px flex-none rounded px-1 text-[10px] leading-4 ring-1 ring-inset',
          style.chip,
        )}
      >
        {style.label}
      </span>
      <span className="min-w-0 flex-1">
        <span className={cn('font-medium', style.title)}>{finding.title}</span>
        {pair && <span className="ml-1 text-muted-foreground">{pair}</span>}
      </span>
      {onOpen ? (
        <span className="ml-1 flex-none text-[10.5px] text-muted-foreground underline underline-offset-2">
          {expanded ? '收起' : '看差异'}
        </span>
      ) : null}
    </div>
  )

  // 能对照的就整行可点：点开是并排对照，再点收起
  if (!onOpen) return body
  return (
    <button type="button" onClick={onOpen} aria-expanded={expanded === true} className="w-full rounded-[6px] text-left hover:bg-secondary/50">
      {body}
      {expanded ? <FindingDiff finding={finding} /> : null}
    </button>
  )
}
