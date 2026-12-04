/**
 * 当事人库的多选状态（勾选框 + 表头全选本页）。
 *
 * 只存 id 数组：勾选要跨页保留（一次导出多个页面的当事人是常见诉求），
 * 存整行对象则会在翻页/改筛选后变成一批看不见的过期数据。
 * 顺序按勾选先后保留，导出时顺序才可预期。
 */

import { useCallback, useMemo, useState } from 'react'

export interface PartySelection {
  selectedIds: number[]
  /** 成员判定用：行组件每帧都要问一次，数组 includes 是 O(n) */
  selected: ReadonlySet<number>
  count: number
  isSelected: (id: number) => boolean
  toggle: (id: number) => void
  /** 表头勾选框：本页整批加/减，其它页已勾的保持不动 */
  toggleAll: (ids: number[], checked: boolean) => void
  clear: () => void
}

export function usePartySelection(): PartySelection {
  const [selectedIds, setSelectedIds] = useState<number[]>([])

  const selected = useMemo(() => new Set(selectedIds), [selectedIds])

  const toggle = useCallback((id: number) => {
    setSelectedIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]))
  }, [])

  const toggleAll = useCallback((ids: number[], checked: boolean) => {
    setSelectedIds((prev) => {
      const rest = prev.filter((x) => !ids.includes(x))
      return checked ? [...rest, ...ids] : rest
    })
  }, [])

  const isSelected = useCallback((id: number) => selected.has(id), [selected])

  const clear = useCallback(() => setSelectedIds([]), [])

  return { selectedIds, selected, count: selectedIds.length, isSelected, toggle, toggleAll, clear }
}
