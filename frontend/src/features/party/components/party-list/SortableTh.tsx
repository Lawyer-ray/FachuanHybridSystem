import { ArrowDown, ArrowUp, ArrowUpDown } from 'lucide-react'

import type { PartyListSort } from '../../types'
import { sortState, type SortColumn } from './party-list-rules'

export function SortableTh({
  column,
  label,
  sort,
  onSort,
  className,
}: {
  column: SortColumn
  label: string
  sort: PartyListSort
  onSort: (next: PartyListSort) => void
  className: string
}) {
  const { ariaSort, next, title } = sortState(column, sort)
  return (
    <th aria-sort={ariaSort} className={className}>
      <button
        type="button"
        title={title}
        onClick={() => onSort(next)}
        className={
          'inline-flex items-center gap-1 rounded-[5px] outline-none transition-colors hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring ' +
          (ariaSort === 'none' ? '' : 'font-[650] text-foreground')
        }
      >
        {label}
        {ariaSort === 'ascending' ? (
          <ArrowUp className="size-3 shrink-0" aria-hidden />
        ) : ariaSort === 'descending' ? (
          <ArrowDown className="size-3 shrink-0" aria-hidden />
        ) : (
          <ArrowUpDown className="size-3 shrink-0 opacity-35" aria-hidden />
        )}
      </button>
    </th>
  )
}
