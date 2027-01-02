import type { ReactNode } from 'react'
import { Link } from 'react-router'

import { ErrorBlock } from '@/components/shared/AsyncState'
import { cn } from '@/lib/utils'
import type { DueTone, MetaPart, StepState } from './detail-domain'

/**
 * 详情页子域共用的小原件。视觉语言沿用列表页/抽屉（zinc 灰阶 + 唯一红只给「今天」），
 * 圆角 12 / 细边 / 轻阴影的卡片是 52 号原型的直译。
 */

export function Card({ id, className = '', children }: { id?: string; className?: string; children: ReactNode }) {
  return (
    // cn（tailwind-merge）而不是字符串拼接：调用方要能**覆盖**默认外观——
    // 已结案件卡整张褪色（`bg-secondary/40 shadow-none border-border-light`）时，
    // 拼字符串会留下两个同属性的 utility，谁赢取决于生成 CSS 的顺序（不可控）。
    <section id={id} className={cn('rounded-panel border border-border bg-card shadow-sm', className)}>
      {children}
    </section>
  )
}

/** 创建类按钮：outline 默认 / dark 主动作；sm 用于节内 */
export function ActionButton({
  dark,
  sm,
  title,
  onClick,
  to,
  disabled,
  children,
}: {
  dark?: boolean
  sm?: boolean
  title?: string
  onClick?: () => void
  /**
   * 不可用态（如缺凭证）。**按钮仍然渲染**，只降透明度：
   * 消失会让「这件事存在、只是我现在做不了」变成「这里没这项」。
   * 原因交给旁边的文案说，按钮自己不解释。
   */
  disabled?: boolean
  /**
   * 传了就渲染成**真锚点**（`<Link>`）而不是按钮。
   *
   * 这类「跳到另一个页面」的动作必须是链接：能中键开新标签、能被 `getByRole('link')`
   * 命中、浏览器状态栏也能预告去向。按钮 + `navigate()` 三样都做不到。
   */
  to?: string
  children: ReactNode
}) {
  const size = sm ? 'h-[27px] px-2.5 text-meta ' : 'h-[31px] px-[13px] text-small '
  const tone = disabled
    ? 'cursor-not-allowed border-border bg-secondary/50 font-[550] text-muted-foreground'
    : dark
      ? 'border-foreground bg-foreground font-semibold text-background hover:opacity-85'
      : 'border-border bg-card font-[550] text-secondary-foreground hover:border-input hover:bg-secondary'
  const cls =
    'inline-flex flex-none items-center rounded-card border whitespace-nowrap transition-all outline-none focus-visible:ring-2 focus-visible:ring-ring pointer-coarse:min-h-11 ' +
    size +
    tone
  if (to) {
    return (
      <Link to={to} title={title} className={cls}>
        {children}
      </Link>
    )
  }
  return (
    <button type="button" title={title} className={cls} onClick={onClick} disabled={disabled}>
      {children}
    </button>
  )
}

/** 中性小标签（已结 / 在办 / 角色） */
export function Pill({ children }: { children: ReactNode }) {
  return (
    <span className="rounded-ctl border border-border bg-secondary px-2 text-meta leading-[1.6] font-semibold whitespace-nowrap text-secondary-foreground">
      {children}
    </span>
  )
}

/**
 * 案号：**不再是 chip**（无底色、无描边、无圆角）。
 *
 * 一屏里每个已结段都带 chip，chip 又自带一层 `#fafafa` 底和一条边——卡、段、chip
 * 三层近白面叠起来，就是「灰得累」的来源。案号靠 tabular 对齐 + 加粗已经够认，
 * 不需要再框一个盒子（参考 AGPL 项目 new-litigation-visualization 的
 * `visual-style.md:30-31`：灰白深浅是自由审美，不承载语义；分层的活交给字号与线）。
 */
export function CaseNo({ children }: { children: ReactNode }) {
  return (
    <span className="text-meta leading-[1.6] font-[600] text-secondary-foreground tabular-nums">{children}</span>
  )
}

