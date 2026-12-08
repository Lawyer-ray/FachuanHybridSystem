import { useEffect, useMemo, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Loader2 } from 'lucide-react'

import { cn } from '@/lib/utils'
import { Input } from '@/components/ui/input'

import { listCauseDictionary, searchCauseSuggestions, searchClientSuggestions, type NameSuggestion } from '../api/project-name'
import { activeFragment, parseProjectName, replaceFragment } from '../project-name-parse'

/**
 * 项目名输入框：**边打边给当事人 / 案由候选**，并把已认出的部分显示成标签。
 *
 * ═══ 为什么值得做 ═══
 * 律师写项目名是固定句式：`甲诉乙买卖合同纠纷`。甲乙在客户库里、案由在案由词库里，
 * 全是已有数据——让人裸敲既慢又容易敲错（同名不同字、全称简称混用）。
 *
 * ═══ 交互 ═══
 * - 只管**光标所在的那一段**（往回找到最近的「诉 / 空格 / 、」）：选中后只替换这一段，
 *   不会把前面已经写好的冲掉；
 * - 选中当事人后，如果还没打「诉」，自动补一个「诉」；
 * - ↑↓ 选、Enter 插入、Esc 关闭；
 * - 下方实时显示「系统怎么理解这个名字」：原告 / 被告 / 案由 三个标签。
 *   案由**只认词库里有的**（后缀最长匹配），认不出就留空、不硬切——截错比不切更糟。
 */
