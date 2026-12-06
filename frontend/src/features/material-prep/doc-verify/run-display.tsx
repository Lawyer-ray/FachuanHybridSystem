/**
 * 一条核对发现项的渲染（档位徽标 + 标题 + `expected → actual`），以及点开后的并排对照。
 *
 * 严重度三档是三种**处置**（红线不得放行 / 疑似待确认 / 无法核对），不是三种装饰，
 * 所以档位映射只此一份；覆盖度文案这类纯换算在 `run-coverage.ts`（组件文件只导出组件，
 * 是 `react-refresh` 的硬要求）。
 */

import { useId } from 'react'
import { ArrowRight } from 'lucide-react'

import { cn } from '@/lib/utils'

import { diffPair, type DiffSide } from './diff-pair'

import type { FindingOut } from './api'

interface SeverityStyle {
  /** 给律师看的档位名，与后端 `domain/contracts.py` 的 Severity 一一对应 */
  label: string
  chip: string
  title: string
}

/**
 * 三档颜色只取 `DESIGN.md` §3 的语义令牌（暗色主题才跟着切）。「无法核对」走中性档、
 * 不借黄档：黄已经是「疑似」，两档同色就分不出处置方式了。描边透明度沿用列表徽章的
 * 既有口径：yellow 档取 /50（该色最浅、需更实的描边），其余档取 /40，见 `lib/tone.ts`。
 */