/**
 * 段头定位层标题行盒中心距段头顶的像素数（`ChainDot` 按它把圆圈与标题对齐）。
 *
 * = 定位层 `pt-3.5`(14px) + 标题 `text-lead leading-6` 行盒 24px 的一半(12) = 26。
 * 定位层内边距或标题字号/行高一变，这里必须跟着改（段头在 `CaseSection`）。
 */
const SEG_TITLE_CENTER = 26

/**
 * 程序链的时间轴点 + 上下连接线（几段靠它连成一条链，而不是几张互不相干的卡）。
 *
 * 对齐的是段头定位层**标题行的行盒中心**，不是整个段头块的中心：段头拆成定位层与
 * 操作层两行后，按块中心摆点会落进两行之间（看着就是「圆圈和标题没对齐」）。
 * 线的两根端点也跟着点算，点的直径换了（已结 9 / 在办 13）线也不会错位。
 */
export function ChainDot({
  state,
  size,
  top,
  bottom,
}: {
  state: StepState
  size: number
  /** 画上方连线（非首段） */
  top: boolean
  /** 画下方连线（非末段） */
  bottom: boolean
}) {
  const dotTop = SEG_TITLE_CENTER - size / 2
  return (
    <div className="relative flex justify-center pb-2" style={{ paddingTop: dotTop }}>
      {/* 连线用 muted-foreground/30 而不是 border（zinc-200）：细到看不见就白画了，
          再深就成了分割线 */}
      {top && (
        <span aria-hidden className="absolute top-0 left-1/2 w-[2px] -translate-x-1/2 bg-muted-foreground/30" style={{ height: dotTop }} />
      )}
      <StateDot state={state} size={size} />
      {bottom && (
        <span aria-hidden className="absolute bottom-0 left-1/2 w-[2px] -translate-x-1/2 bg-muted-foreground/30" style={{ top: dotTop + size + 2 }} />
      )}
    </div>
  )
}

/**
 * 程序状态点：已结 = 灰实心、在办 = **蓝空心环**、未启动 = 虚线圈。
 *
 * 「在办」用 `--status-blue`（`lib/tone.ts` 的「进行中·提示」档）而不是近黑：一个案件卡里
 * 八成的元素是灰的，读者找不到「现在在跑哪一段」。全站能用的彩色只有 `--status-*` 这一套，
 * 红被「今天」占着，蓝是唯一语义对得上的档位；而且**一屏里只在办的那一两段是蓝**，
 * 数量天然封顶（参考项目「红只标 1–2 处，超了就整体降灰」的同一纪律）。
 */
export function StateDot({ state, size = 11 }: { state: StepState; size?: number }) {
  const cls =
    state === 'done'
      ? 'bg-muted-foreground/55'
      : state === 'cur'
        ? 'border-[2.5px] border-status-blue'
        : 'border-[1.5px] border-dashed border-border'
  return <span className={'inline-block flex-none rounded-full ' + cls} style={{ width: size, height: size }} />
}

/**
 * 右栏期限行的统一状态图形（五档，替代两处手写的 7/8px 裸圆点）。
 *
 * 形状与颜色双通道表意，不靠颜色单独说话：逾期 = 红虚线圈、今天 = 红实点、
 * 3 天内 = 黄实点（warning）、7 天内 = 中性空心环、更远 = 中性实点。
 * 圆形本身挂 `role="img"` + 中文 `aria-label`（如「今天到期 / 3 天后 / 已逾期 3 天」），
 * 读屏器能念出来，颜色看不清的人也能靠虚线圈与文字标签区分。
 */
export function DueGlyph({ tone, label, className = '' }: { tone: DueTone; label: string; className?: string }) {
  const cls =
    tone === 'overdue'
      ? 'border-[1.5px] border-dashed border-status-red'
      : tone === 'today'
        ? 'bg-status-red'
        : tone === 'soon3'
          ? 'bg-status-yellow'
          : tone === 'soon7'
            ? 'border-[1.5px] border-muted-foreground bg-card'
            : 'bg-muted-foreground/55'
  return (
    <span
      role="img"
      aria-label={label}
      title={label}
      className={cn('inline-block size-[8px] flex-none rounded-full', cls, className)}
    />
  )
}

