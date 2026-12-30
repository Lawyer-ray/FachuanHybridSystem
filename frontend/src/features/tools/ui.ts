import { SMALL_OUTLINE_BTN } from '@/components/shared/button-styles'
import { BTN_PRIMARY as BTN_PRIMARY_CLS, PANEL as PANEL_CLS, ROW_BTN as ROW_BTN_CLS } from '@/components/shared/panel-styles'

/**
 * 小工具域（features/tools）的样式常量。
 *
 * 与 `features/home/ui.ts` 逐字同源（同一批 shared 常量），只是导出名面向工具卡与
 * 小工具页：工具卡从 home 拆到本域后，不再反向依赖 home 的私有 ui。
 */

export const BTN = SMALL_OUTLINE_BTN

export const BTN_ICON =
  'flex h-[30px] w-[28px] flex-none items-center justify-center rounded-ctl border border-border bg-transparent text-secondary-foreground transition-colors hover:bg-secondary hover:text-foreground hover:border-zinc-300 pointer-coarse:h-11 pointer-coarse:w-11'

export const BTN_PRIMARY = BTN_PRIMARY_CLS

export const BTN_DANGER =
  'flex h-[30px] flex-none items-center gap-1.5 rounded-ctl border border-status-red/40 bg-status-red-bg px-[12px] text-small font-medium text-status-red-fg transition-colors hover:border-status-red/60 hover:bg-status-red/10 disabled:cursor-not-allowed disabled:opacity-45'

export const PANEL = PANEL_CLS

export const FIELD =
  'w-full rounded-card border border-input bg-background px-[9px] py-[7px] text-small text-foreground outline-none transition-[border-color] placeholder:text-muted-foreground focus:border-ring/40'

export const COUNT_PILL =
  'rounded-pill border border-border bg-secondary px-[8px] py-[1px] text-meta font-semibold text-muted-foreground'

export const ROW_BTN = ROW_BTN_CLS
