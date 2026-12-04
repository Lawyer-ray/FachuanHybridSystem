/**
 * 当事人库筛选栏（**纯受控**）：搜索 + 阵营 + 主体类型 + 三个开关。
 *
 * 自己不留筛选真值：值来自 `PartyListFilter`（上游从 URL 反解），改动一律
 * `onChange` 往上抛。唯一例外是搜索框里的**原始文本**——防抖必须发生在输入框
 * 这一层，敲停 250ms 才把关键词交出去，否则每个按键都会改一次 URL 并打一次后端。
 *
 * 计数来自后端 facets（全库口径）：`全部/我方/对方` 与两个开关上的数字是「全库
 * 有多少人符合」，不是「当前筛选命中多少」——后者会让 chip 数字随自己的筛选自指坍缩。
 */

import { useEffect, useRef, useState, type ReactNode } from 'react'
import { Check, Search } from 'lucide-react'

import { useDebouncedValue } from '@/hooks/use-debounced-value'

import { CLIENT_TYPE_LABEL, SIDE_LABEL } from '../domain'
import type { PartyClientType, PartyFacets, PartyListFilter, PartySide } from '../types'

const SEARCH_DEBOUNCE_MS = 250

const SIDE_OPTIONS: Array<{ value: PartySide | 'all'; label: string }> = [
  { value: 'all', label: '全部' },
  { value: 'ours', label: SIDE_LABEL.ours },
  { value: 'theirs', label: SIDE_LABEL.theirs },
]

const TYPE_OPTIONS: Array<{ value: PartyClientType | 'all'; label: string }> = [
  { value: 'all', label: '全部' },
  { value: 'natural', label: CLIENT_TYPE_LABEL.natural },
  { value: 'legal', label: CLIENT_TYPE_LABEL.legal },
  { value: 'non_legal_org', label: CLIENT_TYPE_LABEL.non_legal_org },
]

export interface PartyFilterBarProps {
  filter: PartyListFilter
  /** 全库计数；首次加载完成前为 null，此时 chip 只显示文案不显示数字 */
  facets: PartyFacets | null
  onChange: (next: PartyListFilter) => void
}

export function PartyFilterBar({ filter, facets, onChange }: PartyFilterBarProps) {
  const [keyword, setKeyword] = useState(filter.keyword)
  const debounced = useDebouncedValue(keyword, SEARCH_DEBOUNCE_MS)
  /**
   * 上一次「自己交出去」的关键词。用来区分两种 filter.keyword 变化：
   * 自己防抖提交的（别回灌，否则会把用户还在敲的字冲掉）与外部改的
   * （「清除筛选」、地址栏手改——必须回灌，否则输入框与列表对不上）。
   */
  const committed = useRef(filter.keyword)

  useEffect(() => {
    if (filter.keyword === committed.current) return
    committed.current = filter.keyword
    setKeyword(filter.keyword)
  }, [filter.keyword])

  useEffect(() => {
    if (debounced === filter.keyword) return
    committed.current = debounced
    onChange({ ...filter, keyword: debounced })
  }, [debounced, filter, onChange])

  /** 阵营 chip 上的数字：全库口径（用命中数会让 chip 随自己的筛选自指坍缩，见文件头） */
  const sideCount = (side: PartySide | 'all') => {
    if (!facets) return undefined
    if (side === 'ours') return facets.ours
    if (side === 'theirs') return facets.theirs
    return facets.total
  }

  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
      <label className="flex h-[33px] w-[300px] flex-none items-center gap-[7px] rounded-[10px] border border-border bg-card/65 px-3 transition-all focus-within:border-input focus-within:bg-card focus-within:shadow-sm">
        <Search className="size-3.5 shrink-0 text-muted-foreground" />
        <input
          value={keyword}
          onChange={(e) => setKeyword(e.target.value)}
          type="text"
          placeholder="搜索姓名 / 电话 / 证件号"
          className="min-w-0 flex-1 bg-transparent text-xs text-foreground outline-none placeholder:text-muted-foreground"
        />
      </label>

      <Group label="阵营">
        {SIDE_OPTIONS.map((o) => (
          <Chip
            key={o.value}
            label={o.label}
            count={sideCount(o.value)}
            on={filter.side === o.value}
            onClick={() => onChange({ ...filter, side: o.value })}
          />
        ))}
      </Group>

      <Group label="类型">
        {TYPE_OPTIONS.map((o) => (
          <Chip
            key={o.value}
            label={o.label}
            on={filter.clientType === o.value}
            onClick={() => onChange({ ...filter, clientType: o.value })}
          />
        ))}
      </Group>

      <Group label="只看">
        <Chip
          label="有子项目"
          count={facets?.with_cases}
          on={filter.hasCases}
          title="只看已经挂在子项目上的当事人"
          onClick={() => onChange({ ...filter, hasCases: !filter.hasCases })}
        />
        <Chip
          label="重复候选"
          count={facets?.duplicates}
          on={filter.onlyDuplicates}
          title="同名或同证件号的档案：合并前先在这里核对"
          onClick={() => onChange({ ...filter, onlyDuplicates: !filter.onlyDuplicates })}
        />
        <Chip
          label="含已停用"
          on={filter.includeArchived}
          title="停用是软下架：默认不参与列表与检索，这里放开"
          onClick={() => onChange({ ...filter, includeArchived: !filter.includeArchived })}
        />
      </Group>
    </div>
  )
}

/** 一组 chip 前面的小标题：三个「全部」并排时，没有它读不出各自管什么 */
function Group({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex flex-wrap items-center gap-1.5">
      <span className="text-[11px] text-muted-foreground">{label}</span>
      {children}
    </div>
  )
}

/** 单颗筛选 chip（与 workbench 的 FilterBar 同款描边药丸，黑底表示已选中） */
function Chip({
  label,
  count,
  on,
  onClick,
  title,
}: {
  label: string
  count?: number
  on: boolean
  onClick: () => void
  title?: string
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-pressed={on}
      title={title}
      className={
        'inline-flex items-center gap-1.5 rounded-full border px-3 py-[4.5px] text-xs transition-colors ' +
        (on
          ? 'border-foreground bg-foreground font-[550] text-background'
          : 'border-border bg-card text-secondary-foreground hover:border-input hover:bg-secondary')
      }
    >
      {on ? <Check className="size-3" aria-hidden /> : null}
      {label}
      {count != null ? (
        <span
          className={
            'text-[10.5px] tabular-nums ' + (on ? 'text-background/55' : 'text-muted-foreground/70')
          }
        >
          {count}
        </span>
      ) : null}
    </button>
  )
}