/** 键值行（合同要素 / 右栏金额）：键固定宽、值 tabular；给 href 时值渲染为新标签页链接（如 OA 编号） */
export function KV({
  k,
  v,
  kw = 60,
  full,
  muted,
  href,
}: {
  k: string
  v: string
  kw?: number
  full?: boolean
  muted?: boolean
  href?: string
}) {
  return (
    <div className={'flex items-baseline gap-3 py-[5px] text-body ' + (full ? 'col-span-full' : '')}>
      <span className="flex-none text-small text-muted-foreground" style={{ width: kw }}>
        {k}
      </span>
      {href ? (
        <a
          href={href}
          target="_blank"
          rel="noreferrer"
          className="min-w-0 font-[550] break-all underline underline-offset-3 tabular-nums transition-colors hover:text-foreground"
        >
          {v}
        </a>
      ) : (
        <span className={'min-w-0 break-all tabular-nums ' + (muted ? 'leading-[1.7] text-muted-foreground' : 'font-[550]')}>{v}</span>
      )}
    </div>
  )
}

/** 右栏节：细线分隔、小号大写字距标题 */
export function RailSection({ title, action, children }: { title: string; action?: ReactNode; children: ReactNode }) {
  return (
    <div className="border-t border-border-light px-[18px] pt-3.5 pb-[15px] first:border-t-0 first:pt-[15px] max-[680px]:px-3.5">
      <div className="mb-[9px] flex items-center gap-2">
        <h4 className="text-meta font-[650] tracking-[0.07em] text-muted-foreground">{title}</h4>
        {action && <span className="ml-auto">{action}</span>}
      </div>
      {children}
    </div>
  )
}

/**
 * 内容视图切换的 tab 胶囊（日志 / 文件夹 / 证据）。
 *
 * 语义是 `role="tab"` + `aria-selected`（外层由 `CaseSection` 提供 `role="tablist"`）：
 * 这三个按钮切的是**同一张卡里看哪一块内容**，不是三个独立动作；此前是裸文字按钮 +
 * `aria-pressed` 都没有，读屏器只念「按钮」。视觉沿用独立页 `CaseDetailTabs` 的胶囊口径
 * （无外框、选中换底加粗、gap 小）。
 */
export function SegBtn({
  active,
  onClick,
  controls,
  children,
}: {
  active: boolean
  onClick: () => void
  /** 对应 tabpanel 的 id（可选，给了就读屏器能关联内容区） */
  controls?: string
  children: string
}) {
  return (
    <button
      type="button"
      role="tab"
      aria-selected={active}
      aria-controls={controls}
      onClick={onClick}
      className={cn(
        'cursor-pointer rounded-card px-2.5 py-1 text-small leading-[1.5] whitespace-nowrap transition-colors outline-none focus-visible:ring-2 focus-visible:ring-ring pointer-coarse:min-h-11 pointer-coarse:px-3',
        active ? 'bg-secondary font-semibold text-foreground' : 'text-muted-foreground hover:bg-secondary/60 hover:text-foreground',
      )}
    >
      {children}
    </button>
  )
}

/** 右栏文字小动作（＋ 新增 / 利冲复核） */
export function RailAction({
  onClick,
  disabled,
  children,
}: {
  onClick: () => void
  disabled?: boolean
  children: ReactNode
}) {
  return (
    <button
      type="button"
      disabled={disabled}
      className="cursor-pointer rounded-tag text-meta text-muted-foreground transition-colors outline-none hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-not-allowed disabled:opacity-50 pointer-coarse:inline-flex pointer-coarse:min-h-11 pointer-coarse:min-w-11 pointer-coarse:items-center pointer-coarse:justify-center pointer-coarse:px-2"
      onClick={onClick}
    >
      {children}
    </button>
  )
}

