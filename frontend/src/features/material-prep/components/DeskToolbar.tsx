import { useEffect, useRef, type ReactNode } from 'react'
import { ChevronDown, FolderCog, Inbox, LayoutGrid, List, Loader2, Search } from 'lucide-react'
import { toast } from 'sonner'

import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { cn } from '@/lib/utils'
import {
  COURT_SMS_UNAVAILABLE_NOTE,
  INBOX_SELECTABLE_SOURCES,
  inboxSourceLabel,
} from '../inbox/constants'
import { useSyncSources } from '../inbox/hooks/use-sync-sources'
import { SyncButton } from '../inbox/components/SyncButton'
import { STAGE_DEFAULT_VIEW } from './desk-toolbar-types'
import type { DeskToolbarHandlers, DeskToolbarSlots, DeskViewMode } from './desk-toolbar-types'
import type { InboxSourceFilter } from '../inbox/types'
import type { PrepStage } from '../stages'

/**
 * 预处理页的**统一工具栏**：四个阶段共用这一条，各阶段只声明自己用哪些槽位。
 *
 * ═══ 为什么上提到这里，而不是各阶段各造一条 ═══
 * 以前只有收件箱阶段有筛选条（来源菜单 / 未读 / 搜索 / 同步），材料包阶段完全
 * 没有——同一个页面的两个阶段长得像两个页面。现在工具栏由 DeskPage 渲染，
 * 槽位由 `toolbarSlotsFor(stage)` 决定（契约见 desk-toolbar-types.ts），
 * 阶段切换时工具栏本身不消失，只是槽位变化，视觉上仍是同一页。
 *
 * ═══ 为什么同步状态机与它的提示都在这里 ═══
 * 同步是**通过工具栏发起的动作**：按钮作用于当前选中的来源档位，而档位选中态
 * 就住在工具栏的 handlers 里。状态机（轮询到完成、窗口天数回显）只依赖 `source`
 * 一个入参，本地创建即可，不必把 SyncResult 一路透传。
 *
 * 完成提示也必须跟着状态机走：状态机埋在哪，`idle + newCount` 这个跃迁就发生在哪。
 * 以前状态机在收件箱列表里，提示也在那里；按钮上提到工具栏后如果提示留在原处，
 * 转发的那份状态机永远 idle，这条提示就静默丢了。
 *
 * 收件箱的列表主体（InboxList）**不再**渲染筛选条——它只负责消息列表；
 * 筛选一律走这里，避免同一条筛选出现两份、两份状态各自漂移。
 */
export function DeskToolbar({
  stage,
  slots,
  handlers,
}: {
  stage: PrepStage
  slots: DeskToolbarSlots
  handlers: DeskToolbarHandlers
}) {
  // hook 必须无条件调用（档位切到材料包时同步按钮不渲染，但状态机不能被条件调用）；
  // 非收件箱阶段也不显示同步按钮，后端不会因此被额外同步一次——`run` 只在点击时才发请求。
  const source = handlers.source ?? 'all'
  const sync = useSyncSources(source)

  // 同步结束的提示：newCount 非空说明拿到了新增条数；state 回落 background
  // 说明轮询超时仍在后台跑，两种都要告诉用户，否则点了没反应会被当成坏了
  const prevSyncState = useRef(sync.state)
  useEffect(() => {
    const prev = prevSyncState.current
    prevSyncState.current = sync.state
    if (prev === 'syncing' && sync.state === 'idle' && sync.syncError) {
      toast.error(sync.syncError)
    } else if (prev === 'syncing' && sync.state === 'idle' && sync.newCount) {
      toast.success(`同步完成，新增 ${sync.newCount} 条消息`)
    } else if (prev === 'syncing' && sync.state === 'background') {
      toast.info('同步仍在后台进行，稍后刷新查看')
    }
  }, [sync.state, sync.newCount, sync.syncError])

  const hasLeft = slots.sources || slots.unread
  const hasRight = slots.search || slots.archiveSettings || slots.sync || slots.viewToggle

  return (
    <div
      className="flex flex-wrap items-center gap-1.5 border-b border-border px-4 py-2.5"
      data-testid="desk-toolbar"
      data-stage={stage}
    >
      {slots.sources && <SourceMenu source={source} onSourceChange={handlers.onSourceChange} />}
      {slots.unread && <UnreadToggle {...handlers} />}
      {hasLeft && hasRight && <span className="mx-1 h-4 w-px bg-border" aria-hidden />}
      {/* 窄屏：右侧那组（搜索 / 同步 / 视图切换）单独占一行——留在来源菜单后面会被
          挤成半截，搜索框原本固定 200px 还会把整条工具栏顶出横向滚动 */}
      <div className="ml-auto flex items-center gap-1.5 max-[680px]:ml-0 max-[680px]:w-full">
        {slots.search && (
          <SearchBox
            search={handlers.search ?? ''}
            onSearchChange={handlers.onSearchChange}
            searching={handlers.searching}
          />
        )}
        {/* 归档设置：与同步同属「对来源做事」的一组，所以紧贴它之前。
            它自己带来源下拉（只列 imap），不跟随左边档位。
            纯图标按钮：工具栏已经够密，完整语义由 aria-label + title 承担 */}
        {slots.archiveSettings && <ArchiveSettingsButton onClick={handlers.onArchiveSettings} />}
        {/* 同步：作用域就是左边选中的档位，贴着来源菜单放才能看出对应关系 */}
        {slots.sync && <SyncButton source={source} sync={sync} />}
        {slots.viewToggle && (
          // 兜底取该阶段的缺省形态，而不是写死 'grid'：写死会让「收了槽位但忘了传
          // viewMode」的路径显示成「卡片已选中」，而主区域其实渲染的是别的形态。
          <ViewToggle
            viewMode={handlers.viewMode ?? STAGE_DEFAULT_VIEW[stage]}
            onViewModeChange={handlers.onViewModeChange}
          />
        )}
      </div>
    </div>
  )
}

