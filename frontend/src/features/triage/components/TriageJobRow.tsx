import { ChevronDown, Copy, Eye, Truck } from 'lucide-react'
import { toast } from 'sonner'

import { jobRouteSummary, jobTagLabel } from '../constants'
import { useTriagePageImage } from '../hooks/use-triage-page-image'
import type { TriageAction, TriageJob } from '../types'
import { cn } from '@/lib/utils'

interface TriageJobRowProps {
  job: TriageJob
  expanded: boolean
  busy: boolean
  onToggle: () => void
  onPreview: (page: number) => void
  onDecide: (action: TriageAction) => void
  onTrackExpress: () => void
}

function PageThumbCard({
  messageId,
  partIndex,
  page,
  label,
  onClick,
}: {
  messageId: number
  partIndex: number
  page: number
  label: string
  onClick: () => void
}) {
  const { url, loading } = useTriagePageImage(messageId, partIndex, page, 240, true)
  return (
    <button
      type="button"
      onClick={onClick}
      className="flex cursor-pointer flex-col overflow-hidden rounded-ctl border border-border bg-card text-left transition-colors hover:border-foreground"
    >
      <div className="flex h-[108px] w-full items-center justify-center bg-secondary/40">
        {loading && <span className="text-micro text-muted-foreground">载入中…</span>}
        {!loading && url && (
          <img src={url} alt={`第 ${page} 页`} className="h-full w-full object-contain" />
        )}
        {!loading && !url && (
          <span className="font-mono text-meta text-muted-foreground">P{page}</span>
        )}
      </div>
      <div className="flex items-center justify-between border-t border-border px-1.5 py-1 text-micro">
        <span className="truncate font-medium text-foreground">{label}</span>
        <span className="font-mono text-muted-foreground">P{page}</span>
      </div>
    </button>
  )
}