/** 行内复制小字按钮（右栏电话 / 证号） */
export function CopyText({ text, label = '复制', onCopy }: { text: string; label?: string; onCopy: (text: string) => void }) {
  return (
    <button
      type="button"
      className="flex-none rounded-tag px-0.5 text-micro text-muted-foreground transition-colors outline-none hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring pointer-coarse:inline-flex pointer-coarse:min-h-11 pointer-coarse:min-w-11 pointer-coarse:items-center pointer-coarse:justify-center"
      onClick={() => onCopy(text)}
    >
      {label}
    </button>
  )
}

/** meta 片段串：「<b>机构</b> · 收案 2025-03-17 · 标的 <b>¥…</b>」，窄屏允许折行 */
export function MetaLine({ parts, className = '' }: { parts: MetaPart[]; className?: string }) {
  return (
    <div className={className}>
      {parts.map((p, i) => (
        <span key={(p.k ?? '') + p.v} className="whitespace-nowrap max-[680px]:whitespace-normal">
          {i > 0 && <span className="mx-[7px] text-muted-foreground">·</span>}
          {p.k && <span>{p.k} </span>}
          {p.strong ? <b className="font-[620] text-secondary-foreground">{p.v}</b> : p.v}
        </span>
      ))}
    </div>
  )
}

/**
 * 区块标题（DESIGN.md §4「同一类结构只有一个写法」的 `SectionHead`）：
 * meta 档小标题 + 可选计数 + 右侧动作槽。给后续各节（文件夹 / 收费 / 案件页）复用；
 * 存量 5 处手抄的 `text-meta font-[650] tracking-[0.07em]` 可按需逐步换到这一处。
 */
export function SectionHead({
  title,
  count,
  action,
  className,
}: {
  title: string
  count?: ReactNode
  action?: ReactNode
  className?: string
}) {
  return (
    <div className={cn('mb-2 flex items-center gap-2', className)}>
      <h4 className="text-meta font-[650] tracking-[0.07em] text-muted-foreground">{title}</h4>
      {count != null && <span className="text-meta text-muted-foreground tabular-nums">{count}</span>}
      {action && <span className="ml-auto flex flex-none items-center gap-1">{action}</span>}
    </div>
  )
}

/**
 * 节头 / 工具行的小文字动作：图标 + 文案 + hover 底，统一 `RailAction` 与文件夹工具行的
 * 两套写法。传 `to` 渲染成真锚点（可中键开新标签）。
 */
export function HeaderAction({
  onClick,
  to,
  title,
  disabled,
  children,
}: {
  onClick?: () => void
  to?: string
  title?: string
  disabled?: boolean
  children: ReactNode
}) {
  const cls =
    'inline-flex flex-none cursor-pointer items-center gap-1 rounded-tag px-1.5 py-1 text-meta whitespace-nowrap text-secondary-foreground transition-colors outline-none hover:bg-secondary hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring pointer-coarse:min-h-11 pointer-coarse:px-2 disabled:cursor-not-allowed disabled:opacity-55'
  if (to) {
    return (
      <Link to={to} title={title} className={cls}>
        {children}
      </Link>
    )
  }
  return (
    <button type="button" title={title} disabled={disabled} onClick={onClick} className={cls}>
      {children}
    </button>
  )
}

/** 详情页错误态（争议解决 / 非诉共用）：错误信息 + 重试 + 返回列表 */
export function DetailError({ error, onRetry }: { error: string; onRetry: () => void }) {
  return (
    <main className="app-page-enter mx-auto max-w-lg px-6 pt-[80px]">
      {/* 色块/描边交给 ErrorBlock；「返回列表」不是重试，放不进它的动作槽，
          所以留在块外一行，与错误块保持竖直居中对齐。
          error 本来就是一句中文（调用方的 errMessage / 「委托不存在」），
          fallback 传同一句才能保证文案不变——ErrorBlock 只认带 message 的 Error。 */}
      <ErrorBlock error={error} fallback={error} onRetry={onRetry} retryText="重试" className="px-5 py-4 text-body" />
      <div className="mt-2 text-center text-body">
        <Link to="/projects" className="cursor-pointer underline underline-offset-3">
          返回列表
        </Link>
      </div>
    </main>
  )
}
