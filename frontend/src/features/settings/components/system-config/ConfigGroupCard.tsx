/**
 * 分类配置卡片容器：在「全部配置」模式下支持折叠展开，在单分类模式下直接常驻展开。
 */
import { ChevronDown, ChevronRight } from 'lucide-react'
import { StatusBadge } from '@/components/shared/StatusBadge'
import { CATEGORY_HINTS } from '../../constants'
import { groupProgress } from '../../domain'
import type { SystemConfigGroup, SystemConfigItem } from '../../types'
import { CategoryIcon } from '../category-icons'
import { ConfigRow } from './ConfigRow'

interface ConfigGroupCardProps {
  group: SystemConfigGroup
  collapsible: boolean
  expanded: boolean
  onToggleExpand?: () => void
  savingKeys: ReadonlySet<string>
  onEdit: (item: SystemConfigItem) => void
  onQuickPatch: (key: string, value: string) => void
}

export function ConfigGroupCard({
  group,
  collapsible,
  expanded,
  onToggleExpand,
  savingKeys,
  onEdit,
  onQuickPatch,
}: ConfigGroupCardProps) {
  const progress = groupProgress(group)
  const hint = CATEGORY_HINTS[group.category]

  const headerInner = (
    <div className="flex w-full items-center gap-2.5 text-left">
      <span className="grid size-7 flex-none place-items-center rounded-ctl bg-secondary text-secondary-foreground">
        <CategoryIcon category={group.category} className="size-3.5" />
      </span>
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="text-body font-semibold text-foreground">{group.label}</h3>
          <span className="font-mono text-micro text-muted-foreground">{group.category}</span>
        </div>
        {hint ? <p className="mt-0.5 truncate text-meta text-muted-foreground">{hint}</p> : null}
      </div>
      <div className="flex flex-none items-center gap-2">
        {progress.hasAlert ? (
          <StatusBadge tone="red" size="xs">
            异常
          </StatusBadge>
        ) : null}
        <StatusBadge tone={progress.configured === progress.total ? 'green' : 'neutral'} size="xs">
          {progress.configured}/{progress.total} 已配置
        </StatusBadge>
        {collapsible ? (
          <span className="text-muted-foreground" aria-hidden>
            {expanded ? <ChevronDown className="size-4" /> : <ChevronRight className="size-4" />}
          </span>
        ) : null}
      </div>
    </div>
  )

  return (
    <section
      aria-label={group.label}
      className="overflow-hidden rounded-panel border border-border bg-card shadow-sm"
    >
      {collapsible ? (
        <button
          type="button"
          aria-expanded={expanded}
          onClick={onToggleExpand}
          className="flex w-full items-center bg-secondary/35 px-4 py-3 transition-colors hover:bg-secondary/60 focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring/50 outline-none"
        >
          {headerInner}
        </button>
      ) : (
        <div className="border-b border-border bg-secondary/35 px-4 py-3">{headerInner}</div>
      )}

      {expanded ? (
        <div className={collapsible ? 'divide-y divide-border-light border-t border-border' : 'divide-y divide-border-light'}>
          {group.items.map((item) => (
            <ConfigRow
              key={item.key}
              item={item}
              savingKeys={savingKeys}
              onEdit={onEdit}
              onQuickPatch={onQuickPatch}
            />
          ))}
        </div>
      ) : null}
    </section>
  )
}
