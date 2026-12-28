/**
 * 通用宽表（台账参考实现）：列宽由 `colgroup` 控制、表头 `sticky top-0`、首列
 * `sticky left-0`（不透明底 + 提升层级）、列头右缘拖拽把手（指针 + 键盘 ±10px）、
 * 行密度切换（舒适 / 紧凑）、列可见性配置与恢复默认（浮层拆在 `LedgerColumnPanel`）。
 *
 * 状态完全受控：列宽/可见性/密度都在 `LedgerColumnState` 里，由调用方用
 * `ledger-columns.ts` 的纯函数更新并持久化；本组件只负责渲染与手势。
 * 只用设计令牌（bg-card / border-border-light / text-muted-foreground / hover:bg-secondary）。
 */
import {
  useEffect,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
  type PointerEvent as ReactPointerEvent,
  type ReactNode,
} from 'react'
import { ArrowDown, ArrowUp, ChevronsUpDown } from 'lucide-react'

import { EmptyBlock } from '@/components/shared/AsyncState'
import { cn } from '@/lib/utils'

import { LedgerColumnPanel } from './LedgerColumnPanel'
import {
  LEDGER_MAX_COLUMN_WIDTH,
  resolveVisibleColumns,
  setColumnWidth,
  type LedgerColumnMeta,
  type LedgerColumnState,
} from './ledger-columns'

export interface LedgerColumnSpec<T> extends LedgerColumnMeta {
  /** 单元格渲染（列宽调整/显隐之后仍按 spec 顺序输出） */
  render: (row: T) => ReactNode
}

export interface LedgerSort {
  id: string
  dir: 'asc' | 'desc'
}

export interface LedgerTableProps<T> {
  rows: readonly T[]
  columns: readonly LedgerColumnSpec<T>[]
  columnState: LedgerColumnState
  onColumnStateChange: (next: LedgerColumnState) => void
  rowKey: (row: T) => string | number
  onRowClick?: (row: T) => void
  /** 无数据时的自定义空态；不传用 EmptyBlock 默认文案 */
  empty?: ReactNode
  /** 可选受控排序（不传则列头不出排序按钮、不算 aria-sort） */
  sort?: LedgerSort | null
  onSort?: (next: LedgerSort | null) => void
  caption?: string
  className?: string
  /** 滚动容器最大高度类（默认 max-h-96，让 sticky 表头在卡内有自己的滚动区） */
  maxHeightClassName?: string
}

