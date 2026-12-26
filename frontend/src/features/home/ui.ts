import { SMALL_OUTLINE_BTN } from '@/components/shared/button-styles'
import { BTN_PRIMARY as BTN_PRIMARY_CLS, PANEL as PANEL_CLS, ROW_BTN as ROW_BTN_CLS } from '@/components/shared/panel-styles'

/** 阅读器风格的小描边按钮（与 material-prep reader/ui.ts 的 PBTN 同款，上提 shared 共用） */
export const BTN = SMALL_OUTLINE_BTN

/**
 * 纯图标的小描边按钮（日历上/下月切换）。
 * 这里必须单独定义而不能在 BTN 后面拼 'px-0'：BTN 自带 px-[13px]，
 * 后拼的 px-0 会被它覆盖（Tailwind 不保证后拼接者优先），padding 仍是 13px，
 * 28px 宽的按钮内容区只剩 2px，图标（本应 14px）被压成 0 宽——表现为"图标丢了"。
 */
export const BTN_ICON =
  'flex h-[30px] w-[28px] flex-none items-center justify-center rounded-ctl border border-border bg-transparent text-secondary-foreground transition-colors hover:bg-secondary hover:text-foreground hover:border-zinc-300 pointer-coarse:h-11 pointer-coarse:w-11'

/** 深色主操作按钮（记一笔 / 提交 / 转换 / 计算）：与 shared/panel-styles 同款，直接复用 */
export const BTN_PRIMARY = BTN_PRIMARY_CLS

/** 危险操作描边按钮（停止并删除任务等破坏性动作，配两段确认使用） */
export const BTN_DANGER =
  'flex h-[30px] flex-none items-center gap-1.5 rounded-ctl border border-status-red/40 bg-status-red-bg px-[12px] text-small font-medium text-status-red-fg transition-colors hover:border-status-red/60 hover:bg-status-red/10 disabled:cursor-not-allowed disabled:opacity-45'

/** 首页面板（白卡）：与 shared/panel-styles 逐字同款，直接复用（避免两份手抄漂移） */
export const PANEL = PANEL_CLS

/** 工具卡内的输入控件。聚焦只有“描边换色”一种反馈：原先那圈 3px/5% 的贴边光晕是装饰，
 *  按 DESIGN.md §3（阴影只留 shadow-sm / shadow-md）砍掉了，box-shadow 过渡也随之删 */
export const FIELD =
  'w-full rounded-card border border-input bg-background px-[9px] py-[7px] text-small text-foreground outline-none transition-[border-color] placeholder:text-muted-foreground focus:border-ring/40'

/** 面板标题行的小胶囊（计数） */
export const COUNT_PILL =
  'rounded-pill border border-border bg-secondary px-[8px] py-[1px] text-meta font-semibold text-muted-foreground'

/** 行内小按钮：描边风格（工具卡结果行 / 历史弹窗行操作 / 法院短信成功弹窗）—— 复用 shared 版 */
export const ROW_BTN = ROW_BTN_CLS
