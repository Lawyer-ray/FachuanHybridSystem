import { useEffect, useMemo, useState } from 'react'
import { ChevronLeft, ChevronRight, ExternalLink, X } from 'lucide-react'

import { openTriagePdfPreview } from '../api'
import { useTriagePageImage } from '../hooks/use-triage-page-image'
import type { TriageJob } from '../types'
import { cn } from '@/lib/utils'

interface TriagePdfModalProps {
  job: TriageJob | null
  initialPage?: number
  onClose: () => void
}

/**
 * 极简 PDF 翻页预览弹窗：
 * - 左侧目录优先标出大脑采样查看过的关键页（如「入站封皮」「签署页」「监督卡」），并支持浏览全部页；
 * - 主视图调用既有鉴权缩略图端点以 640px 清晰呈现单页，顶部提供「打开完整原件」直链；
 * - 顶部保留「AI 依据条」开关，默认简洁不遮挡原件。
 */
export function TriagePdfModal({ job, initialPage = 1, onClose }: TriagePdfModalProps) {
  const [page, setPage] = useState(initialPage)
  const [showSignals, setShowSignals] = useState(true)

  useEffect(() => {
    if (job) setPage(Math.max(1, initialPage))
  }, [job, initialPage])

  useEffect(() => {
    if (!job) return
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [job, onClose])

  const totalPages = Math.max(1, job?.page_count ?? 1)
  const sampledMap = useMemo(() => {
    const map = new Map<number, string>()
    for (const sp of job?.sampled_pages ?? []) {
      map.set(sp.page, sp.label)
    }
    return map
  }, [job])

  const pageNumbers = useMemo(() => {
    const maxListed = Math.min(totalPages, 30)
    return Array.from({ length: maxListed }, (_, i) => i + 1)
  }, [totalPages])

  const { url, loading, error } = useTriagePageImage(
    job?.inbox_message_id ?? null,
    job?.part_index ?? 0,
    page,
    640,
    job !== null,
  )

  if (!job) return null

  const activeSampleLabel = sampledMap.get(page)

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label={`预览 ${job.filename}`}
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose()
      }}
      className="fixed inset-0 z-[140] flex items-center justify-center bg-foreground/50 p-4 backdrop-blur-[2px]"
    >
      <div className="flex h-[min(calc(var(--app-vh)*86),760px)] w-[min(940px,100%)] flex-col overflow-hidden rounded-panel border border-border bg-card shadow-md">
        {/* 顶栏 */}
        <div className="flex items-center justify-between gap-3 border-b border-border px-4 py-3">
          <div className="flex min-w-0 items-baseline gap-2.5">
            <span className="truncate font-mono text-small font-semibold text-foreground">{job.filename}</span>
            {job.target_name && (
              <span className="truncate text-meta text-muted-foreground">{job.target_name}</span>
            )}
          </div>
          <div className="flex flex-none items-center gap-2">
            <button
              type="button"
              onClick={() => setShowSignals((v) => !v)}
              className={cn(
                'cursor-pointer rounded-ctl border px-2.5 py-1 text-meta font-medium transition-colors',
                showSignals
                  ? 'border-foreground bg-foreground text-background'
                  : 'border-border bg-card text-secondary-foreground hover:bg-secondary',
              )}
            >
              识别依据：{showSignals ? '开' : '关'}
            </button>
            <button
              type="button"
              onClick={() => void openTriagePdfPreview(job.inbox_message_id, job.part_index)}
              className="inline-flex cursor-pointer items-center gap-1 rounded-ctl border border-border bg-card px-2.5 py-1 text-meta text-secondary-foreground transition-colors hover:bg-secondary hover:text-foreground"
            >
              打开原件
              <ExternalLink className="h-3 w-3" />
            </button>
            <button
              type="button"
              onClick={onClose}
              aria-label="关闭预览"
              className="flex h-7 w-7 cursor-pointer items-center justify-center rounded-ctl border border-border text-muted-foreground hover:bg-secondary hover:text-foreground"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        {/* 可折叠识别依据条 */}
        {showSignals && job.reasons.length > 0 && (
          <div className="flex flex-wrap items-center gap-1.5 border-b border-border bg-secondary/40 px-4 py-2">
            {activeSampleLabel && (
              <span className="rounded-tag bg-foreground px-1.5 py-0.5 text-micro font-semibold text-background">
                当前页：{activeSampleLabel}
              </span>
            )}
            {job.reasons.map((r, idx) => (
              <span
                key={idx}
                className={cn(
                  'rounded-tag border px-2 py-0.5 text-micro',
                  r.warn
                    ? 'border-status-yellow/50 bg-status-yellow-bg font-semibold text-status-yellow-fg'
                    : 'border-border bg-card text-secondary-foreground',
                )}
              >
                {r.text}
              </span>
            ))}
          </div>
        )}

        {/* 主体：左侧页码轨 + 右侧页面画布 */}
        <div className="grid min-h-0 flex-1 grid-cols-[120px_minmax(0,1fr)] bg-secondary/50 max-[640px]:grid-cols-1">
          <aside className="flex flex-col gap-1.5 overflow-y-auto border-r border-border bg-background p-2.5 max-[640px]:hidden">
            {pageNumbers.map((num) => {
              const label = sampledMap.get(num)
              const active = num === page
              return (
                <button
                  key={num}
                  type="button"
                  onClick={() => setPage(num)}
                  className={cn(
                    'flex cursor-pointer flex-col items-start rounded-ctl border px-2.5 py-1.5 text-left transition-colors',
                    active
                      ? 'border-foreground bg-card font-semibold text-foreground'
                      : 'border-border bg-card/70 text-muted-foreground hover:bg-card hover:text-foreground',
                  )}
                >
                  <span className="font-mono text-meta">第 {num} 页</span>
                  {label && <span className="mt-0.5 truncate text-micro text-secondary-foreground">{label}</span>}
                </button>
              )
            })}
          </aside>

          <div className="flex min-h-0 flex-col items-center justify-between overflow-y-auto p-4">
            <div className="flex w-full max-w-[600px] flex-1 items-center justify-center">
              {loading && <div className="text-small text-muted-foreground">正在加载第 {page} 页…</div>}
              {!loading && error && (
                <div className="rounded-card border border-border bg-card px-5 py-8 text-center text-small text-muted-foreground">
                  暂无法渲染该页缩略图，可点击右上角「打开原件」查看完整 PDF。
                </div>
              )}
              {!loading && !error && url && (
                <img
                  src={url}
                  alt={`${job.filename} 第 ${page} 页`}
                  className="max-h-[calc(var(--app-vh)*62)] w-auto rounded-ctl border border-border bg-card object-contain shadow-sm"
                />
              )}
            </div>

            <div className="mt-3 flex items-center gap-3">
              <button
                type="button"
                disabled={page <= 1}
                onClick={() => setPage((p) => Math.max(1, p - 1))}
                className="inline-flex cursor-pointer items-center gap-1 rounded-ctl border border-border bg-card px-2.5 py-1 text-meta text-secondary-foreground hover:bg-secondary disabled:cursor-not-allowed disabled:opacity-40"
              >
                <ChevronLeft className="h-3.5 w-3.5" />
                上一页
              </button>
              <span className="font-mono text-meta text-muted-foreground">
                {page} / {totalPages}
              </span>
              <button
                type="button"
                disabled={page >= totalPages}
                onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                className="inline-flex cursor-pointer items-center gap-1 rounded-ctl border border-border bg-card px-2.5 py-1 text-meta text-secondary-foreground hover:bg-secondary disabled:cursor-not-allowed disabled:opacity-40"
              >
                下一页
                <ChevronRight className="h-3.5 w-3.5" />
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}
