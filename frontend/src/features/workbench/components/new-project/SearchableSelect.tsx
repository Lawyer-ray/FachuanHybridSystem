import { useEffect, useId, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Loader2, X } from 'lucide-react'

import { cn } from '@/lib/utils'
import { useDebouncedValue } from '@/hooks/use-debounced-value'

import type { DictionaryOption } from '../../api/dictionaries'

export interface SearchableOption {
  value: string
  label: string
  hint?: string
  disabled?: boolean
}

/**
 * 受控的可搜索下拉（combobox）：输入过滤 + ↑↓ / Enter / Esc + 可清空 + 自由输入兜底。
 *
 * 与原生 `<select>` 的差别是**能打字**：法院 / 案由都是几千条的词库，让人滚动找不现实。
 * `allowFreeText` 打开时，输入的内容会实时回写 value（未收录的仲裁委也能直接提交），
 * 下拉底部另有「使用 'xxx'」把当前关键词当作自由值确认。
 */
export function SearchableSelect({
  value,
  onChange,
  fetcher,
  cacheKey,
  placeholder,
  label,
  allowFreeText = false,
  clearable = false,
}: {
  value: string
  onChange: (value: string) => void
  fetcher: (keyword: string, signal?: AbortSignal) => Promise<DictionaryOption[]>
  /** react-query 缓存键前缀（区分不同词库） */
  cacheKey: string
  placeholder?: string
  /** aria-label，同时作为下拉 listbox 的无障碍名 */
  label: string
  allowFreeText?: boolean
  clearable?: boolean
}) {
  const wrapRef = useRef<HTMLDivElement>(null)
  const inputRef = useRef<HTMLInputElement>(null)
  const listId = useId()
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState(value)
  const [active, setActive] = useState(0)

  // 外部重置 / 选中回填时同步输入框显示
  useEffect(() => {
    setQuery(value)
  }, [value])

  const trimmed = query.trim()
  const debounced = useDebouncedValue(trimmed, 200)
  const editing = trimmed !== debounced
  const searchQ = useQuery({
    queryKey: ['workbench', 'searchable-select', cacheKey, debounced],
    queryFn: ({ signal }) => fetcher(debounced, signal),
    enabled: open && debounced.length > 0,
    staleTime: 5 * 60_000,
  })
  const loading = editing || (searchQ.isFetching && !searchQ.data)
  const options: SearchableOption[] = trimmed.length === 0 || editing ? [] : (searchQ.data ?? [])

  const showFree = allowFreeText && trimmed.length > 0 && !options.some((o) => o.value === trimmed)
  const items: SearchableOption[] = showFree
    ? [...options, { value: trimmed, label: `使用 “${trimmed}”`, hint: '自由输入' }]
    : options

  useEffect(() => {
    setActive(0)
  }, [debounced])

  useEffect(() => {
    if (!open) return
    const onDown = (e: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) {
        setOpen(false)
        if (!allowFreeText) setQuery(value)
      }
    }
    document.addEventListener('mousedown', onDown)
    return () => document.removeEventListener('mousedown', onDown)
  }, [allowFreeText, open, value])

  const pick = (option: SearchableOption) => {
    if (option.disabled) return
    setQuery(option.value)
    onChange(option.value)
    setOpen(false)
  }

  const clear = () => {
    setQuery('')
    onChange('')
    setOpen(false)
  }

  const activeOption = open ? items[active] : undefined

  return (
    <div ref={wrapRef} className="relative min-w-0">
      <div
        className={cn(
          'flex h-9 w-full items-center gap-1 rounded-ctl border border-border-default bg-surface px-2 text-small',
          'focus-within:border-ring focus-within:ring-ring/50 focus-within:ring-[3px]',
        )}
      >
        <input
          ref={inputRef}
          type="text"
          role="combobox"
          aria-label={label}
          aria-expanded={open}
          aria-controls={listId}
          aria-autocomplete="list"
          aria-activedescendant={activeOption ? `${listId}-${active}` : undefined}
          autoComplete="off"
          className="h-7 min-w-0 flex-1 bg-transparent text-small text-foreground outline-none placeholder:text-muted-foreground"
          placeholder={placeholder}
          value={query}
          onChange={(e) => {
            const next = e.target.value
            setQuery(next)
            setOpen(true)
            setActive(0)
            if (allowFreeText) onChange(next.trim() === '' ? '' : next)
          }}
          onFocus={() => setOpen(true)}
          onKeyDown={(e) => {
            if (e.key === 'ArrowDown') {
              e.preventDefault()
              if (!open) setOpen(true)
              setActive((i) => (items.length ? (i + 1) % items.length : 0))
            } else if (e.key === 'ArrowUp') {
              e.preventDefault()
              if (!open) setOpen(true)
              setActive((i) => (items.length ? (i - 1 + items.length) % items.length : 0))
            } else if (e.key === 'Enter') {
              // 不冒泡：外层新建项目表单用 Enter 提交，选候选不能把半份表单发出去
              e.preventDefault()
              e.stopPropagation()
              if (open && activeOption) pick(activeOption)
            } else if (e.key === 'Escape') {
              if (!open) return
              e.preventDefault()
              e.stopPropagation()
              setOpen(false)
              if (!allowFreeText) setQuery(value)
            } else if (e.key === 'Backspace' && query === '' && clearable) {
              onChange('')
            }
          }}
        />
        {clearable && query.length > 0 ? (
          <button
            type="button"
            aria-label={`清空${label}`}
            title="清空（跟随项目）"
            className="shrink-0 text-tertiary-foreground hover:text-foreground"
            // 防止按钮抢焦点后又触发布局抖动
            onMouseDown={(e) => e.preventDefault()}
            onClick={clear}
          >
            <X className="size-3" />
          </button>
        ) : null}
      </div>

      {open ? (
        <div
          id={listId}
          role="listbox"
          aria-label={label}
          className="absolute top-[calc(100%+4px)] right-0 left-0 z-50 max-h-[240px] overflow-y-auto rounded-card border border-border bg-popover p-1 shadow-md"
        >
          {trimmed.length === 0 ? (
            <p className="px-2 py-2 text-meta text-muted-foreground">输入关键词搜索</p>
          ) : loading ? (
            <p className="flex items-center gap-1.5 px-2 py-2 text-meta text-muted-foreground">
              <Loader2 className="size-3 animate-spin" aria-hidden /> 搜索中…
            </p>
          ) : searchQ.isError ? (
            <div role="status" className="px-2 py-2 text-meta text-muted-foreground">
              <button type="button" className="hover:underline" onClick={() => void searchQ.refetch()}>
                加载失败，重试
              </button>
            </div>
          ) : items.length === 0 ? (
            <p className="px-2 py-2 text-meta text-muted-foreground">没有匹配项</p>
          ) : (
            items.map((option, index) => (
              <button
                key={`${option.value}-${option.hint ?? index}`}
                id={`${listId}-${index}`}
                type="button"
                role="option"
                aria-selected={index === active}
                disabled={option.disabled}
                // onMouseDown 早于 input blur，避免点击候选前下拉先关掉
                onMouseDown={(e) => {
                  e.preventDefault()
                  pick(option)
                }}
                onMouseEnter={() => setActive(index)}
                className={cn(
                  'flex w-full items-center gap-2 rounded-ctl px-2 py-1 text-left text-small transition-colors',
                  index === active ? 'bg-secondary text-foreground' : 'text-secondary-foreground hover:bg-secondary/70',
                  option.disabled && 'cursor-not-allowed opacity-50',
                )}
              >
                <span className="min-w-0 flex-1 truncate">{option.label}</span>
                {option.hint ? <span className="shrink-0 text-meta text-muted-foreground">{option.hint}</span> : null}
              </button>
            ))
          )}
        </div>
      ) : null}
    </div>
  )
}
