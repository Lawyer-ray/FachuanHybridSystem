/**
 * 跨 feature 共用的按钮 class 常量（home / material-prep 两域逐字同款）。
 *
 * 字符串常量而非组件：这些样式只在两域的 ui.ts 里作基底（拼接 / 直接引用），
 * 收敛到 shared 是为了两份手抄不再漂移（shared 提权规则：≥2 feature 共用）。
 */

/** 30px 高的小描边按钮（阅读器工具组 / 首页面板头部同款） */
export const SMALL_OUTLINE_BTN =
  'flex h-[30px] flex-none items-center gap-1 rounded-ctl border border-border bg-transparent px-[13px] text-small font-medium text-secondary-foreground transition-colors hover:bg-secondary hover:text-foreground hover:border-muted-foreground/40 pointer-coarse:min-h-11'

/**
 * Sheet 头部右浮动的主动作（「详情 →」/「打开 360 →」）。
 *
 * `mr-[30px]` 不是随手写的：`SheetHeader` 自带 `px-6`，而关闭 X 是 `absolute right-4`
 * + `size-[30px]`，24 + 30 = 54px 才是「按钮右边缘正好让开 X」的位置（DealSheet 的注释
 * 里的 54px 就是这笔账）。此前这串 class 在两个抽屉里各抄一份，改动只抄一处就会错位。
 * `inline-flex items-center` 让 `<button>` 与 `<a>` 两种形态高度一致。
 */
export const SHEET_HEADER_ACTION_BTN =
  '-mt-1 float-right mr-[30px] ml-3 inline-flex h-[30px] items-center rounded-card bg-foreground px-[13px] text-small font-semibold text-background transition-opacity hover:opacity-85'
