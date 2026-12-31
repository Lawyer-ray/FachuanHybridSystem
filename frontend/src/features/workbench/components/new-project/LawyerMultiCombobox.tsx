import { useEffect, useId, useMemo, useRef, useState } from 'react'
import { Loader2, X } from 'lucide-react'

import { cn } from '@/lib/utils'

import type { useLawyerChoices } from './use-lawyer-choices'

/**
 * 指派律师多选 combobox：搜索框 + 已选 chip 合在**同一个容器**里。
 *
 * 之前是三块（左边已选 chip、右边搜索框、下面下拉），既占地方又让人不知道
 * 该点哪个。现在只有这一个控件：
 * - 已选律师以 chip 形式内嵌在输入框容器内，容器自动换行增高；× 删除；
 * - 输入即按姓名 / 账号（编号）搜索，下拉列出候选；已选候选禁用并标「已选」；
 * - ↑↓ 移动、Enter 选中（preventDefault + stopPropagation，避免触发外层表单回车提交）、
 *   空输入 Backspace 删除最后一个 chip、Esc 关闭、点击外部关闭。
 */
export function LawyerMultiCombobox({
  choices,
  label,
  selected,
  onChange,
  placeholder = '搜索律师姓名或账号',
}: {
  choices: ReturnType<typeof useLawyerChoices>
  label: string
  selected: number[]
  onChange: (ids: number[]) => void
  placeholder?: string
}) {
  const wrapRef = useRef<HTMLDivElement>(null)
  const inputRef = useRef<HTMLInputElement>(null)
  const listId = useId()
  const [open, setOpen] = useState(false)
  const [active, setActive] = useState(0)

  const { options, remote, text } = choices
  const keyword = text.trim().toLowerCase()

  // 本地候选（`LawyerSource` 是数组时）也要按关键词过滤；远端已由接口过滤
  const candidates = useMemo(() => {
    if (remote || keyword === '') return options
    return options.filter((l) => {
      const name = (l.real_name ?? '').toLowerCase()
      return name.includes(keyword) || String(l.id).includes(keyword)
    })
  }, [keyword, options, remote])

  useEffect(() => {
    setActive(0)
  }, [keyword, remote])

  useEffect(() => {
    if (!open) return
    const onDown = (e: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) setOpen(false)
    }
    document.addEventListener('mousedown', onDown)
    return () => document.removeEventListener('mousedown', onDown)
  }, [open])

  // 候选页切换时 useLawyerChoices 会短暂清空 options（输入防抖窗口），已选 chip 的名字
  // 不能跟着闪成「律师 #1」——把见过的姓名按 id 记下来，优先用它。
  const [knownNames, setKnownNames] = useState<Record<number, string>>({})
  useEffect(() => {
    setKnownNames((prev) => {
      let changed = false
      const next = { ...prev }
      for (const l of options) {
        if (l.real_name && next[l.id] !== l.real_name) {
          next[l.id] = l.real_name
          changed = true
        }
      }
      return changed ? next : prev
    })
  }, [options])
  const nameOnly = (id: number) => {
    const known = knownNames[id]
    if (known) return known
    return choices.nameOf(id).replace(/ · #\d+$/, '')
  }

  const add = (id: number) => {
    if (selected.includes(id)) return
    onChange([...selected, id])
    choices.changeText('')
    setOpen(false)
  }

  const remove = (id: number) => {
    onChange(selected.filter((x) => x !== id))
  }

  const activeCandidate = open ? candidates[active] : undefined
  const isSelected = (id: number) => selected.includes(id)

  return (
    <div ref={wrapRef} className="relative min-w-0">
      <div
        className={cn(
          'flex min-h-9 w-full flex-wrap items-center gap-1 rounded-ctl border border-border-default bg-surface px-2 py-1 text-small',
          'focus-within:border-ring focus-within:ring-ring/50 focus-within:ring-[3px]',
        )}
        onClick={() => inputRef.current?.focus()}
      >
        {selected.map((id) => {
          const name = nameOnly(id)
          return (
            <span
              key={id}
              className="flex max-w-full items-center gap-1 rounded-tag bg-surface-sunken px-1.5 py-0.5 text-meta text-secondary-foreground"
            >
              <span className="min-w-0 truncate font-[560]">{name}</span>
              <span className="shrink-0 text-muted-foreground">#{id}</span>
              <button
                type="button"
                aria-label={`移除 ${name}`}
                title="不指派给该律师"
                className="shrink-0 text-tertiary-foreground hover:text-foreground"
                onClick={(e) => {
                  e.stopPropagation()
                  remove(id)
                }}
              >
                <X className="size-3" />
              </button>
            </span>
          )
        })}

        <input
          ref={inputRef}
          type="text"
          role="combobox"
          aria-label={label}
          aria-expanded={open}
          aria-controls={listId}
          aria-autocomplete="list"
          aria-activedescendant={activeCandidate ? `${listId}-${activeCandidate.id}` : undefined}
          autoComplete="off"
          className="h-7 min-w-[8rem] flex-1 bg-transparent px-1 text-small text-foreground outline-none placeholder:text-muted-foreground"
          placeholder={selected.length === 0 ? placeholder : '继续搜索添加律师…'}
          value={text}
          onChange={(e) => {
            choices.changeText(e.target.value)
            setOpen(true)
          }}
          onFocus={() => setOpen(true)}
          onKeyDown={(e) => {
            if (e.key === 'Backspace' && text === '' && selected.length > 0) {
              const lastId = selected[selected.length - 1]
              if (lastId != null) remove(lastId)
              return
            }
            if (e.key === 'ArrowDown') {
              e.preventDefault()
              if (!open) setOpen(true)
              setActive((i) => (candidates.length ? (i + 1) % candidates.length : 0))
            } else if (e.key === 'ArrowUp') {
              e.preventDefault()
              if (!open) setOpen(true)
              setActive((i) => (candidates.length ? (i - 1 + candidates.length) % candidates.length : 0))
            } else if (e.key === 'Enter') {
              // 不冒泡：外层新建项目表单用 Enter 提交，选候选不能把半份表单发出去
              e.preventDefault()
              e.stopPropagation()
              if (open && activeCandidate) add(activeCandidate.id)
            } else if (e.key === 'Escape') {
              if (!open) return
              e.preventDefault()
              e.stopPropagation()
              setOpen(false)
            }
          }}
        />
      </div>

      {open ? (
        <div
          id={listId}
          role="listbox"
          aria-label={`${label}候选`}
          aria-multiselectable="true"
          className="absolute top-[calc(100%+4px)] right-0 left-0 z-50 max-h-[240px] overflow-y-auto rounded-card border border-border bg-popover p-1 shadow-md"
        >
          {choices.loading && candidates.length === 0 ? (
            <p className="flex items-center gap-1.5 px-2 py-2 text-meta text-muted-foreground">
              <Loader2 className="size-3 animate-spin" aria-hidden /> 搜索律师…
            </p>
          ) : choices.error && candidates.length === 0 ? (
            <div role="status" className="px-2 py-2 text-meta text-muted-foreground">
              <button type="button" className="hover:underline" onClick={choices.retry}>
                名单加载失败，重试
              </button>
            </div>
          ) : candidates.length === 0 ? (
            <p className="px-2 py-2 text-meta text-muted-foreground">
              {remote && keyword === '' ? '输入姓名或账号搜索律师' : '没有匹配的律师'}
            </p>
          ) : (
            candidates.map((l, index) => {
              const picked = isSelected(l.id)
              const display = remote ? choices.nameOf(l.id) : `${l.real_name ?? `律师 #${l.id}`} · #${l.id}`
              return (
                <button
                  key={l.id}
                  id={`${listId}-${l.id}`}
                  type="button"
                  role="option"
                  aria-selected={picked}
                  aria-disabled={picked}
                  disabled={picked}
                  onMouseDown={(e) => {
                    e.preventDefault()
                    add(l.id)
                  }}
                  onMouseEnter={() => setActive(index)}
                  className={cn(
                    'flex w-full items-center gap-2 rounded-ctl px-2 py-1 text-left text-small transition-colors',
                    index === active ? 'bg-secondary text-foreground' : 'text-secondary-foreground hover:bg-secondary/70',
                    picked && 'cursor-not-allowed opacity-50',
                  )}
                >
                  <span className="min-w-0 flex-1 truncate">{display}</span>
                  {picked ? <span className="shrink-0 text-meta text-muted-foreground">已选</span> : null}
                </button>
              )
            })
          )}
          {remote && (choices.previous || choices.next) ? (
            <div className="mt-1 flex items-center justify-end gap-2 border-t border-border-subtle px-1 pt-1 text-meta">
              <button type="button" className="disabled:opacity-40" disabled={!choices.previous} onClick={choices.previous}>
                上一页
              </button>
              <button type="button" className="disabled:opacity-40" disabled={!choices.next} onClick={choices.next}>
                下一页
              </button>
            </div>
          ) : null}
        </div>
      ) : null}
    </div>
  )
}
