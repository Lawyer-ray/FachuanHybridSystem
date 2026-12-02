import type { ReactNode } from 'react'
import { AlertTriangle, Loader2 } from 'lucide-react'

import type { ActionRun } from './use-action-session'
import { ActionButton } from './ui'

/**
 * 「办理」抽屉里的两件小原件：**分组抬头** 与 **动作行**。
 *
 * ═══ 层级说明为什么只剩在抽屉抬头，不在分组上 ═══
 * 这些动作分属两个层级，而这层区别在数据模型里是明确的：
 *   - **项目级**（合同）：OA 建卷按委托建，一审/二审/执行**共用同一个 OA 卷**；
 *     开票按合同走、项目归档整个委托一起结案。所以它们**跟当前审级无关**。
 *   - **本案级**（案件）：一张网立案、申请担保、所函与用印都是**这个审级**的事，换审级要重做。
 * 旧版把四行平铺在一个标题叫「办理 · 一审」的抽屉里，读起来像「OA 立案也是一审
 * 的动作、二审要再立一次 OA」——那是错的，且错得会导致重复建卷。
 * 曾经靠每个分组头上的一枚 `项目级 / 本案级` 小标来兜这个区别；现在作用域由**抽屉本身**
 * 表达（从案件卡进 = 只有本案级，从页头进 = 只有项目级，见 `CaseActionsSheet`），
 * 一枚「一屏里全都是本案级」的标签就成了纯噪点，所以删掉了。
 */

/** 分组：浅底卡包住若干动作行；抬头一行标题 + 一句话说明（不要说明就传 `desc={null}`） */
export function ActionGroup({
  title,
  desc,
  children,
}: {
  title: string
  desc: string | null
  children: ReactNode
}) {
  return (
    <section className="mt-[18px] first:mt-0">
      <h3 className="mb-1.5 text-[12.5px] font-[660] tracking-[-0.005em]">{title}</h3>
      {desc && <p className="mb-2.5 text-[11.5px] leading-[1.65] text-muted-foreground">{desc}</p>}
      {/* 行分隔用 --border（#e4e4e7）而不是 --border-light（#f4f4f5）：卡内四行挤在
          520px 宽的抽屉里，分隔线淡到看不见时整块就糊成一坨（旧版就是这个毛病） */}
      <div className="divide-y divide-border overflow-hidden rounded-[12px] border border-border bg-card">
        {children}
      </div>
    </section>
  )
}

/**
 * 一行 = 图标 + 标题 + 一句就绪状态 +（可选）禁用原因 +（运行时）后端原话 + 一个按钮。
 *
 * 按钮尺寸用页面同款 `ActionButton`（27px/11.5px），不用 `Button`(36px)：
 * 抽屉里 3~4 行的实心大按钮会把半屏压成一片黑，主次全都一样重。
 * 一组只给**一个** dark —— 组内主次就靠它。
 */
export function ActionRow({
  icon,
  title,
  meta,
  extras,
  warn,
  disabledHint,
  run,
  action,
  actionTitle,
  secondary,
  dark,
  disabled,
  onAction,
}: {
  icon: ReactNode
  title: string
  /** 中立就绪状态（「法院账号已配 · 佛山市顺德区人民法院」），一行灰字 */
  meta?: string
  /**
   * 行内附加内容（报价表 / 被申请人多选 / 保险公司下拉）。
   *
   * 以前这些只能塞进弹窗：一行里摆不下四个控件，就干脆开个窗让人离开抽屉。但「询价 →
   * 选公司 → 申请担保」是一条**连续**的链，开到弹窗里等于把一条线切成两屏；抽屉本来就是
   * 520px 的侧栏，附加内容直接在行下面接着写反而最短。控件仍由调用方持有，
   * 这里只负责给它们一个和 meta 同宽的落点。
   */
  extras?: ReactNode
  /**
   * 前置条件缺失 / 不可逆提醒，琥珀色 —— 这是「为什么点不了」。
   *
   * **能用 `disabledHint` 就别用它**：一行里再挂一段黄字，窄抽屉里必然折行，
   * 而它要回答的只是「鼠标为什么点不动」。只有「不点也要知道」的事（例如不可逆提醒）
   * 才值得占一行正文。
   */
  warn?: string
  /**
   * 按钮为什么点不了：**只进 tooltip，不占行内文字**。
   *
   * 禁用的 `<button>` 在 Chrome 里既不派发 mouse 事件、也不显示 `title`，所以这里由
   * 外层 `<span>` 挂 `title` —— 悬浮在灰按钮上照样能看到原因。
   */
  disabledHint?: string
  run?: ActionRun | null
  action: string
  /** 按钮 tooltip：把被截断的长原因（缺哪几份案卷）完整放这里 */
  actionTitle?: string
  /**
   * 行内次要动作（一个小文字链）：主按钮是本机直开时，这里放「用服务端自动做一遍」那种
   * 慢但省事的备选。**不做成第二个按钮**——两个同尺寸按钮并排会让人以为要选一个。
   */
  secondary?: { text: string; running?: boolean; onAction: () => void }
  dark?: boolean
  disabled?: boolean
  onAction: () => void
}) {
  return (
    <div className="flex items-start gap-3 px-3.5 py-3">
      <span className="mt-[1px] grid size-[26px] flex-none place-items-center rounded-[8px] border border-border-light bg-secondary/60 text-secondary-foreground">
        {icon}
      </span>
      <div className="min-w-0 flex-1">
        <span className="text-[13px] leading-[1.5] font-[640]">{title}</span>
        {meta && <p className="mt-[3px] text-[11.5px] leading-[1.55] text-muted-foreground">{meta}</p>}
        {extras && <div className="mt-2">{extras}</div>}
        {warn && (
          <p className="mt-[3px] flex items-start gap-1 text-[11px] leading-[1.55] text-status-yellow">
            <AlertTriangle className="mt-[2.5px] size-[11px] flex-none" aria-hidden />
            <span className="min-w-0">{warn}</span>
          </p>
        )}
        {secondary && (
          <button
            type="button"
            disabled={secondary.running}
            onClick={secondary.onAction}
            className="mt-[3px] flex items-center gap-1 text-[11px] text-muted-foreground underline underline-offset-2 transition-colors hover:text-foreground disabled:opacity-55"
          >
            {secondary.running && <Loader2 className="size-[10px] animate-spin" aria-hidden />}
            {secondary.text}
          </button>
        )}
        {run && (
          <p
            className={
              'mt-1.5 flex items-start gap-1.5 rounded-[7px] bg-secondary/50 px-2 py-1 text-[11px] leading-[1.5] break-all ' +
              (run.running ? 'text-status-blue' : 'text-secondary-foreground')
            }
          >
            {run.running && <Loader2 className="mt-[2px] size-[11px] flex-none animate-spin" aria-hidden />}
            <span className="min-w-0">{run.text}</span>
          </p>
        )}
      </div>
      {/* 禁用的 button 不吃 hover、也不显示 title：原因挂在外层 span 上才看得见 */}
      <span className="flex-none" title={disabled ? (disabledHint ?? actionTitle) : undefined}>
        <ActionButton
          sm
          dark={dark}
          disabled={disabled || run?.running}
          title={actionTitle}
          onClick={onAction}
        >
          {action}
        </ActionButton>
      </span>
    </div>
  )
}
