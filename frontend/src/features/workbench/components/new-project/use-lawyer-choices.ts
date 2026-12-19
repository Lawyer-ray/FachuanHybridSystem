import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'

import { useDebouncedValue } from '@/hooks/use-debounced-value'
import type { LawyerQuery } from '../../api/contract'
import type { LawyerListItem } from '../../types'

export type LawyerSource = LawyerListItem[] | ((query: LawyerQuery) => Promise<LawyerListItem[]>)

const PAGE_SIZE = 30

/** 同一弹窗的主办和各子项目共享相同搜索页，翻页不把前面几千人都堆到 DOM 里。 */
export function useLawyerChoices(source: LawyerSource, selected: number[]) {
  const [text, setText] = useState('')
  const [cursors, setCursors] = useState<number[]>([])
  const search = useDebouncedValue(text.trim(), 300)
  const editing = text.trim() !== search
  const beforeId = cursors.at(-1)
  const remote = typeof source === 'function'
  const page = useQuery({
    queryKey: ['workbench', 'lawyers', 'picker', search, beforeId],
    queryFn: ({ signal }) => remote ? source({ search, beforeId, limit: PAGE_SIZE + 1, signal }) : [],
    enabled: remote && !editing,
    staleTime: 60_000,
  })
  const options = remote ? (editing ? [] : (page.data ?? []).slice(0, PAGE_SIZE)) : source
  // 当前登录人和已选人可能在任何一页；检索结果变化不改变已提交的选择。
  const ids = [...new Set(selected)].sort((a, b) => a - b)
  const missing = ids.some((id) => !options.some((l) => l.id === id))
  const selectedQuery = useQuery({
    queryKey: ['workbench', 'lawyers', 'assigned', ids],
    queryFn: ({ signal }) => remote ? source({ ids, signal }) : [],
    enabled: remote && missing && !page.isPending,
    staleTime: 60_000,
  })
  const nameOf = (id: number) => {
    const name = options.find((l) => l.id === id)?.real_name ?? selectedQuery.data?.find((l) => l.id === id)?.real_name
    if (!name) return `律师 #${id}`
    return remote ? `${name} · #${id}` : name
  }
  const last = options.at(-1)
  const hasNext = !!last && (page.data?.length ?? 0) > PAGE_SIZE
  return {
    remote, options, nameOf, text,
    loading: editing || page.isPending,
    error: page.isError,
    retry: () => void page.refetch(),
    changeText: (value: string) => { setText(value); setCursors([]) },
    previous: cursors.length ? () => setCursors(cursors.slice(0, -1)) : undefined,
    next: hasNext ? () => setCursors([...cursors, last.id]) : undefined,
  }
}
