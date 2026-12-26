import { StatusBadge } from '@/components/shared/StatusBadge'
import { LIST_TYPE_ORDER } from '../constants'
import { auditLabelOf, auditToneOf } from '../domain'
import type { EvidenceListSummary } from '../types'

/** 清单类型在固定顺序里的位置；不在表里的值排在已知值之后（同序按 order） */
function listRank(listType: string): number {
  const index = LIST_TYPE_ORDER.indexOf(listType)
  return index === -1 ? LIST_TYPE_ORDER.length : index
}

/**
 * 证据清单切换条：按 LIST_TYPE_ORDER 列出已有清单，当前项用浅色圆角底高亮。
 *
 * 高亮照 deal-detail 的 SegBtn（bg-secondary + 加粗），但这边每项还带条数、页码与
 * 体检徽标，所以盒子更宽、圆角更圆。不引 workbench 内部的 SegBtn：跨 feature 只走
 * `@/features/<name>` 桶出口，且那个组件只收纯文字。
 */
export function EvidenceListSwitch({
  lists,
  selectedListId,
  onSelect,
}: {
  lists: EvidenceListSummary[]
  selectedListId: number | null
  onSelect: (listId: number) => void
}) {
  const ordered = [...lists].sort(
    (a, b) => listRank(a.list_type) - listRank(b.list_type) || a.order - b.order,
  )

  return (
    <div role="tablist" aria-label="证据清单" className="flex flex-wrap items-center gap-1.5">
      {ordered.map((list) => {
        const active = list.id === selectedListId
        return (
          <button
            key={list.id}
            type="button"
            role="tab"
            aria-selected={active}
            onClick={() => onSelect(list.id)}
            className={
              'flex max-w-full flex-none items-center gap-1.5 rounded-full px-2.5 py-1 text-meta transition-colors ' +
              (active
                ? 'bg-secondary font-[620] text-secondary-foreground'
                : 'text-muted-foreground hover:text-foreground')
            }
          >
            <span className="min-w-0 truncate">{list.title}</span>
            <span className="tabular-nums">共 {list.item_count} 条</span>
            {list.total_pages > 0 ? (
              <span className="tabular-nums">
                P{list.start_page}-{list.end_page}
              </span>
            ) : null}
            <StatusBadge tone={auditToneOf(list)}>{auditLabelOf(list)}</StatusBadge>
          </button>
        )
      })}
    </div>
  )
}
