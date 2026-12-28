/**
 * 宽表「列设置」浮层：勾选显示列（至少保留 1 列）、行密度切换、恢复默认。
 * 从 `LedgerTable.tsx` 拆出，避免单文件越过 350 行软红线；状态由父组件受控。
 */
import { useId } from 'react'
import { Columns3 } from 'lucide-react'

import { cn } from '@/lib/utils'

import { defaultColumnState, setDensity, toggleColumn } from './ledger-columns'
import type { LedgerColumnMeta, LedgerColumnState, LedgerDensity } from './ledger-columns'

const DENSITY_OPTIONS: ReadonlyArray<{ value: LedgerDensity; label: string }> = [
  { value: 'comfortable', label: '舒适' },
  { value: 'compact', label: '紧凑' },
]

const TOOL_BUTTON_CLS =
  'cursor-pointer rounded-ctl border border-border-light bg-card px-2 py-1 text-small text-secondary-foreground outline-none transition-colors hover:bg-secondary hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring'

export function LedgerColumnPanel({
  open,
  onOpenChange,
  columns,
  state,
  onChange,
  wrapRef,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  columns: readonly LedgerColumnMeta[]
  state: LedgerColumnState
  onChange: (next: LedgerColumnState) => void
  /** 包住触发按钮与浮层的容器 ref（外点关闭判定用） */
  wrapRef: React.RefObject<HTMLDivElement | null>
}) {
  const densityName = useId()
  const visibleCount = state.columns.filter((c) => c.visible).length

  return (
    <div className="relative ml-auto" ref={wrapRef}>
      <button
        type="button"
        aria-label="列设置"
        aria-haspopup="dialog"
        aria-expanded={open}
        onClick={() => onOpenChange(!open)}
        className={cn(TOOL_BUTTON_CLS, 'inline-flex items-center gap-1')}
      >
        <Columns3 className="size-3.5" aria-hidden />
        列
      </button>
      {open && (
        <div
          role="dialog"
          aria-label="列设置"
          className="absolute top-full right-0 z-30 mt-1 w-60 rounded-card border border-border bg-card p-3 shadow-md"
        >
          <p className="mb-1.5 text-meta font-[650] tracking-[0.05em] text-muted-foreground">显示列</p>
          <div className="grid grid-cols-2 gap-x-3 gap-y-1">
            {columns.map((col) => {
              const entry = state.columns.find((c) => c.id === col.id)
              const checked = entry ? entry.visible : col.defaultVisible
              const lastVisible = checked && visibleCount <= 1
              return (
                <label key={col.id} className="flex min-w-0 items-center gap-1.5 text-small">
                  <input
                    type="checkbox"
                    checked={checked}
                    disabled={lastVisible}
                    title={lastVisible ? '至少保留一列' : undefined}
                    onChange={() => onChange(toggleColumn(state, col.id))}
                    className="size-3.5 flex-none accent-foreground"
                  />
                  <span className="truncate">{col.label}</span>
                </label>
              )
            })}
          </div>
          <fieldset className="mt-2.5 border-t border-border-light pt-2">
            <legend className="mb-1 text-meta font-[650] tracking-[0.05em] text-muted-foreground">行密度</legend>
            <div className="flex items-center gap-3">
              {DENSITY_OPTIONS.map((opt) => (
                <label key={opt.value} className="flex items-center gap-1.5 text-small">
                  <input
                    type="radio"
                    name={densityName}
                    checked={state.density === opt.value}
                    onChange={() => onChange(setDensity(state, opt.value))}
                    className="size-3.5 accent-foreground"
                  />
                  {opt.label}
                </label>
              ))}
            </div>
          </fieldset>
          <div className="mt-2.5 border-t border-border-light pt-2">
            <button
              type="button"
              onClick={() => {
                onChange(defaultColumnState(columns))
                onOpenChange(false)
              }}
              className="text-small text-muted-foreground transition-colors hover:text-foreground"
            >
              恢复默认
            </button>
          </div>
        </div>
      )}
    </div>
  )
}
