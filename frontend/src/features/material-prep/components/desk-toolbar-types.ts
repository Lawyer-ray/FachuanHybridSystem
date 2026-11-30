import type { PrepStage } from '../stages'
import type { InboxSourceFilter } from '../inbox/types'

/**
 * 预处理主页「统一工具栏」的契约（方案 B 的骨架）。
 *
 * ═══ 为什么要有这个文件 ═══
 * 收件箱阶段与材料包三态以前各有一套自己的筛选条：
 *   · 收件箱：来源档位（当时是药丸，现为下拉菜单）+ 未读开关 + 搜索 + 同步按钮（InboxList 内部）
 *   · 待处理：没有任何筛选条
 * 结果两个阶段的主区域是两种视觉语言，"切页签像换了页面"。
 *
 * 现在把工具栏**上提到 DeskPage**，四个阶段共用同一条；各阶段只声明自己
 * 用得到哪些控件（`view` 决定显示哪些槽位），不再各造一套。
 *
 * 这份文件只放类型与常量，不放实现——三个并行改动（外壳 / 收件箱侧 /
 * 材料包侧）都依赖它，所以它必须先生成、且保持稳定。
 */

/** 主区域呈现方式。同一批数据的两种排布，不是两套数据。 */
export type DeskViewMode = 'list' | 'grid'

/**
 * 阶段 → 默认呈现方式。
 *
 * 四种阶段都默认卡片，但**理由各不相同**：
 *   · 材料包是**待办对象**，缩略图/大卡片帮助辨认哪包是什么；
 *   · 收件箱是**消息流**，曾经认为「列表才扫得动」——直到实测发现一行装一条、
 *     宽屏中间空出上千像素，一屏只装得下 11 条，而其中 7 条主题完全一样。
 *     卡片墙在 1788px 上是 5 列 22 张（一屏 2×），且长主题能占两行不被截断。
 *     列表仍是可选项（工具栏切换器 + `view-mode-pref.ts` 记住用户的选择），
 *     窄屏下卡片退化成单列、切回列表只需一次点击。
 *   · 后果要说清：卡片在**窄容器**里比行更占竖向空间（卡高 ~127px vs 行高 ~63px），
 *     所以「默认卡片」是一个面向桌面端的选择。若哪天移动端成为主场景，改这一行。
 */
export const STAGE_DEFAULT_VIEW: Record<PrepStage, DeskViewMode> = {
  inbox: 'grid',
  todo: 'grid',
  done: 'grid',
  filed: 'grid',
}

/**
 * 某个阶段是否提供「列表 / 卡片」切换。
 *
 * 四个阶段全部提供。收件箱曾经被排除在外（"数据是消息，没有卡片形态"），
 * 但消息同样是可枚举的对象，卡片墙在宽屏下的信息密度与可读性都更好——
 * 形态是**用户的偏好**而不是数据类型的属性，所以这里不再按阶段设限。
 */
export function supportsViewToggle(_stage: PrepStage): boolean {
  return true
}

/** 统一工具栏要渲染哪些槽位（由当前阶段决定，而不是各阶段自己拼 DOM）。 */
export interface DeskToolbarSlots {
  /** 来源档位菜单（仅收件箱；渲染成下拉，见 DeskToolbar 的 SourceMenu） */
  sources: boolean
  /** 未读开关 + 未读数（仅收件箱） */
  unread: boolean
  /** 搜索框（仅收件箱：材料包目前没有搜索接口） */
  search: boolean
  /** 「同步」按钮（仅收件箱） */
  sync: boolean
  /** 「邮件自动归档设置」入口（仅收件箱：它配的是邮箱来源） */
  archiveSettings: boolean
  /** 「列表 / 卡片」切换（四个阶段都有：收件箱是消息卡片，材料包是包卡片） */
  viewToggle: boolean
}

export function toolbarSlotsFor(stage: PrepStage): DeskToolbarSlots {
  const isInbox = stage === 'inbox'
  return {
    sources: isInbox,
    unread: isInbox,
    search: isInbox,
    sync: isInbox,
    archiveSettings: isInbox,
    viewToggle: supportsViewToggle(stage),
  }
}

/** 工具栏回调：只在对应槽位可见时才会被调用，各阶段可只实现关心的那几个。 */
export interface DeskToolbarHandlers {
  source?: InboxSourceFilter
  onSourceChange?: (s: InboxSourceFilter) => void
  unreadOnly?: boolean
  onUnreadOnlyChange?: (v: boolean) => void
  unreadCount?: number
  search?: string
  onSearchChange?: (v: string) => void
  searching?: boolean
  /** 打开「邮件自动归档」设置弹窗（弹窗状态住在 DeskPage，不进工具栏） */
  onArchiveSettings?: () => void
  viewMode?: DeskViewMode
  onViewModeChange?: (m: DeskViewMode) => void
}

/**
 * 主区域容器样式：四个阶段**必须**共用这一个，否则又会"切页签时框跳走"。
 *
 * 以前只有收件箱外包了圆角描边卡片、材料包网格裸铺，切换时左边的框突然
 * 消失——这是"两个页面"感的主要来源之一（另一个是工具栏）。
 */
export const DESK_SURFACE_CLASS =
  'flex min-h-0 flex-1 flex-col overflow-hidden rounded-[14px] border border-border bg-card shadow-[0_1px_2px_rgba(0,0,0,.02)]'
