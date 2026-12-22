import type { InfiniteData, QueryClient } from '@tanstack/react-query'

import { INBOX_LIST_KEY } from '../api'
import type { InboxRow } from '../types'

/**
 * 刷新收件箱列表缓存（SSE 新邮件 / 同步完成 / 转材料包后调用）。
 *
 * 为什么不能直接 `invalidateQueries({ queryKey: INBOX_LIST_KEY })`：列表现在是
 * 游标分页的 infinite query（queryKey 不含 cursor），TanStack v5 失效它会按
 * 已加载页数逐页重新请求——用户翻到第 5 页后每来一封新邮件就发 5 个请求，
 * 而新邮件只会改变第一页的内容。这里先把缓存裁成仅第一页再失效，
 * 让 refetch 只发一次第一页请求；0/1 页时数据原样保留。
 */
export function refreshInboxList(qc: QueryClient): Promise<void> {
  qc.setQueriesData<InfiniteData<InboxRow[]>>({ queryKey: INBOX_LIST_KEY }, (data) =>
    data && data.pages.length > 1
      ? { pages: data.pages.slice(0, 1), pageParams: data.pageParams.slice(0, 1) }
      : data,
  )
  return qc.invalidateQueries({ queryKey: INBOX_LIST_KEY })
}
