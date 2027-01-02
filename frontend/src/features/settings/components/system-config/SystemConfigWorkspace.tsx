/**
 * 后端系统配置（SystemConfig）全功能管理控制台。
 */
import { useEffect, useMemo, useRef, useState } from 'react'
import { ArrowLeft } from 'lucide-react'
import { EmptyBlock, ErrorBlock, LoadingBlock } from '@/components/shared/AsyncState'
import { StatusBadge } from '@/components/shared/StatusBadge'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'
import { CATEGORY_HINTS } from '../../constants'
import { computeConfigStats, filterConfigGroups, findConfigEntry, groupProgress } from '../../domain'
import {
  useClearSystemConfigCache,
  useCreateSystemConfig,
  useDeleteSystemConfig,
  useInitDefaultSystemConfigs,
  usePatchSystemConfig,
} from '../../hooks/use-system-configs'
import type {
  ConfigFilterKind,
  SystemConfigCategoryMeta,
  SystemConfigGroup,
  SystemConfigPatchPayload,
} from '../../types'
import { CategoryIcon } from '../category-icons'
import { ConfigCommandBar } from './ConfigCommandBar'
import { ConfigEditorDrawer } from './ConfigEditorDrawer'
import { ConfigGroupCard } from './ConfigGroupCard'
import { CreateConfigDialog } from './CreateConfigDialog'

interface SystemConfigWorkspaceProps {
  groups: ReadonlyArray<SystemConfigGroup>
  categories: ReadonlyArray<SystemConfigCategoryMeta>
  loading: boolean
  error: unknown
  onRetry: () => void
  activeCategory: string | null
  onSelectCategory: (category: string | null) => void
  searchQuery: string
  onSearchQueryChange: (value: string) => void
  focusSearchSeq: number
}