export function ProjectNameInput({
  id,
  value,
  onChange,
  placeholder,
  suggest = true,
  onEnter,
}: {
  id?: string
  value: string
  onChange: (v: string) => void
  placeholder?: string
  /**
   * 要不要给候选人 / 案由建议。
   *
   * 关掉的情形只有一个：输入框里放的是 **OA 案号**（案号与项目名共用一个框）。那种值去查
   * 当事人与案由只会得到「没有匹配的当事人或案由」——两套候选对一个不存在的名字做无用功。
   */
  suggest?: boolean
  /** 回车且**没有候选项**时的动作（案号形状的输入靠它立刻去 OA 查，不必等停手） */
  onEnter?: () => void
}) {
  const inputRef = useRef<HTMLInputElement>(null)
  const [caret, setCaret] = useState(0)
  const [open, setOpen] = useState(false)
  const [active, setActive] = useState(0)

  const fragment = activeFragment(value, caret)
  const keyword = fragment.value.trim()

  /** 案由词库：解析用（宽词抓一批，缓存久） */
  const dictQ = useQuery({ queryKey: ['cause-dict'], queryFn: listCauseDictionary, staleTime: 30 * 60_000 })
  const causeNames = useMemo(() => dictQ.data ?? [], [dictQ.data])

  const clientsQ = useQuery({
    queryKey: ['name-suggest', 'client', keyword],
    queryFn: () => searchClientSuggestions(keyword),
    enabled: suggest && open && keyword.length >= 1,
    staleTime: 60_000,
  })
  const causesQ = useQuery({
    queryKey: ['name-suggest', 'cause', keyword],
    queryFn: () => searchCauseSuggestions(keyword),
    enabled: suggest && open && keyword.length >= 1,
    staleTime: 5 * 60_000,
  })

  const groups = useMemo(
    () =>
      [
        { kind: 'client' as const, title: '当事人', items: clientsQ.data ?? [] },
        { kind: 'cause' as const, title: '案由', items: causesQ.data ?? [] },
      ].filter((g) => g.items.length > 0),
    [clientsQ.data, causesQ.data],
  )
  const flat = useMemo(() => groups.flatMap((g) => g.items), [groups])

  useEffect(() => setActive(0), [keyword])

  const parsed = useMemo(() => parseProjectName(value, causeNames), [value, causeNames])
  const hasParse = parsed.claimants.length > 0 || parsed.defendants.length > 0 || parsed.cause.length > 0

  function pick(item: NameSuggestion) {
    const next = replaceFragment(value, fragment, item.label, causeNames)
    onChange(next.text)
    setCaret(next.caret)
    setOpen(false)
    // 等 React 把新值刷进 DOM 再放光标，否则会被重置到末尾
    requestAnimationFrame(() => {
      const el = inputRef.current
      if (!el) return
      el.focus()
      el.setSelectionRange(next.caret, next.caret)
    })
  }

  return (
    <div className="flex flex-col gap-1.5">
      <div className="relative">
        <Input
          id={id}
          ref={inputRef}
          value={value}
          placeholder={placeholder}
          className="h-9"
          autoComplete="off"
          onChange={(e) => {
            onChange(e.target.value)
            setCaret(e.target.selectionStart ?? e.target.value.length)
            setOpen(true)
          }}
          onSelect={(e) => setCaret((e.target as HTMLInputElement).selectionStart ?? 0)}
          onFocus={(e) => {
            setCaret(e.target.selectionStart ?? value.length)
            setOpen(true)
          }}
          onBlur={() => {
            // 让点击候选有时间触发（点在下拉里时 blur 先到）
            window.setTimeout(() => setOpen(false), 120)
          }}
          onKeyDown={(e) => {
            if (!open || flat.length === 0) {
              // 没有候选项时回车交给调用方（案号形状的输入用它立刻去查 OA）
              if (e.key === 'Enter') onEnter?.()
              return
            }
            if (e.key === 'ArrowDown') {
              e.preventDefault()
              setActive((i) => (i + 1) % flat.length)
            } else if (e.key === 'ArrowUp') {
              e.preventDefault()
              setActive((i) => (i - 1 + flat.length) % flat.length)
            } else if (e.key === 'Enter') {
              e.preventDefault()
              const item = flat[active]
              if (item) pick(item)
            } else if (e.key === 'Escape') {
              setOpen(false)
            }
          }}
        />

        {suggest && open && keyword.length >= 1 && (
          <div className="absolute top-[calc(100%+4px)] right-0 left-0 z-50 max-h-[240px] overflow-y-auto rounded-card border border-border bg-popover p-1 shadow-md">
            {(clientsQ.isPending || causesQ.isPending) && flat.length === 0 && (
              <p className="flex items-center gap-1.5 px-2 py-2 text-meta text-muted-foreground">
                <Loader2 className="size-3 animate-spin" aria-hidden /> 查当事人与案由…
              </p>
            )}
            {flat.length === 0 && !clientsQ.isPending && !causesQ.isPending && (
              <p className="px-2 py-2 text-meta text-muted-foreground">没有匹配的当事人或案由</p>
            )}
            {groups.map((g) => (
              <div key={g.kind} className="mb-1 last:mb-0">
                <p className="px-2 pt-1 pb-0.5 text-micro font-[700] tracking-[0.05em] text-muted-foreground/70">
                  {g.title}
                </p>
                {g.items.map((item) => {
                  const idx = flat.indexOf(item)
                  return (
                    <button
                      key={`${g.kind}-${item.label}`}
                      type="button"
                      // onMouseDown 比 onClick 早，能抢在 input blur 之前
                      onMouseDown={(e) => {
                        e.preventDefault()
                        pick(item)
                      }}
                      onMouseEnter={() => setActive(idx)}
                      className={cn(
                        'flex w-full items-center gap-2 rounded-ctl px-2 py-1 text-left text-small transition-colors',
                        idx === active ? 'bg-secondary text-foreground' : 'text-secondary-foreground hover:bg-secondary/70',
                      )}
                    >
                      <span className="min-w-0 flex-1 truncate">{item.label}</span>
                      {item.hint && <span className="flex-none text-micro text-muted-foreground">{item.hint}</span>}
                    </button>
                  )
                })}
              </div>
            ))}
          </div>
        )}
      </div>

      {/* 解析结果：让人一眼看到「系统怎么理解这个名字」，也提示哪一段还没认出来 */}
      {hasParse && (
        <div className="flex flex-wrap items-center gap-1">
          {parsed.claimants.length > 0 && <Chip label="原告" value={parsed.claimants.join('、')} tone="ok" />}
          {parsed.defendants.length > 0 && <Chip label="被告" value={parsed.defendants.join('、')} tone="ok" />}
          {parsed.cause ? <Chip label="案由" value={parsed.cause} tone="ok" /> : <Chip label="案由" value="未识别" tone="mute" />}
        </div>
      )}
    </div>
  )
}

function Chip({ label, value, tone }: { label: string; value: string; tone: 'ok' | 'mute' }) {
  return (
    <span
      className={cn(
        'inline-flex max-w-full items-center gap-1 rounded-tag border px-1.5 py-[1px] text-micro',
        tone === 'ok'
          ? 'border-border-light bg-secondary text-secondary-foreground'
          : 'border-dashed border-border bg-card text-muted-foreground',
      )}
    >
      <span className="flex-none text-muted-foreground/80">{label}</span>
      <span className="min-w-0 truncate font-[560]">{value}</span>
    </span>
  )
}
