import { errMessage } from '@/lib/errors'

/**
 * 列表底部的分页脚：加载更多 / 加载更多失败可重试 / 末页计数。
 *
 * 收件箱列表与材料包网格共用同一套翻页交互与文案；加载更多失败**不清空已加载
 * 内容**——重试入口原地替换按钮，律师不会因为最后一页超时就连带丢掉前面看过
 * 的几百条。与 `ProjectMemoryDrawer` 的 `ProjectNotesPager` 同构。
 */
export function LoadMorePager({
  loaded,
  hasMore,
  fetching,
  error,
  onLoadMore,
}: {
  loaded: number
  hasMore: boolean
  fetching: boolean
  error: unknown
  onLoadMore: () => void
}) {
  if (error != null) {
    return (
      <div
        role="alert"
        className="mx-4 my-3 flex items-center justify-between gap-3 rounded-card bg-secondary px-2.5 py-2 text-small text-destructive"
      >
        <span>加载更多失败：{errMessage(error, '请稍后重试')}</span>
        <button type="button" className="flex-none underline underline-offset-2 pointer-coarse:min-h-11 pointer-coarse:px-2" onClick={onLoadMore}>
          重试
        </button>
      </div>
    )
  }
  if (hasMore) {
    return (
      <div className="px-4 py-3">
        <button
          type="button"
          disabled={fetching}
          onClick={onLoadMore}
          className="w-full rounded-card border border-border px-2.5 py-2 text-small text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground disabled:opacity-60 pointer-coarse:min-h-11"
        >
          {fetching ? '加载中…' : '加载更多'}
        </button>
      </div>
    )
  }
  return <p className="py-3 text-center text-meta text-muted-foreground">已全部加载 {loaded} 条</p>
}