export function LedgerTable<T>({
  rows,
  columns,
  columnState,
  onColumnStateChange,
  rowKey,
  onRowClick,
  empty,
  sort,
  onSort,
  caption,
  className,
  maxHeightClassName = 'max-h-96',
}: LedgerTableProps<T>) {
  const [panelOpen, setPanelOpen] = useState(false)
  const popRef = useRef<HTMLDivElement | null>(null)
  const stateRef = useRef(columnState)
  const dragCleanupRef = useRef<(() => void) | null>(null)

  useEffect(() => {
    stateRef.current = columnState
  }, [columnState])

  useEffect(
    () => () => {
      dragCleanupRef.current?.()
    },
    [],
  )

  useEffect(() => {
    if (!panelOpen) return
    const onDown = (ev: globalThis.PointerEvent) => {
      if (popRef.current && !popRef.current.contains(ev.target as Node)) setPanelOpen(false)
    }
    const onKey = (ev: globalThis.KeyboardEvent) => {
      if (ev.key === 'Escape') setPanelOpen(false)
    }
    document.addEventListener('pointerdown', onDown)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('pointerdown', onDown)
      document.removeEventListener('keydown', onKey)
    }
  }, [panelOpen])

  function emit(next: LedgerColumnState) {
    if (next === stateRef.current) return
    stateRef.current = next
    onColumnStateChange(next)
  }

  function widthOf(id: string, fallback: number): number {
    return stateRef.current.columns.find((c) => c.id === id)?.width ?? fallback
  }

  function widenBy(id: string, nextWidth: number) {
    const prev = stateRef.current
    const next = setColumnWidth(prev, id, nextWidth, columns)
    if (next !== prev) emit(next)
  }

  function beginResize(ev: ReactPointerEvent<HTMLElement>, column: LedgerColumnSpec<T>, fallbackWidth: number) {
    if (ev.button !== 0) return
    ev.preventDefault()
    ev.stopPropagation()
    dragCleanupRef.current?.()
    const startX = ev.clientX
    const startWidth = widthOf(column.id, fallbackWidth)
    const move = (e: globalThis.PointerEvent) => {
      widenBy(column.id, startWidth + (e.clientX - startX))
    }
    const end = () => {
      window.removeEventListener('pointermove', move)
      window.removeEventListener('pointerup', end)
      window.removeEventListener('pointercancel', end)
      dragCleanupRef.current = null
    }
    dragCleanupRef.current = end
    window.addEventListener('pointermove', move)
    window.addEventListener('pointerup', end)
    window.addEventListener('pointercancel', end)
  }

  function onHandleKeyDown(ev: ReactKeyboardEvent<HTMLElement>, column: LedgerColumnSpec<T>, fallbackWidth: number) {
    if (ev.key !== 'ArrowLeft' && ev.key !== 'ArrowRight') return
    ev.preventDefault()
    ev.stopPropagation()
    const delta = ev.key === 'ArrowRight' ? 10 : -10
    widenBy(column.id, widthOf(column.id, fallbackWidth) + delta)
  }

  function nextSortFor(id: string): LedgerSort | null {
    if (!sort || sort.id !== id) return { id, dir: 'asc' }
    if (sort.dir === 'asc') return { id, dir: 'desc' }
    return null
  }

  const visible = resolveVisibleColumns(columnState, columns)
  const totalWidth = visible.reduce((sum, v) => sum + v.width, 0)
  const sortable = Boolean(onSort)
  const compact = columnState.density === 'compact'

  return (
    <div
      data-testid="ledger-table"
      data-density={columnState.density}
      className={cn('rounded-card border border-border-light bg-card', className)}
    >
      <div className="flex items-center gap-2 border-b border-border-light px-3 py-2">
        <span className="text-meta text-muted-foreground">共 {rows.length} 条</span>
        <LedgerColumnPanel
          open={panelOpen}
          onOpenChange={setPanelOpen}
          columns={columns}
          state={columnState}
          onChange={emit}
          wrapRef={popRef}
        />
      </div>

      {rows.length === 0 ? (
        empty ?? <EmptyBlock>暂无数据</EmptyBlock>
      ) : (
        <div className={cn('overflow-auto', maxHeightClassName)}>
          <table
            className="table-fixed border-separate border-spacing-0 text-body"
            style={{ width: totalWidth, minWidth: '100%' }}
          >
            {caption ? <caption className="sr-only">{caption}</caption> : null}
            <colgroup>
              {visible.map(({ column, width }) => (
                <col key={column.id} style={{ width }} />
              ))}
            </colgroup>
            <thead>
              <tr>
                {visible.map(({ column, width }, colIndex) => {
                  const active = sort?.id === column.id
                  const ariaSort =
                    sortable && column.sortable
                      ? active
                        ? sort.dir === 'asc'
                          ? 'ascending'
                          : 'descending'
                        : 'none'
                      : undefined
                  const right = column.align === 'right'
                  return (
                    <th
                      key={column.id}
                      scope="col"
                      aria-sort={ariaSort}
                      className={cn(
                        'relative sticky top-0 z-10 border-b border-border-light bg-card px-2 py-2 text-meta font-[650] text-muted-foreground',
                        right ? 'text-right' : 'text-left',
                        colIndex === 0 && 'left-0 z-30',
                      )}
                    >
                      {sortable && column.sortable && onSort ? (
                        <button
                          type="button"
                          onClick={() => onSort(nextSortFor(column.id))}
                          className={cn(
                            'inline-flex max-w-full cursor-pointer items-center gap-1 rounded-tag text-meta font-[650] text-muted-foreground outline-none transition-colors hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring',
                            right && 'flex-row-reverse',
                          )}
                        >
                          <span className="truncate">{column.label}</span>
                          {active ? (
                            sort.dir === 'asc' ? (
                              <ArrowUp className="size-3 flex-none" aria-hidden />
                            ) : (
                              <ArrowDown className="size-3 flex-none" aria-hidden />
                            )
                          ) : (
                            <ChevronsUpDown className="size-3 flex-none opacity-50" aria-hidden />
                          )}
                        </button>
                      ) : (
                        <span className="block truncate">{column.label}</span>
                      )}
                      <span
                        role="separator"
                        aria-orientation="vertical"
                        aria-label={`调整列宽 ${column.label}`}
                        aria-valuenow={width}
                        aria-valuemin={column.minWidth}
                        aria-valuemax={column.maxWidth ?? LEDGER_MAX_COLUMN_WIDTH}
                        tabIndex={0}
                        onPointerDown={(ev) => beginResize(ev, column, width)}
                        onKeyDown={(ev) => onHandleKeyDown(ev, column, width)}
                        onClick={(ev) => ev.stopPropagation()}
                        className="absolute top-0 right-0 z-10 h-full w-2 cursor-col-resize touch-none rounded-tag outline-none select-none hover:bg-border-light focus-visible:ring-2 focus-visible:ring-ring"
                      />
                    </th>
                  )
                })}
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr
                  key={rowKey(row)}
                  className={cn('group', onRowClick && 'cursor-pointer')}
                  onClick={onRowClick ? () => onRowClick(row) : undefined}
                  onKeyDown={
                    onRowClick
                      ? (ev) => {
                          if (ev.key === 'Enter' || ev.key === ' ') {
                            ev.preventDefault()
                            onRowClick(row)
                          }
                        }
                      : undefined
                  }
                  tabIndex={onRowClick ? 0 : undefined}
                >
                  {visible.map(({ column }, colIndex) => (
                    <td
                      key={column.id}
                      className={cn(
                        'border-b border-border-light px-2 align-middle transition-colors group-hover:bg-secondary',
                        compact ? 'py-1 text-small' : 'py-2 text-body',
                        column.align === 'right' && 'text-right tabular-nums',
                        colIndex === 0 && 'sticky left-0 z-20 bg-card',
                      )}
                    >
                      {column.render(row)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}
