import { useState } from 'react'
import { ArrowLeft, Copy, FileDown } from 'lucide-react'
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { format } from 'date-fns'

import { getParseRecord, listParseRecords, parseHistoryKeys, type ParseBlock, type ParseCoverage } from '../../../api'
import { cn } from '@/lib/utils'
import { errMessage } from '@/lib/errors'
import { Dialog, DialogContent } from '@/components/ui/dialog'
import { EmptyBlock, LoadingBlock } from '@/components/shared/AsyncState'
import { BTN, BTN_PRIMARY } from '../../../ui'
import { FlowNotice } from '../dialog/TaskFlowDialog'
import { copyOutcome, downloadOutcome } from '../doc-parse-outcome'
import { badgeOf } from './badges'
import { HistoryError } from './HistoryError'
import { HISTORY_PAGE_SIZE, HistoryHeader, HistoryPager } from './HistoryParts'
import { BlockReviewPanel } from '../review/BlockReviewPanel'

const STATUS_LABEL: Record<string, string> = {
  pending: '待处理',
  processing: '解析中',
  completed: '已完成',
  failed: '失败',
}

/** 后台解析任务尚未到终态（列表不过滤状态，processing/pending 记录也会被点开） */
const isParseInProgress = (status: string | undefined) => status === 'pending' || status === 'processing'

const PARSE_DETAIL_POLL_MS = 2_000

const GROUPS = [
  { value: '', label: '全部' },
  { value: 'completed', label: '已完成' },
  { value: 'failed', label: '失败' },
] as const

/**
 * 历史详情的结果展示：有块时给「逐块复核 / 全文」双切，无块时直出全文。
 *
 * 与 DocParseCard 的 ResultTabs 分开实现而不抽共用：两者数据源字段名不同
 * （这里直接拿落库的 blocks，那边拿 ParseOutcome），形状差异靠参数化抵消
 * 会把两边都弄成一层薄封装；宁可留两处，等下个消费方出现再收。
 */
function HistoryResultTabs({
  markdown,
  text,
  blocks,
  coverage,
}: {
  markdown: string
  text: string
  blocks: ParseBlock[] | null
  coverage: ParseCoverage | null
}) {
  const hasBlocks = !!blocks && blocks.length > 0
  const [view, setView] = useState<'text' | 'blocks'>('text')

  if (!hasBlocks) {
    return (
      <pre className="min-h-0 overflow-auto rounded-card border border-border bg-background px-3 py-2.5 text-meta leading-[1.7] whitespace-pre-wrap break-all">
        {markdown || text || '（解析结果为空）'}
      </pre>
    )
  }

  return (
    <div className="flex min-h-0 flex-col gap-2">
      <div className="flex flex-none items-center gap-1">
        {(
          [
            { key: 'blocks', label: '逐块复核' },
            { key: 'text', label: '全文' },
          ] as const
        ).map((t) => (
          <button
            key={t.key}
            type="button"
            onClick={() => setView(t.key)}
            className={cn(
              'rounded-ctl px-2.5 py-[4px] text-meta font-medium transition-colors',
              view === t.key
                ? 'bg-foreground text-background'
                : 'text-muted-foreground hover:bg-secondary hover:text-foreground',
            )}
          >
            {t.label}
          </button>
        ))}
      </div>
      {view === 'text' ? (
        <pre className="min-h-0 overflow-auto rounded-card border border-border bg-background px-3 py-2.5 text-meta leading-[1.7] whitespace-pre-wrap break-all">
          {markdown || text || '（解析结果为空）'}
        </pre>
      ) : (
        <BlockReviewPanel blocks={blocks} coverage={coverage} />
      )}
    </div>
  )
}

/**
 * 文档解析历史弹窗：同一弹窗内「列表 ⇄ 详情」切换（不叠第二层弹窗）——
 * 点某条进入详情看全文（复制/下载与结果弹窗同款），「← 返回」回列表。
 */
