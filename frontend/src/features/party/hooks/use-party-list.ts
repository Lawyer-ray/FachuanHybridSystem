/**
 * 当事人库列表：**URL 就是视图状态**。
 *
 * 筛选与页码全部落在 `useSearchParams` 上（`filterFromSearch` / `searchFromFilter`
 * 是唯一翻译层），因此刷新、前进后退、把链接贴给同事，看到的都是同一批人。
 * 组件里不再存一份 filter state——两处真值一定会漂：地址栏写着「我方」而列表
 * 还停在全部，是这类页面最常见的投诉。
 *
 * 搜索防抖不在这里：`PartyFilterBar` 敲停 250ms 才把关键词写回 URL，
 * 到这里的 `filter.keyword` 已经是「该发的值」，再防抖一次只会让首屏多等一截。
 */

import { useCallback, useEffect, useMemo } from 'react'
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { useSearchParams } from 'react-router'

import { errMessage } from '@/lib/errors'

import { listParties } from '../api'
import { EMPTY_FILTER, filterFromSearch, searchFromFilter } from '../domain'
import type { PartyFacets, PartyListFilter, PartyListItem } from '../types'

/**
 * 本域**列表**的 query key 工厂：键里带上整份筛选，任一条件变化即换缓存槽。
 *
 * 名字特意带 `List`：详情那一份在 `use-party-detail.ts` 里也叫 `partyKeys`
 * （`detail` / `relations` / `history`），两个同名导出会让「我引的到底是哪一把」
 * 只能靠 import 路径猜。两把都挂在 `['party', …]` 前缀下，按前缀失效时一起命中。
 */
export const partyListKeys = {
  list: (filter: PartyListFilter) => ['party', 'list', filter] as const,
}

export interface PartyListState {
  /** 当前筛选（由 URL 反解，不是本地 state） */
  filter: PartyListFilter
  /** 改筛选：一律回到第 1 页——条件变了还停在第 5 页只会看到空表 */
  setFilter: (next: PartyListFilter) => void
  setPage: (page: number) => void
  clearFilters: () => void
  items: PartyListItem[]
  /** 当前筛选命中数（不是全库总数，全库口径看 facets.total） */
  total: number
  totalPages: number
  /** 全库计数：页头摘要与 chip 上的数字，翻页时保持不变 */
  facets: PartyFacets | null
  isLoading: boolean
  /** 翻页/改筛选请求进行中（keepPreviousData 期间旧表仍在显示） */
  isFetching: boolean
  error: string | null
  refetch: () => void
}

export function usePartyList(): PartyListState {
  const [params, setParams] = useSearchParams()

  // react-router 每次渲染都返回新的 URLSearchParams 实例，直接当依赖会让 filter
  // 每帧重建、queryKey 跟着抖。用它的字符串形态当唯一依赖。
  const search = params.toString()
  const filter = useMemo(() => filterFromSearch(new URLSearchParams(search)), [search])

  const setFilter = useCallback(
    (next: PartyListFilter) => {
      // replace：筛选是「在这一页里换视角」，不该往浏览器历史里堆一长串
      setParams(searchFromFilter({ ...next, page: 1 }), { replace: true })
    },
    [setParams],
  )

  const setPage = useCallback(
    (page: number) => {
      setParams(searchFromFilter({ ...filter, page }), { replace: true })
    },
    [filter, setParams],
  )

  const clearFilters = useCallback(() => setFilter(EMPTY_FILTER), [setFilter])

  const query = useQuery({
    queryKey: partyListKeys.list(filter),
    queryFn: ({ signal }) => listParties(filter, signal),
    staleTime: 60_000,
    // 翻页时保留上一页：表体不塌成加载块，避免每次翻页整屏闪一下
    placeholderData: keepPreviousData,
  })

  const total = query.data?.total ?? 0
  // 正常走后端回传的 page_size；响应还没到（首屏）时用 URL 里那份——地址栏的 `?size=`
  // 已被 `filterFromSearch` 白名单过，比写死一个默认值更贴用户意图
  const pageSize = query.data?.page_size ?? filter.pageSize
  const totalPages = Math.max(1, Math.ceil(total / pageSize))

  /**
   * 页码越界回夹：删档、改筛选、或直接把 `?page=99` 贴进来，都会让当前页落在最后一页
   * 之外（表体空白、页码器显示「第 99 / 3 页」）。回夹只在**本轮响应真到了**之后做——
   * 数据没到时 total 是 0，会把它误夹到第 1 页，把可分享的 `?page=3` 吃掉。
   *
   * 写回的仍是 URL（replace），下一次渲染 `filter.page === totalPages`，effect 自然收敛：
   * 不存在「URL 改 → 回夹 → URL 再变」的循环。也正因为它就是一次 URL 写入，
   * 留在这个唯一写 URL 的 hook 里，而不是页面层再补一个 effect。
   */
  useEffect(() => {
    if (!query.data || filter.page <= totalPages) return
    setPage(totalPages)
  }, [filter.page, query.data, setPage, totalPages])

  return {
    filter,
    setFilter,
    setPage,
    clearFilters,
    items: query.data?.items ?? [],
    total,
    totalPages,
    facets: query.data?.facets ?? null,
    isLoading: query.isPending,
    isFetching: query.isFetching,
    error: query.error ? errMessage(query.error, '当事人库加载失败') : null,
    refetch: () => {
      void query.refetch()
    },
  }
}
