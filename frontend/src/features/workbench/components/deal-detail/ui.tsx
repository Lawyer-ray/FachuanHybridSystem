import type { ReactNode } from 'react'
import { Link } from 'react-router'

import { ErrorBlock } from '@/components/shared/AsyncState'
import { cn } from '@/lib/utils'
import type { MetaPart, StepState } from './detail-domain'

/**
 * 详情页子域共用的小原件。视觉语言沿用列表页/抽屉（zinc 灰阶 + 唯一红只给「今天」），
 * 圆角 12 / 细边 / 轻阴影的卡片是 52 号原型的直译。
 */

export function Card({ id, className = '', children }: { id?: string; className?: string; children: ReactNode }) {
  return (
    // cn（tailwind-merge）而不是字符串拼接：调用方要能**覆盖**默认外观——
    // 已结案件卡整张褪色（`bg-secondary/40 shadow-none border-border-light`）时，
    // 拼字符串会留下两个同属性的 utility，谁赢取决于生成 CSS 的顺序（不可控）。
    <section id={id} className={cn('rounded-[12px] border border-border bg-card shadow-sm', className)}>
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
  const size = sm ? 'h-[27px] px-2.5 text-[11.5px] ' : 'h-[31px] px-[13px] text-[12.5px] '
  const tone = disabled
    ? 'cursor-not-allowed border-border bg-secondary/50 font-[550] text-muted-foreground/55'
    : dark
      ? 'border-foreground bg-foreground font-semibold text-background hover:opacity-85'
      : 'border-border bg-card font-[550] text-secondary-foreground hover:border-input hover:bg-secondary'
  const cls = 'inline-flex flex-none items-center rounded-[8px] border whitespace-nowrap transition-all ' + size + tone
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
    <span className="rounded-[6px] border border-border bg-secondary px-2 text-[11px] leading-[1.6] font-semibold whitespace-nowrap text-secondary-foreground">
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
    <span className="text-[11.5px] leading-[1.6] font-[600] text-secondary-foreground tabular-nums">{children}</span>
  )
}

/**
 * 段头标题（「一审 / 二审 / 执行」那行）的行盒中心，距段头行顶的像素数。
 *
 * = 段头 `pt-[18px]`(18) + 标题行盒（16px × 1.5 = 24）的一半(12)。`ChainDot` 按它把圆圈居中。
 * 段头的内边距或标题字号一变，这里必须跟着改（段头 className 在 `CaseSection`）。
 * 2026-12-02：段头上内边距从 14 提到 18（去掉整段底色后，靠留白与加重的段间线分层），
 * 这个常数同步 26 → 30；不同步的后果是时间轴圆点比标题矮半行，一眼看得出没对齐。
 */
const SEG_TITLE_CENTER = 30

/**
 * 程序链的时间轴点 + 上下连接线（几段靠它连成一条链，而不是几张互不相干的卡）。
 *
 * 对齐的是段头**标题行的行盒中心**，不是段头块的中心：段头用 `items-baseline` 把标题
 * 和右侧 27px 的按钮对齐基线，标题被顶在段头最上面——按块中心摆点时，圆圈会落在标题
 * 下方半个头（实测差 5.5px，看着就是「圆圈和文案没对齐」）。
 * 线的两根端点也跟着点算，点的直径换了（已结 10 / 在办 13）线也不会错位。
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
    <div className={'flex items-baseline gap-3 py-[5px] text-[13px] ' + (full ? 'col-span-full' : '')}>
      <span className="flex-none text-[12.5px] text-muted-foreground" style={{ width: kw }}>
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
    <div className="border-t border-border-light px-[18px] pt-3.5 pb-[15px] first:border-t-0 first:pt-[15px]">
      <div className="mb-[9px] flex items-center gap-2">
        <h4 className="text-[11px] font-[650] tracking-[0.07em] text-muted-foreground/80">{title}</h4>
        {action && <span className="ml-auto">{action}</span>}
      </div>
      {children}
    </div>
  )
}

/**
 * 视图切换小段按钮（日志/文件夹、按案由/按程序）。
 *
 * 从 `CaseSection` 提上来：案件总览的分组开关用的是同一个控件，同一页里出现两种
 * 长着不一样的分段按钮，读起来就像两套设计。
 */
export function SegBtn({ active, onClick, children }: { active: boolean; onClick: () => void; children: string }) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={
        'cursor-pointer rounded-[5px] px-2 py-[2px] text-[11px] leading-[1.5] transition-colors ' +
        (active ? 'bg-secondary font-[620] text-secondary-foreground' : 'text-muted-foreground hover:text-foreground')
      }
    >
      {children}
    </button>
  )
}

/** 右栏文字小动作（＋ 新增） */
export function RailAction({ onClick, children }: { onClick: () => void; children: ReactNode }) {
  return (
    <button type="button" className="text-[11px] text-muted-foreground transition-colors hover:text-foreground" onClick={onClick}>
      {children}
    </button>
  )
}

/** 行内复制小字按钮（右栏电话 / 证号） */
export function CopyText({ text, label = '复制', onCopy }: { text: string; label?: string; onCopy: (text: string) => void }) {
  return (
    <button
      type="button"
      className="flex-none px-0.5 text-[10.5px] text-muted-foreground/70 transition-colors hover:text-foreground"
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
          {i > 0 && <span className="mx-[7px] text-border">·</span>}
          {p.k && <span>{p.k} </span>}
          {p.onClick ? (
            /* 可点段：保留原来的字重（strong 仍是 620），只加虚线下划线 + 手型，
               让人知道这里能点；不加色，避免在灰底 meta 行里抢注意力。 */
            <button
              type="button"
              onClick={p.onClick}
              title={p.title}
              className={
                'cursor-pointer underline decoration-dotted underline-offset-3 transition-colors hover:text-foreground ' +
                (p.strong ? 'font-[620] text-secondary-foreground' : '')
              }
            >
              {p.v}
            </button>
          ) : p.strong ? (
            <b className="font-[620] text-secondary-foreground">{p.v}</b>
          ) : (
            p.v
          )}
        </span>
      ))}
    </div>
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
      <ErrorBlock error={error} fallback={error} onRetry={onRetry} retryText="重试" className="px-5 py-4 text-sm" />
      <div className="mt-2 text-center text-sm">
        <Link to="/projects" className="cursor-pointer underline underline-offset-3">
          返回列表
        </Link>
      </div>
    </main>
  )
}