export function ParseHistoryDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) {
  const [group, setGroup] = useState('')
  const [page, setPage] = useState(1)
  // 非 null 时弹窗处于详情视图
  const [detailId, setDetailId] = useState<number | null>(null)

  const { data, isLoading, isError, error, refetch } = useQuery({
    queryKey: parseHistoryKeys.page(group, page),
    queryFn: () => listParseRecords(group || undefined, page),
    enabled: open,
    staleTime: 10_000,
    // 翻页/切组时保留上一屏数据，避免列表闪「正在加载…」、弹窗高度跳动
    placeholderData: keepPreviousData,
  })

  const {
    data: detail,
    isLoading: detailLoading,
    isError: detailIsError,
    error: detailError,
    refetch: refetchDetail,
  } = useQuery({
    queryKey: parseHistoryKeys.record(detailId),
    queryFn: () => getParseRecord(detailId!),
    enabled: detailId !== null && open,
    staleTime: 60_000,
    // 解析中/待处理的记录轮询详情，出结果或失败后自动停
    refetchInterval: (query) => (isParseInProgress(query.state.data?.status) ? PARSE_DETAIL_POLL_MS : false),
  })

  const closeAll = () => {
    // 关闭弹窗即回到列表视图，下次打开从头开始
    setDetailId(null)
    onOpenChange(false)
  }

  const items = data?.items ?? []
  const count = data?.count ?? 0
  const totalPages = Math.max(1, Math.ceil(count / HISTORY_PAGE_SIZE))

  const ok = detail?.status === 'completed'
  const outcome = detail
    ? {
        ok: detail.status === 'completed',
        markdown: detail.markdown ?? '',
        text: detail.text,
        method: detail.backend_used,
        error: detail.status === 'failed' ? detail.error_message : null,
        metadata: detail.metadata,
      }
    : null
  const baseName = (detail?.file_name ?? 'document').replace(/\.[^.]+$/, '')

  return (
    <Dialog
      open={open}
      onOpenChange={(o) => {
        if (!o) closeAll()
        else onOpenChange(o)
      }}
    >
      <DialogContent className="top-[46%] flex max-h-[calc(var(--app-vh)*80)] flex-col gap-0 p-0 sm:max-w-[560px]">
        {detailId === null ? (
          /* ───── 列表视图 ───── */
          <>
            <HistoryHeader title="历史解析" count={count}>
              <div className="flex items-center gap-1">
                {GROUPS.map((g) => (
                  <button
                    key={g.value}
                    type="button"
                    onClick={() => {
                      setGroup(g.value)
                      setPage(1)
                    }}
                    className={cn(
                      'rounded-ctl px-2.5 py-[5px] text-meta font-medium transition-colors',
                      group === g.value
                        ? 'bg-foreground text-background'
                        : 'text-muted-foreground hover:bg-secondary hover:text-foreground',
                    )}
                  >
                    {g.label}
                  </button>
                ))}
              </div>
            </HistoryHeader>

            <div className="min-h-0 flex-1 overflow-y-auto">
              {isError ? (
                <HistoryError error={errMessage(error, '历史记录加载失败')} onRetry={() => void refetch()} />
              ) : isLoading ? (
                <LoadingBlock text="正在加载…" />
              ) : items.length === 0 ? (
                <EmptyBlock>这个筛选下没有记录</EmptyBlock>
              ) : (
                items.map((it) => (
                  <button
                    key={it.id}
                    type="button"
                    onClick={() => setDetailId(it.id)}
                    className="flex w-full items-start gap-2.5 border-b border-border px-4 py-2.5 text-left transition-colors last:border-b-0 hover:bg-secondary/60"
                  >
                    <span
                      className={cn(
                        'mt-[2px] flex-none rounded-ctl border px-1.5 py-[1px] text-micro font-semibold whitespace-nowrap',
                        badgeOf(it.status),
                      )}
                    >
                      {STATUS_LABEL[it.status] ?? it.status}
                    </span>
                    <span className="min-w-0 flex-1">
                      <span className="line-clamp-1 text-small leading-snug font-medium text-foreground" title={it.file_name}>
                        {it.file_name}
                      </span>
                      <span className="mt-0.5 line-clamp-1 text-micro leading-snug text-muted-foreground">
                        {it.text_preview || (it.status === 'failed' ? it.error_message || '解析失败' : '（无预览）')}
                      </span>
                      <span className="mt-1 flex items-center gap-1.5 text-micro text-muted-foreground">
                        {/* created_at 生成物为可选（null 兜底不渲染），避免 new Date(undefined) 得 Invalid Date */}
                        {it.created_at && <span>{format(new Date(it.created_at), 'MM-dd HH:mm')}</span>}
                        {it.backend_used && (
                          <>
                            <span>·</span>
                            <span>{it.backend_used}</span>
                          </>
                        )}
                      </span>
                    </span>
                  </button>
                ))
              )}
            </div>

            <HistoryPager page={page} totalPages={totalPages} onChange={setPage} />
          </>
        ) : (
          /* ───── 详情视图 ───── */
          <>
            <div className="flex flex-none items-center gap-2.5 border-b border-border px-3 py-3 pr-10">
              <button
                type="button"
                onClick={() => setDetailId(null)}
                className="flex h-[26px] flex-none items-center gap-1 rounded-ctl border border-border bg-card px-2 text-meta font-medium text-secondary-foreground transition-colors hover:bg-secondary hover:text-foreground"
              >
                <ArrowLeft className="h-3 w-3" />
                返回
              </button>
              <div className="min-w-0 flex-1">
                <div className="truncate text-body font-semibold" title={detail?.file_name}>
                  {detail?.file_name ?? '正在载入…'}
                </div>
                {detail && (
                  <div className="mt-0.5 flex items-center gap-1.5 text-micro text-muted-foreground">
                    <span className={cn('rounded-ctl border px-1.5 py-[1px] text-micro font-semibold', badgeOf(detail.status))}>
                      {STATUS_LABEL[detail.status] ?? detail.status}
                    </span>
                    {/* created_at 生成物为可选（null 兜底不渲染） */}
                    {detail.created_at && <span>{format(new Date(detail.created_at), 'MM-dd HH:mm')}</span>}
                    {detail.backend_used && <span>· {detail.backend_used}</span>}
                  </div>
                )}
              </div>
            </div>

            <div className="min-h-0 flex-1 overflow-y-auto px-4 py-3">
              {detailIsError ? (
                <HistoryError error={errMessage(detailError, '记录详情加载失败')} onRetry={() => void refetchDetail()} />
              ) : detailLoading || !detail ? (
                <LoadingBlock text="正在载入记录…" className="px-0" />
              ) : ok && outcome ? (
                <HistoryResultTabs
                  markdown={outcome.markdown}
                  text={outcome.text}
                  blocks={detail.blocks ?? null}
                  coverage={null}
                />
              ) : isParseInProgress(detail.status) ? (
                <FlowNotice kind="info">
                  {STATUS_LABEL[detail.status] ?? detail.status}，完成后会自动显示解析结果
                </FlowNotice>
              ) : (
                <FlowNotice kind="error">{detail.error_message || '该次解析失败'}</FlowNotice>
              )}
            </div>

            <div className="flex flex-none items-center justify-end gap-2 border-t border-border px-4 py-2.5">
              {ok && outcome && (
                <>
                  <button type="button" className={BTN} onClick={() => void copyOutcome(outcome)}>
                    <Copy className="h-3.5 w-3.5" />
                    复制全文
                  </button>
                  <button type="button" className={BTN_PRIMARY} onClick={() => downloadOutcome(outcome, baseName)}>
                    <FileDown className="h-3.5 w-3.5" />
                    {outcome.markdown ? '下载 .md' : '下载 .txt'}
                  </button>
                </>
              )}
              <button type="button" className={ok ? BTN : BTN_PRIMARY} onClick={closeAll}>
                关闭
              </button>
            </div>
          </>
        )}
      </DialogContent>
    </Dialog>
  )
}
