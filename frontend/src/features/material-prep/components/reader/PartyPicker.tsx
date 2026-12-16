import { useEffect, useId, useMemo, useRef, useState } from 'react'
import { LoaderCircle, User, X } from 'lucide-react'
import { cn } from '@/lib/utils'
import { useTypeaheadSearch } from '@/hooks/use-typeahead-search'
import { searchClients } from '../../api'
import type { ClientHit } from '../../types'

const SEP = '、'

/**
 * 当事人标签检索填报：委托人 / 对方当事人字段专用。
 * 字段本身是可输入框，输入姓名或单位实时从后端客户库模糊检索出下拉候选
 * （query 随输入换 key，上一请求由 signal 自动中止，无响应竞态）；
 * 选择一项变成一个可删除的标签，可继续输入添加多个；回车可把自由文本直接填入。
 * 交互贴合「输入 → 出下拉 → 选中变标签、标签可删」的预期。
 */
export function PartyPicker({
  value,
  onChange,
  placeholder,
  isOurClient,
}: {
  value: string
  onChange: (v: string) => void
  placeholder?: string
  /** 检索范围：委托人为我方当事人(true)，对方当事人(false) */
  isOurClient: boolean
}) {
  const [open, setOpen] = useState(false)
  const wrapRef = useRef<HTMLDivElement>(null)
  // 中文输入法：compositionstart/end 追踪合成态，避免选词的 Enter 被当成提交
  const composingRef = useRef(false)
  const compEndAtRef = useRef<number | null>(null)
  // 候选 listbox 的挂点 id（输入框 aria-controls 指向它）；委托人 / 对方当事人
  // 两个实例同屏渲染，用 useId 避免静态 id 撞车
  const listId = useId()

  const tags = useMemo(() => value.split(SEP).map((s) => s.trim()).filter(Boolean), [value])
  const tagSet = useMemo(() => new Set(tags), [tags])

  // 检索走 typeahead hook：输入停 250ms 才请求（queryKey 带我方/对方维度）；
  // raw 值管下拉开关（打字即展开），防抖值管真正打后端。
  // loading 用 hook 的 isSearching：isFetching 在 keepPreviousData 下恒真，
  // 用它会让「检索中…」把候选列表永久顶掉
  const { keyword: q, setKeyword: setQ, data: searched = [], isSearching: loading } = useTypeaheadSearch<ClientHit[]>({
    queryKey: (kw) => ['mp-party-search', kw, isOurClient],
    queryFn: ({ keyword, signal }) => searchClients(keyword, isOurClient, signal),
  })
  const kwTrim = q.trim()
  const hits = useMemo(() => searched.slice(0, 12), [searched])
  // 下拉是否可见：aria-expanded 与渲染条件必须同源，否则读屏器会报错误状态
  const expanded = open && kwTrim !== ''

  useEffect(() => {
    if (!open) return
    const onDown = (e: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) {
        setOpen(false)
      }
    }
    document.addEventListener('mousedown', onDown)
    return () => document.removeEventListener('mousedown', onDown)
  }, [open])

  const startSearch = (kw: string) => {
    setQ(kw)
    setOpen(true)
  }

  const addTag = (name: string) => {
    const n = name.trim()
    if (!n || tagSet.has(n)) {
      setQ('')
      return
    }
    onChange(value ? `${value}${SEP}${n}` : n)
    setQ('')
  }

  const removeTag = (n: string) => {
    onChange(tags.filter((t) => t !== n).join(SEP))
  }

  return (
    <div ref={wrapRef} className="relative">
      <div
        className={cn(
          'flex min-h-8 flex-wrap items-center gap-1 rounded-card border border-input bg-background px-2 py-1.5 text-body transition-colors',
          open && 'border-primary ring-1 ring-ring',
        )}
      >
        {tags.map((t) => (
          <span
            key={t}
            className="flex shrink-0 items-center gap-0.5 rounded-full bg-secondary px-2 py-0.5 text-small text-secondary-foreground"
          >
            {t}
            <button
              type="button"
              aria-label={`删除 ${t}`}
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => removeTag(t)}
              className="text-secondary-foreground/60 transition-colors hover:text-destructive"
            >
              <X className="h-3 w-3" />
            </button>
          </span>
        ))}
        {/* combobox ARIA：输入框声明 listbox 弹层（aria-expanded 与下方渲染条件
            同源），aria-label 取 placeholder——placeholder 对读屏器不是可靠标签。
            键盘无上下键高亮，不加 aria-activedescendant，Enter/退格语义不变 */}
        <input
          role="combobox"
          aria-expanded={expanded}
          aria-controls={listId}
          aria-autocomplete="list"
          aria-label={placeholder}
          value={q}
          onChange={(e) => startSearch(e.target.value)}
          onFocus={() => setOpen(true)}
          onCompositionStart={() => {
            composingRef.current = true
            compEndAtRef.current = null
          }}
          onCompositionEnd={(e) => {
            composingRef.current = false
            compEndAtRef.current = e.timeStamp
          }}
          onKeyDown={(e) => {
            if (e.key === 'Enter') {
              // 合成中的 Enter 交给输入法选词；WebKit 先 compositionend 再派发同一次 Enter，
              // 用 80ms 尾随窗口吞掉，防止把未上屏的中间态写入标签
              if (composingRef.current || e.nativeEvent.isComposing || e.keyCode === 229) return
              const endedAt = compEndAtRef.current
              if (endedAt != null && e.timeStamp - endedAt >= 0 && e.timeStamp - endedAt <= 80) {
                e.preventDefault()
                return
              }
              e.preventDefault()
              addTag(q)
            } else if (e.key === 'Escape') {
              setOpen(false)
            } else if (e.key === 'Backspace' && !q && tags.length) {
              removeTag(tags[tags.length - 1]!)
            }
          }}
          placeholder={tags.length ? '' : placeholder}
          className="h-5 min-w-[52px] flex-none bg-transparent text-body outline-none placeholder:text-muted-foreground"
        />
      </div>

      {expanded && (
        <div
          id={listId}
          role={!loading && hits.length > 0 ? 'listbox' : undefined}
          aria-label="当事人候选"
          className="absolute left-0 right-0 z-20 mt-1 max-h-52 overflow-y-auto rounded-card border border-border bg-popover py-0.5 shadow-md"
        >
          {loading && (
            <span className="flex items-center gap-1.5 px-2 py-2 text-small text-muted-foreground">
              <LoaderCircle className="h-3.5 w-3.5 animate-spin" />
              检索中…
            </span>
          )}
          {!loading && hits.length === 0 && (
            <span className="block px-2 py-2 text-small text-muted-foreground">
              没有匹配的当事人，回车可直接填入
            </span>
          )}
          {/* aria-selected 对齐视觉「已选」徽标：已在标签里的候选标 true */}
          {!loading &&
            hits.map((h) => (
              <button
                key={h.id}
                type="button"
                role="option"
                aria-selected={tagSet.has(h.name)}
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => addTag(h.name)}
                className="flex w-full items-center gap-2 px-2 py-1.5 text-left text-body hover:bg-secondary"
              >
                <span className="grid h-5 w-5 shrink-0 place-items-center rounded bg-secondary">
                  <User className="h-3 w-3 text-secondary-foreground" />
                </span>
                <span className="min-w-0 flex-1 truncate">{h.name}</span>
                {tagSet.has(h.name) && (
                  <span className="shrink-0 text-meta text-muted-foreground">已选</span>
                )}
              </button>
            ))}
        </div>
      )}
    </div>
  )
}