/**
 * 「邮件自动归档设置」入口（纯图标）。
 *
 * 它不直接发请求，也不持弹窗状态：只回传一个意图，弹窗开关与挂载在 DeskPage
 * （同 `use-desk-dialogs` 的其余浮层）。
 */
function ArchiveSettingsButton({ onClick }: { onClick?: () => void }) {
  return (
    <button
      type="button"
      onClick={() => onClick?.()}
      aria-label="邮件自动归档设置"
      title="邮件自动归档设置"
      className="flex h-[28px] w-[28px] flex-none items-center justify-center rounded-ctl border border-input bg-background text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground pointer-coarse:h-11 pointer-coarse:w-11"
    >
      <FolderCog className="h-3.5 w-3.5" aria-hidden />
    </button>
  )
}

/**
 * 来源菜单：一个标题即当前档位，展开才能切。
 *
 * ═══ 为什么从「四个实心药丸」改成一个下拉 ═══
 * 这四个药丸只回答一个问题：「我在看哪个来源」。它不带数字、不换页面、不执行
 * 动作——用「实心按钮」这种主操作用量去承载一个布尔值，形态和信息量是错配的。
 * 而它占的是工具栏最左、最贵的一段：每多一个档位就多一个药丸宽度，第 4 个
 * （法院短信）还是通往空态的。改成下拉后：收件箱阶段的可点元素 8 → 5
 * （来源从 4 个药丸收成 1 个菜单），档位从「一排按钮」变成「一个标题 + 一份菜单」。
 *
 * ═══ 为什么用单选组而不是普通菜单项 ═══
 * 档位是互相排斥的单一选择，`menuitemradio` + `aria-checked` 是这件事的原生语义：
 * 读屏会说「已选中」，而不是只说「按钮」。
 *
 * ═══ 为什么标题直接写档位名而不是「来源：全部」═══
 * 菜单里只有来源一项，标题占位的那点字面量不值得再占一行宽度；「来源」这层含义
 * 由左侧的收件箱图标和 `aria-label` 承担。
 */