export function SystemConfigWorkspace({
  groups,
  categories,
  loading,
  error,
  onRetry,
  activeCategory,
  onSelectCategory,
  searchQuery,
  onSearchQueryChange,
  focusSearchSeq,
}: SystemConfigWorkspaceProps) {
  const [filter, setFilter] = useState<ConfigFilterKind>('all')
  const [expandedCategories, setExpandedCategories] = useState<Record<string, boolean>>({})
  const [editingKey, setEditingKey] = useState<string | null>(null)
  const [createOpen, setCreateOpen] = useState(false)
  const [savingKeys, setSavingKeys] = useState<ReadonlySet<string>>(() => new Set())
  const searchInputRef = useRef<HTMLInputElement>(null)

  const patchMutation = usePatchSystemConfig()
  const createMutation = useCreateSystemConfig()
  const deleteMutation = useDeleteSystemConfig()
  const initDefaultsMutation = useInitDefaultSystemConfigs()
  const clearCacheMutation = useClearSystemConfigCache()

  useEffect(() => {
    if (focusSearchSeq > 0) {
      searchInputRef.current?.focus()
      searchInputRef.current?.select()
    }
  }, [focusSearchSeq])

  const stats = useMemo(() => computeConfigStats(groups), [groups])

  const filteredGroups = useMemo(
    () => filterConfigGroups(groups, { activeCategory, filter, query: searchQuery }),
    [groups, activeCategory, filter, searchQuery],
  )

  const currentSingleGroup = useMemo(
    () => (activeCategory ? groups.find((g) => g.category === activeCategory) ?? null : null),
    [groups, activeCategory],
  )

  const editingEntry = findConfigEntry(groups, editingKey)
  const isFiltering = Boolean(searchQuery.trim()) || filter !== 'all'
  const collapsibleMode = activeCategory === null && !isFiltering

  const isGroupExpanded = (category: string, index: number): boolean => {
    if (!collapsibleMode) return true
    if (category in expandedCategories) return Boolean(expandedCategories[category])
    return index < 2
  }

  const toggleGroup = (category: string, index: number) => {
    const currentlyOpen = isGroupExpanded(category, index)
    setExpandedCategories((prev) => ({ ...prev, [category]: !currentlyOpen }))
  }

  const setAllExpanded = (expanded: boolean) => {
    const next: Record<string, boolean> = {}
    for (const g of groups) next[g.category] = expanded
    setExpandedCategories(next)
  }

  const allExpanded =
    filteredGroups.length > 0 &&
    filteredGroups.every((g, idx) =>
      g.category in expandedCategories ? Boolean(expandedCategories[g.category]) : idx < 2,
    )

  const runPatch = async (key: string, payload: SystemConfigPatchPayload) => {
    setSavingKeys((prev) => {
      const next = new Set(prev)
      next.add(key)
      return next
    })
    try {
      await patchMutation.mutateAsync({ key, payload })
    } finally {
      setSavingKeys((prev) => {
        if (!prev.has(key)) return prev
        const next = new Set(prev)
        next.delete(key)
        return next
      })
    }
  }

  const singleProgress = currentSingleGroup ? groupProgress(currentSingleGroup) : null

  return (
    <div className="space-y-4">
      {currentSingleGroup && singleProgress ? (
        <div className="rounded-panel border border-border bg-card p-4 shadow-sm">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex min-w-0 items-center gap-3">
              <span className="grid size-9 flex-none place-items-center rounded-card bg-secondary text-foreground">
                <CategoryIcon category={currentSingleGroup.category} className="size-4" />
              </span>
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <h2 className="text-title font-semibold tracking-[-0.01em] text-foreground">
                    {currentSingleGroup.label}
                  </h2>
                  <code className="rounded-tag bg-secondary px-1.5 py-0.5 font-mono text-micro text-muted-foreground">
                    {currentSingleGroup.category}
                  </code>
                </div>
                <p className="mt-0.5 text-small text-muted-foreground">
                  {CATEGORY_HINTS[currentSingleGroup.category] ?? '管理该分类下的全部后端运行参数与服务凭证。'}
                </p>
              </div>
            </div>

            <div className="flex items-center gap-2">
              <StatusBadge tone={singleProgress.configured === singleProgress.total ? 'green' : 'neutral'}>
                {singleProgress.configured}/{singleProgress.total} 已配置
              </StatusBadge>
              <Button type="button" variant="ghost" size="sm" onClick={() => onSelectCategory(null)}>
                <ArrowLeft className="size-3.5" aria-hidden />
                全部配置
              </Button>
            </div>
          </div>
        </div>
      ) : (
        <div className="space-y-3">
          <div>
            <h2 className="text-title font-semibold tracking-[-0.01em] text-foreground">系统配置</h2>
            <p className="mt-1 text-small leading-[1.6] text-muted-foreground">
              与后端 <code className="rounded-tag bg-secondary px-1 py-0.5 font-mono text-meta">SystemConfig</code> 实时同步。敏感凭证加密落库，列表仅展示脱敏概览。
            </p>
          </div>

          {!loading && !error && stats.total > 0 ? (
            <div className="grid grid-cols-2 gap-2.5 @min-[620px]:grid-cols-4">
              <div className="rounded-card border border-border bg-card px-3.5 py-2.5 shadow-sm">
                <div className="text-meta text-muted-foreground">配置项总数</div>
                <div className="mt-0.5 flex items-baseline gap-1.5">
                  <span className="text-title font-bold tabular-nums text-foreground">{stats.total}</span>
                  <span className="text-micro text-muted-foreground">{groups.length} 分类</span>
                </div>
              </div>
              <div className="rounded-card border border-border bg-card px-3.5 py-2.5 shadow-sm">
                <div className="text-meta text-muted-foreground">已配置</div>
                <div className="mt-0.5 flex items-baseline gap-1.5">
                  <span className="text-title font-bold tabular-nums text-foreground">{stats.configured}</span>
                  <span className="text-micro tabular-nums text-muted-foreground">
                    {Math.round((stats.configured / stats.total) * 100)}%
                  </span>
                </div>
              </div>
              <div className="rounded-card border border-border bg-card px-3.5 py-2.5 shadow-sm">
                <div className="text-meta text-muted-foreground">加密凭证</div>
                <div className="mt-0.5 flex items-baseline gap-1.5">
                  <span className="text-title font-bold tabular-nums text-foreground">{stats.secretCount}</span>
                  <span className="text-micro text-muted-foreground">Fernet</span>
                </div>
              </div>
              <div className="rounded-card border border-border bg-card px-3.5 py-2.5 shadow-sm">
                <div className="text-meta text-muted-foreground">待完善 / 异常</div>
                <div className="mt-0.5 flex items-baseline gap-1.5">
                  <span
                    className={cn(
                      'text-title font-bold tabular-nums',
                      stats.alertCount > 0 ? 'text-status-red-fg' : 'text-foreground',
                    )}
                  >
                    {stats.alertCount > 0 ? stats.alertCount : stats.unconfigured}
                  </span>
                  <span className="text-micro text-muted-foreground">
                    {stats.alertCount > 0 ? '解密异常' : '项未设置'}
                  </span>
                </div>
              </div>
            </div>
          ) : null}
        </div>
      )}

      <ConfigCommandBar
        searchInputRef={searchInputRef}
        searchQuery={searchQuery}
        onSearchQueryChange={onSearchQueryChange}
        filter={filter}
        onFilterChange={setFilter}
        stats={stats}
        showExpandToggle={collapsibleMode && filteredGroups.length > 1}
        allExpanded={allExpanded}
        onToggleExpandAll={() => setAllExpanded(!allExpanded)}
        onOpenCreate={() => setCreateOpen(true)}
        initPending={initDefaultsMutation.isPending}
        clearCachePending={clearCacheMutation.isPending}
        onInitDefaults={() => initDefaultsMutation.mutate()}
        onClearCache={() => clearCacheMutation.mutate()}
        onRefresh={onRetry}
      />

      {loading ? (
        <LoadingBlock text="正在加载系统配置…" className="py-16" />
      ) : error ? (
        <ErrorBlock error={error} fallback="加载系统配置失败，请确认管理员权限后重试" onRetry={onRetry} />
      ) : filteredGroups.length === 0 ? (
        <EmptyBlock
          className="rounded-panel border border-border bg-card py-14"
          action={
            isFiltering || activeCategory ? (
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => {
                  onSearchQueryChange('')
                  setFilter('all')
                  if (activeCategory) onSelectCategory(null)
                }}
              >
                清除筛选并查看全部
              </Button>
            ) : (
              <Button
                type="button"
                size="sm"
                onClick={() => initDefaultsMutation.mutate()}
                disabled={initDefaultsMutation.isPending}
              >
                初始化默认配置
              </Button>
            )
          }
        >
          {isFiltering ? '当前筛选条件下没有匹配的配置项' : '暂无系统配置项'}
        </EmptyBlock>
      ) : (
        <div className="space-y-3">
          {filteredGroups.map((group, idx) => (
            <ConfigGroupCard
              key={group.category}
              group={group}
              collapsible={collapsibleMode}
              expanded={isGroupExpanded(group.category, idx)}
              onToggleExpand={() => toggleGroup(group.category, idx)}
              savingKeys={savingKeys}
              onEdit={(it) => setEditingKey(it.key)}
              onQuickPatch={(key, val) => {
                void runPatch(key, { value: val }).catch(() => undefined)
              }}
            />
          ))}
        </div>
      )}

      <ConfigEditorDrawer
        item={editingEntry?.item ?? null}
        categoryLabel={editingEntry?.label ?? ''}
        categories={categories}
        saving={editingKey !== null && savingKeys.has(editingKey)}
        deleting={deleteMutation.isPending}
        onClose={() => setEditingKey(null)}
        onSave={runPatch}
        onDelete={async (key) => {
          await deleteMutation.mutateAsync(key)
        }}
      />

      <CreateConfigDialog
        open={createOpen}
        defaultCategory={activeCategory ?? 'general'}
        categories={categories}
        pending={createMutation.isPending}
        onOpenChange={setCreateOpen}
        onCreate={async (payload) => {
          await createMutation.mutateAsync(payload)
        }}
      />
    </div>
  )
}