export function TriageJobRow({
  job,
  expanded,
  busy,
  onToggle,
  onPreview,
  onDecide,
  onTrackExpress,
}: TriageJobRowProps) {
  const tag = jobTagLabel(job)
  const routeText = jobRouteSummary(job)

  const thumbPages =
    job.sampled_pages.length > 0
      ? job.sampled_pages.slice(0, 2)
      : [
          { page: 1, label: '第 1 页' },
          ...(job.page_count > 1 ? [{ page: job.page_count, label: '末页' }] : []),
        ]

  const copyPath = async (p: string) => {
    try {
      await navigator.clipboard.writeText(p)
      toast.success('已复制路径')
    } catch {
      toast.error('复制失败')
    }
  }

  return (
    <div
      className={cn(
        'border-b border-border/60 last:border-b-0',
        job.is_conflict && 'border-l-2 border-l-status-yellow bg-status-yellow-bg/35',
      )}
    >
      {/* 极简单行：状态 · 文件与项目 · 去向 · 预览/拍板 */}
      <div
        role="button"
        tabIndex={0}
        aria-expanded={expanded}
        onClick={onToggle}
        onKeyDown={(e) => {
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault()
            onToggle()
          }
        }}
        className={cn(
          'grid cursor-pointer grid-cols-[76px_minmax(0,1.05fr)_minmax(0,1fr)_auto] items-center gap-3 px-4 py-2.5 text-left transition-colors hover:bg-secondary/45 max-[760px]:grid-cols-[minmax(0,1fr)_auto]',
          expanded && 'bg-secondary/35',
        )}
      >
        <div className="max-[760px]:hidden">
          <span
            className={cn(
              'inline-block rounded-tag border px-1.5 py-0.5 text-meta font-semibold whitespace-nowrap',
              job.is_conflict
                ? 'border-status-yellow/50 bg-status-yellow-bg text-status-yellow-fg'
                : 'border-border bg-secondary text-secondary-foreground',
            )}
          >
            {tag}
          </span>
        </div>

        <div className="flex min-w-0 items-baseline gap-2">
          <span className="flex-none font-mono text-small font-semibold text-foreground">{job.filename}</span>
          {job.target_name && (
            <span className="truncate text-small text-muted-foreground">{job.target_name}</span>
          )}
        </div>

        <div
          className={cn(
            'truncate text-small max-[760px]:hidden',
            job.is_conflict ? 'font-medium text-status-yellow-fg' : 'text-secondary-foreground',
          )}
        >
          {routeText}
        </div>

        <div className="flex flex-none items-center gap-2">
          <button
            type="button"
            onClick={(e) => {
              e.stopPropagation()
              onPreview(thumbPages[0]?.page ?? 1)
            }}
            className="inline-flex cursor-pointer items-center gap-1 rounded-ctl border border-border bg-card px-2 py-0.5 text-meta text-secondary-foreground transition-colors hover:bg-secondary hover:text-foreground"
          >
            <Eye className="h-3 w-3" />
            预览
          </button>
          {job.is_conflict ? (
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation()
                onToggle()
              }}
              className="cursor-pointer rounded-ctl bg-foreground px-2.5 py-0.5 text-meta font-semibold text-background transition-opacity hover:opacity-85"
            >
              {expanded ? '收起' : '拍板'}
            </button>
          ) : (
            <>
              <span className="font-mono text-meta text-muted-foreground">{job.received_label}</span>
              <ChevronDown
                className={cn('h-3.5 w-3.5 text-muted-foreground transition-transform', expanded && 'rotate-180')}
              />
            </>
          )}
        </div>
      </div>

      {/* 展开态：极简两栏（左可点放大预览 PDF；右 3 行依据/去向/按钮） */}
      {expanded && (
        <div className="border-t border-border/70 bg-background/70 px-4 py-3.5">
          <div className="grid grid-cols-[224px_minmax(0,1fr)] items-start gap-5 max-[760px]:grid-cols-1">
            <div>
              <div className="grid grid-cols-2 gap-2">
                {thumbPages.map((sp) => (
                  <PageThumbCard
                    key={sp.page}
                    messageId={job.inbox_message_id}
                    partIndex={job.part_index}
                    page={sp.page}
                    label={sp.label}
                    onClick={() => onPreview(sp.page)}
                  />
                ))}
              </div>
              <button
                type="button"
                onClick={() => onPreview(1)}
                className="mt-1.5 flex w-full cursor-pointer items-center justify-between px-0.5 text-meta text-muted-foreground hover:text-foreground"
              >
                <span>点击预览完整 PDF</span>
                <span className="font-mono">{job.page_count > 0 ? `共 ${job.page_count} 页` : '查看'}</span>
              </button>
            </div>

            <div className="flex min-w-0 flex-col gap-3">
              <div className="grid grid-cols-[54px_minmax(0,1fr)] items-baseline gap-2.5">
                <span className="text-meta text-muted-foreground">识别依据</span>
                <div className="flex flex-wrap gap-1.5">
                  {job.reasons.map((r, idx) => (
                    <span
                      key={idx}
                      className={cn(
                        'rounded-tag border px-2 py-0.5 text-meta',
                        r.warn
                          ? 'border-status-yellow/50 bg-status-yellow-bg font-semibold text-status-yellow-fg'
                          : 'border-border bg-card text-foreground',
                      )}
                    >
                      {r.text}
                    </span>
                  ))}
                </div>
              </div>

              {job.dest_paths.length > 0 && (
                <div className="grid grid-cols-[54px_minmax(0,1fr)] items-baseline gap-2.5">
                  <span className="text-meta text-muted-foreground">
                    {job.is_conflict ? '建议去向' : '落盘去向'}
                  </span>
                  <div className="flex min-w-0 flex-col gap-1.5">
                    {job.dest_paths.map((p, idx) => (
                      <div
                        key={idx}
                        className="flex items-center justify-between gap-2 rounded-ctl border border-border bg-card px-2.5 py-1"
                      >
                        <span className="truncate font-mono text-meta text-secondary-foreground" title={p}>
                          {p}
                        </span>
                        <button
                          type="button"
                          onClick={() => void copyPath(p)}
                          className="inline-flex flex-none cursor-pointer items-center gap-1 text-micro text-muted-foreground hover:text-foreground"
                        >
                          <Copy className="h-3 w-3" />
                          复制
                        </button>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              <div className="grid grid-cols-[54px_minmax(0,1fr)] items-center gap-2.5">
                <span className="text-meta text-muted-foreground">操作</span>
                <div className="flex flex-wrap items-center gap-2">
                  {job.is_conflict ? (
                    <>
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => onDecide('hybrid')}
                        className="cursor-pointer rounded-ctl bg-foreground px-3 py-1 text-small font-semibold text-background transition-opacity hover:opacity-85 disabled:opacity-45"
                      >
                        留底 + 拆归合同
                      </button>
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => onDecide('raw')}
                        className="cursor-pointer rounded-ctl border border-border bg-card px-2.5 py-1 text-small text-secondary-foreground hover:bg-secondary hover:text-foreground disabled:opacity-45"
                      >
                        仅存无脑扫描
                      </button>
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => onDecide('outbound')}
                        className="cursor-pointer rounded-ctl border border-border bg-card px-2.5 py-1 text-small text-secondary-foreground hover:bg-secondary hover:text-foreground disabled:opacity-45"
                      >
                        按寄出留痕
                      </button>
                    </>
                  ) : (
                    <>
                      <button
                        type="button"
                        onClick={() => onPreview(1)}
                        className="cursor-pointer rounded-ctl border border-border bg-card px-2.5 py-1 text-small text-secondary-foreground hover:bg-secondary hover:text-foreground"
                      >
                        预览原件
                      </button>
                      {job.intent === 'scan_out_mail' && job.tracking_no && (
                        <button
                          type="button"
                          disabled={busy}
                          onClick={onTrackExpress}
                          className="inline-flex cursor-pointer items-center gap-1 rounded-ctl border border-border bg-card px-2.5 py-1 text-small text-secondary-foreground hover:bg-secondary hover:text-foreground disabled:opacity-45"
                        >
                          <Truck className="h-3.5 w-3.5" />
                          查物流
                        </button>
                      )}
                      {job.intent !== 'scan_in_raw' && (
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => onDecide('raw')}
                          className="cursor-pointer rounded-ctl border border-border bg-card px-2.5 py-1 text-small text-muted-foreground hover:bg-secondary hover:text-foreground disabled:opacity-45"
                        >
                          改判仅留底
                        </button>
                      )}
                    </>
                  )}
                </div>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
