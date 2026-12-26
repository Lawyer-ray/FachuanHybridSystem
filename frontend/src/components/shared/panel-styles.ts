/**
 * 跨 feature 共用的面板 / 行按钮 class 常量。
 *
 * 与 button-styles.ts 同口径：字符串常量而非组件，供各 feature 的 ui.ts
 * 作基底拼接。收敛到 shared 是因为 ≥2 个 feature（home / payment-intake）
 * 逐字同款——两份手抄必然漂移（提权规则见 frontend/CLAUDE.md）。
 */

/** 首页面板（白卡）：rounded-panel + 细边 + 容器档阴影（DESIGN.md §3：容器只准 shadow-sm） */
export const PANEL = 'rounded-panel border border-border bg-card shadow-sm'

/** 行内小按钮：描边风格（列表行操作 / 工具卡结果行） */
export const ROW_BTN =
  'flex h-[26px] flex-none items-center gap-1 rounded-ctl border border-border bg-card px-2 text-micro font-medium text-secondary-foreground transition-colors hover:bg-secondary hover:text-foreground disabled:cursor-not-allowed disabled:opacity-50 pointer-coarse:min-h-11'

/** 深色主操作按钮（确认 / 提交 / 计算） */
export const BTN_PRIMARY =
  'flex h-[32px] flex-none items-center justify-center gap-1.5 rounded-card bg-foreground px-[14px] text-small font-semibold text-background transition-opacity hover:opacity-85 disabled:cursor-not-allowed disabled:opacity-45 pointer-coarse:min-h-11'
