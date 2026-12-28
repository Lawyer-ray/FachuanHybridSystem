/**
 * 系统配置控制台的单行紧凑吸顶命令条：搜索框 + 状态筛选胶囊 + 展开/收起 + 新增配置 + 运维下拉菜单。
 */
import type { RefObject } from 'react'
import {
  AlertTriangle,
  ChevronDown,
  ChevronsDownUp,
  ChevronsUpDown,
  DatabaseZap,
  ExternalLink,
  MoreHorizontal,
  Plus,
  RefreshCw,
  Search,
  Sparkles,
  X,
} from 'lucide-react'
import { Button } from '@/components/ui/button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { cn } from '@/lib/utils'
import type { SystemConfigStats } from '../../domain'
import type { ConfigFilterKind } from '../../types'

interface ConfigCommandBarProps {
  searchInputRef: RefObject<HTMLInputElement | null>
  searchQuery: string
  onSearchQueryChange: (value: string) => void
  filter: ConfigFilterKind
  onFilterChange: (next: ConfigFilterKind) => void
  stats: SystemConfigStats
  showExpandToggle: boolean
  allExpanded: boolean
  onToggleExpandAll: () => void
  onOpenCreate: () => void
  initPending: boolean
  clearCachePending: boolean
  onInitDefaults: () => void
  onClearCache: () => void
  onRefresh: () => void
}

export function ConfigCommandBar({
  searchInputRef,
  searchQuery,
  onSearchQueryChange,
  filter,
  onFilterChange,
  stats,
  showExpandToggle,
  allExpanded,
  onToggleExpandAll,
  onOpenCreate,
  initPending,
  clearCachePending,
  onInitDefaults,
  onClearCache,
  onRefresh,
}: ConfigCommandBarProps) {
  const filterChips: Array<{ id: ConfigFilterKind; label: string; count: number; show: boolean }> = [
    { id: 'all', label: '全部', count: stats.total, show: true },
    { id: 'unconfigured', label: '未设置', count: stats.unconfigured, show: true },
    { id: 'secret', label: '敏感项', count: stats.secretCount, show: true },
    { id: 'inactive', label: '已禁用', count: stats.inactiveCount, show: stats.inactiveCount > 0 },
    { id: 'alert', label: '解密异常', count: stats.alertCount, show: stats.alertCount > 0 },
  ]

  return (
    <div className="sticky top-[calc(var(--app-navbar-h)+8px)] z-10 flex flex-wrap items-center gap-2 rounded-panel border border-border bg-card/95 p-2 shadow-sm backdrop-blur-[2px]">
      <div className="relative min-w-[180px] flex-1">
        <Search
          className="pointer-events-none absolute top-1/2 left-2.5 size-3.5 -translate-y-1/2 text-muted-foreground"
          aria-hidden
        />
        <input
          ref={searchInputRef}
          type="search"
          value={searchQuery}
          onChange={(e) => onSearchQueryChange(e.target.value)}
          placeholder="搜索配置键、中文说明或值…"
          aria-label="搜索系统配置"
          className="h-8 w-full rounded-ctl border border-border bg-background pr-8 pl-8 text-small text-foreground placeholder:text-muted-foreground outline-none focus-visible:border-ring focus-visible:ring-2 focus-visible:ring-ring/40"
        />
        {searchQuery ? (
          <button
            type="button"
            aria-label="清除搜索"
            onClick={() => onSearchQueryChange('')}
            className="absolute top-1/2 right-1.5 grid size-6 -translate-y-1/2 place-items-center rounded-ctl text-muted-foreground hover:bg-secondary hover:text-foreground"
          >
            <X className="size-3" />
          </button>
        ) : null}
      </div>

      <div className="flex flex-wrap items-center gap-1" role="group" aria-label="按状态筛选配置">
        {filterChips
          .filter((chip) => chip.show)
          .map((chip) => {
            const active = filter === chip.id
            return (
              <button
                key={chip.id}
                type="button"
                aria-pressed={active}
                onClick={() => onFilterChange(chip.id)}
                className={cn(
                  'inline-flex h-7 items-center gap-1 rounded-ctl px-2 text-meta transition-colors outline-none',
                  'focus-visible:ring-2 focus-visible:ring-ring/50',
                  active
                    ? 'bg-foreground font-semibold text-background'
                    : 'border border-border bg-background text-secondary-foreground hover:bg-secondary',
                )}
              >
                {chip.id === 'alert' ? <AlertTriangle className="size-3" aria-hidden /> : null}
                <span>{chip.label}</span>
                <span className="tabular-nums opacity-80">{chip.count}</span>
              </button>
            )
          })}
      </div>

      <div className="ml-auto flex items-center gap-1.5">
        {showExpandToggle ? (
          <Button
            type="button"
            variant="ghost"
            size="sm"
            className="h-8 px-2 text-meta"
            onClick={onToggleExpandAll}
            title={allExpanded ? '全部收起' : '全部展开'}
          >
            {allExpanded ? (
              <ChevronsDownUp className="size-3.5" aria-hidden />
            ) : (
              <ChevronsUpDown className="size-3.5" aria-hidden />
            )}
            <span className="hidden @min-[680px]:inline">{allExpanded ? '收起' : '展开'}</span>
          </Button>
        ) : null}

        <Button type="button" size="sm" className="h-8" onClick={onOpenCreate}>
          <Plus className="size-3.5" aria-hidden />
          新增配置
        </Button>

        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button type="button" variant="outline" size="sm" className="h-8 px-2.5" aria-label="更多配置运维操作">
              <MoreHorizontal className="size-3.5" aria-hidden />
              <ChevronDown className="size-3 text-muted-foreground" aria-hidden />
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end" className="w-52">
            <DropdownMenuItem disabled={initPending} onSelect={onInitDefaults}>
              <Sparkles className="size-3.5" aria-hidden />
              初始化缺失的默认配置
            </DropdownMenuItem>
            <DropdownMenuItem disabled={clearCachePending} onSelect={onClearCache}>
              <DatabaseZap className="size-3.5" aria-hidden />
              清除配置缓存
            </DropdownMenuItem>
            <DropdownMenuItem onSelect={onRefresh}>
              <RefreshCw className="size-3.5" aria-hidden />
              刷新配置列表
            </DropdownMenuItem>
            <DropdownMenuSeparator />
            <DropdownMenuItem asChild>
              <a href="/admin/core/systemconfig/" target="_blank" rel="noreferrer" className="no-underline">
                <ExternalLink className="size-3.5" aria-hidden />
                打开 Django 原始页
              </a>
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </div>
    </div>
  )
}