const SEVERITY_RED: SeverityStyle = {
  label: '红线',
  chip: 'bg-status-red-bg text-status-red-fg ring-status-red/40',
  title: 'text-status-red-fg',
}
const SEVERITY_YELLOW: SeverityStyle = {
  label: '疑似',
  chip: 'bg-status-yellow-bg text-status-yellow-fg ring-status-yellow/50',
  title: 'text-status-yellow-fg',
}
const SEVERITY_GRAY: SeverityStyle = {
  label: '无法核对',
  chip: 'bg-secondary text-muted-foreground ring-border',
  title: 'text-muted-foreground',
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

/** 纯数值（金额/页数/比例）：这类值整段圈更好读——夹逼会把「26,928.87」切成「2」+「6,928.87」两截 */
const NUMERIC_ONLY = /^[\d\s,.，。¥%％元页天日()（）/-]+$/

/**
 * 差异段（红框圈住的那一截）的样式。`dv-diff-hit` 只负责展开时闪一下（见 `index.css`）：
 * 红框是信息，闪光才是装饰，所以 `prefers-reduced-motion` 下只去掉闪、框照留。
 */
const HIT_BOX =
  'dv-diff-hit rounded-tag bg-status-red-bg px-0.5 font-semibold text-status-red-fg ring-1 ring-status-red/50'

/**
 * 一栏：标题 + 这一版的值；差异段用红框圈出来。
 *
 * `empty` 与「未改动」必须分开说：整栏是空的（客户把整项删掉 / 我们那边本来就没写）
 * 和「这一栏有内容、但没有被改的那一截」是两件事，前者写「未改动」会让律师以为
 * 客户什么都没动。
 */
function DiffCell({
  label,
  hint,
  side,
  tone,
}: {
  label: string
  hint: string
  side: DiffSide
  tone: string
}) {
  const empty = !side.prefix && !side.changed && !side.suffix
  return (
    <div className="min-w-0 rounded-card border border-border bg-background px-2.5 py-2">
      <div className="flex items-baseline gap-1">
        <span className={cn('text-micro font-[620]', tone)}>{label}</span>
        <span className="truncate text-micro text-muted-foreground/80">{hint}</span>
      </div>
      {/* `break-words` 而不是 `break-all`：金额不能被拆成「37 / 4,928.87」两截 */}
      <div className="mt-1 break-words text-small leading-relaxed text-foreground">
        {side.prefix}
        {side.changed ? <span className={HIT_BOX}>{side.changed}</span> : null}
        {side.changed ? null : (
          <span className="text-muted-foreground">{empty ? '（空）' : '（未改动）'}</span>
        )}
        {side.suffix}
      </div>
    </div>
  )
}

/**
 * 一条差异的**可视化对照**：出站基线 vs 客户回传，两侧各一栏，差异段用红框圈出来。
 *
 * 为什么要做成这样而不是继续用一句「A → B」：律师要判断的是「这个改动我认不认」，
 * 而认不认取决于**改在哪、改了多少**。「违约金 26,928.87 / 标的 374,928.87 →
 * 违约金 20,000.00 / 标的 368,000.00」读起来像两串数字，看不出只有数字被换掉、
 * 文字骨架没动；并排 + 框出差异段，一眼就是「他把两个数改了」。
 *
 * 两栏之间留一支箭头：窄屏时它转成向下，手机上也读得懂「从这一版到那一版」。
 *
 * 差异段用 `diffPair` 的连续夹逼（不是逐字符 LCS）：LCS 会把「26」「928」「87」
 * 拆成互不相邻的碎片，满屏红点反而不如「这一截被改了」清楚。
 */
export function FindingDiff({ finding }: { finding: FindingOut }) {
  const expected = finding.expected ?? ''
  const actual = finding.actual ?? ''
  const same = expected === actual
  const numericPair = NUMERIC_ONLY.test(expected.trim()) && NUMERIC_ONLY.test(actual.trim())
  const { before, after } = same
    ? {
        before: { prefix: expected, changed: '', suffix: '' },
        after: { prefix: actual, changed: '', suffix: '' },
      }
    : numericPair
      ? {
          before: { prefix: '', changed: expected, suffix: '' },
          after: { prefix: '', changed: actual, suffix: '' },
        }
      : diffPair(expected, actual)
  if (!expected && !actual) return null

  const page = typeof finding.page === 'number' ? finding.page : null
  return (
    <div data-testid="finding-diff" className="min-w-0 max-w-full pt-2">
      <div className="mb-1.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-micro text-muted-foreground">
        {page != null && (
          <span className="rounded-tag bg-secondary px-1 py-px font-[600] text-secondary-foreground">
            第 {page} 页
          </span>
        )}
        <span>红框 = 被改动的那一截</span>
      </div>
      {/* 并排还是上下排，看**这一行自己的宽度**（容器查询），不看视口：
          项目页有右栏，视口 900px 时这张卡只有 440px，两栏各 170px 会把金额挤断。 */}
      <div className="grid min-w-0 gap-2 @min-[560px]:grid-cols-[minmax(0,1fr)_14px_minmax(0,1fr)] @min-[560px]:items-center">
        <DiffCell label="出站基线" hint="我们发出的" side={before} tone="text-muted-foreground" />
        <ArrowRight
          aria-hidden
          className="mx-auto h-3.5 w-3.5 rotate-90 text-muted-foreground/60 @min-[560px]:rotate-0"
        />
        <DiffCell label="客户回传" hint="客户签回的" side={after} tone="text-status-red-fg" />
      </div>
      {finding.detail ? (
        <p className="mt-1.5 text-meta leading-relaxed text-muted-foreground">{finding.detail}</p>
      ) : null}
    </div>
  )
}

/**
 * 一条发现项：档位徽标 + 标题 + `expected → actual`；有 `expected`/`actual` 时整行是按钮，
 * 点开是并排对照，再点收起。
 *
 * ## 为什么对照面板用 `grid-template-rows: 0fr → 1fr` 而不是条件渲染
 *
 * 条件渲染是「一帧内从没有到有」：下面的行会瞬间跳开，看起来像卡了一下。用 grid 行高
 * 过渡，面板始终挂着、收起时行高为 0，点开是从 0 长出来的；收起也一样平滑。
 * 收起态用 `inert` + `aria-hidden` 摘出可访问性树与 Tab 序，键盘/读屏不会摸到藏着的内容。
 *
 * 面板**不能**放进 `<button>` 里：`div`/`p` 不是按钮允许的内容模型，而且按钮的
 * `innerText` 会把藏着的「出站基线…」也算进去——演示脚本按可见文案找按钮时就会点错。
 */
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
  const panelId = useId()
  const style = severityStyle(finding.severity)
  const pair =
    finding.expected || finding.actual
      ? `${finding.expected || '（空）'} → ${finding.actual || '（空）'}`
      : ''
  const body = (
    <div className="flex items-start gap-1.5 py-0.5 text-meta leading-relaxed">
      <span
        className={cn(
          'mt-px flex-none rounded px-1 text-micro leading-4 ring-1 ring-inset',
          style.chip,
        )}
      >
        {style.label}
      </span>
      <span className="min-w-0 flex-1">
        <span className={cn('font-medium', style.title)}>{finding.title}</span>
        {/* 摊开后就不再写一遍「A → B」：两栏已经把值摆在下面，重复一遍只是把行拉长 */}
        {pair && !expanded && <span className="ml-1 text-muted-foreground">{pair}</span>}
      </span>
      {onOpen ? (
        <span className="ml-1 flex-none text-micro text-muted-foreground underline underline-offset-2">
          {expanded ? '收起' : '看差异'}
        </span>
      ) : null}
    </div>
  )

  // 不能对照的（两侧都没有值）不装按钮：点了什么也不会发生
  if (!onOpen) return body
  return (
    <div className="min-w-0">
      <button
        type="button"
        onClick={onOpen}
        aria-expanded={expanded === true}
        aria-controls={panelId}
        className="w-full min-w-0 cursor-pointer rounded-ctl text-left transition-colors hover:bg-secondary/50"
      >
        {body}
      </button>
      <div
        id={panelId}
        className="dv-diff-reveal"
        data-open={expanded === true}
        aria-hidden={expanded ? undefined : true}
        inert={!expanded}
      >
        <div>
          <FindingDiff finding={finding} />
        </div>
      </div>
    </div>
  )
}