function SourceMenu({
  source,
  onSourceChange,
}: {
  source: InboxSourceFilter
  onSourceChange?: (s: InboxSourceFilter) => void
}) {
  const current = inboxSourceLabel(source)
  return (
    <DropdownMenu>
      <DropdownMenuTrigger
        // 可访问名带「收件箱来源」：可见文案只有一个档位名，光念「邮箱」听不出
        // 这是筛选器还是当前位置。测试也靠这个名字区分「档位」与「同步按钮」。
        aria-label={`收件箱来源：${current}`}
        title="切换收件箱来源"
        className={cn(
          'flex h-[28px] flex-none items-center gap-1.5 rounded-ctl border border-input bg-background px-2.5 text-small font-medium text-secondary-foreground transition-colors pointer-coarse:h-11 pointer-coarse:px-3',
          'hover:bg-secondary hover:text-foreground data-[state=open]:bg-secondary',
        )}
      >
        <Inbox className="h-3.5 w-3.5 flex-none text-muted-foreground" aria-hidden />
        {current}
        <ChevronDown className="h-3 w-3 flex-none text-muted-foreground" aria-hidden />
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="min-w-[152px]">
        <DropdownMenuRadioGroup
          value={source}
          // Radix 给的是 `string`，而合法值只有「可选档位」那几个 key（不等于整个
          // `InboxSourceFilter`）。用查表收窄而不是 `v as InboxSourceFilter`：断言会把
          // 这层域信息抹掉，查表则把不合法的值直接丢掉。
          onValueChange={(v) => {
            const picked = INBOX_SELECTABLE_SOURCES.find((tab) => tab.key === v)
            if (picked) onSourceChange?.(picked.key)
          }}
        >
          {INBOX_SELECTABLE_SOURCES.map((tab) => (
            <DropdownMenuRadioItem key={tab.key} value={tab.key} className="text-small">
              {tab.label}
            </DropdownMenuRadioItem>
          ))}
        </DropdownMenuRadioGroup>
        {/* 「法院短信」不在可选档位里（收件箱不读那张表，选了永远是空）。
            在这里留一行说明而不是发一个永远空的菜单项：不装的通路要说出来，
            否则用户会以为是自己没找到入口。不可点，也不占档位。 */}
        <DropdownMenuSeparator />
        {/* 用 `DropdownMenuLabel` 而不是裸 `<p>`：菜单容器是 `role="menu"`，只接受
            menuitem* / group / separator 这类子节点；裸段落不合 ARIA 菜单内容模型。
            Label 仍不可聚焦（它也进不了方向键序列），但语义上合法。
            文案取自常量，与空态引导的标题共用一句，避免两处措辞漂移。 */}
        <DropdownMenuLabel className="px-2 py-1.5 text-meta font-normal leading-relaxed text-muted-foreground">
          {COURT_SMS_UNAVAILABLE_NOTE}
        </DropdownMenuLabel>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

/**
 * 未读开关 + 未读数。
 *
 * 计数按「当前筛选结果里的未读」算（由 `DeskPage` / `use-desk-filters` 派生）：顶栏数字要和眼前
 * 这批消息对得上，对全库另发一个请求会得到一个解释不了的大数。
 */
function UnreadToggle({
  unreadOnly,
  onUnreadOnlyChange,
  unreadCount,
}: DeskToolbarHandlers) {
  const count = unreadCount ?? 0
  return (
    <button
      type="button"
      onClick={() => onUnreadOnlyChange?.(!unreadOnly)}
      aria-pressed={Boolean(unreadOnly)}
      className={cn(
        'flex items-center gap-1 rounded-ctl px-2.5 py-1 text-small font-medium transition-colors pointer-coarse:min-h-11',
        unreadOnly
          ? 'bg-foreground text-background'
          : 'text-secondary-foreground hover:bg-secondary hover:text-foreground',
      )}
    >
      未读
      {count > 0 && (
        <span
          className={cn(
            'rounded-pill px-1 text-micro font-semibold',
            unreadOnly ? 'bg-background/20 text-background' : 'bg-status-blue-bg text-status-blue',
          )}
        >
          {count}
        </span>
      )}
    </button>
  )
}

/** 搜索框：后端 pg_trgm 索引，全库范围搜（不是只搜眼前这 200 条） */
function SearchBox({
  search,
  onSearchChange,
  searching,
}: {
  search: string
  onSearchChange?: (v: string) => void
  searching?: boolean
}) {
  return (
    <label className="flex h-[28px] w-[200px] items-center gap-1.5 rounded-ctl border border-input bg-background px-2 transition-colors focus-within:border-ring/40 max-[680px]:w-auto max-[680px]:min-w-0 max-[680px]:flex-1 pointer-coarse:h-11">
      <Search className="h-3.5 w-3.5 flex-none text-muted-foreground" aria-hidden />
      <input
        value={search}
        onChange={(e) => onSearchChange?.(e.target.value)}
        placeholder="搜主题 / 发件人"
        aria-label="搜索收件箱"
        className="min-w-0 flex-1 bg-transparent text-small outline-none placeholder:text-muted-foreground"
      />
      {searching && search && <Loader2 className="h-3 w-3 flex-none animate-spin text-muted-foreground" />}
    </label>
  )
}

const VIEW_MODES: { key: DeskViewMode; label: string; icon: ReactNode }[] = [
  { key: 'list', label: '列表', icon: <List className="h-3.5 w-3.5" aria-hidden /> },
  { key: 'grid', label: '卡片', icon: <LayoutGrid className="h-3.5 w-3.5" aria-hidden /> },
]

/**
 * 「列表 / 卡片」切换：同一批材料的两种排布，不是两套数据。
 *
 * 用分段控件而非下拉：只有两个选项，一眼能看出当前是哪种、另一种去哪点。
 */
function ViewToggle({
  viewMode,
  onViewModeChange,
}: {
  viewMode: DeskViewMode
  onViewModeChange?: (m: DeskViewMode) => void
}) {
  return (
    <div className="flex items-center gap-0.5 rounded-ctl border border-input bg-background p-[2px]">
      {VIEW_MODES.map((m) => (
        <button
          key={m.key}
          type="button"
          onClick={() => onViewModeChange?.(m.key)}
          aria-pressed={viewMode === m.key}
          title={m.label}
          className={cn(
            'flex items-center gap-1 rounded-ctl px-2 py-1 text-small font-medium whitespace-nowrap transition-colors pointer-coarse:min-h-11',
            viewMode === m.key
              ? 'bg-secondary text-foreground'
              : 'text-muted-foreground hover:text-foreground',
          )}
        >
          {m.icon}
          {m.label}
        </button>
      ))}
    </div>
  )
}
