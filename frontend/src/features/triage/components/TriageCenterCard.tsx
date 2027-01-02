import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from 'react-router'
import { toast } from 'sonner'

import { inboxPath } from '@/app/paths'
import { PANEL } from '@/components/shared/panel-styles'
import { cn } from '@/lib/utils'
import { decideTriageJob, listTriageJobs, TRIAGE_JOBS_KEY, triggerTriageExpressTrack } from '../api'
import { TRIAGE_TABS } from '../constants'
import type { TriageAction, TriageBucket, TriageJob } from '../types'
import { TriageJobRow } from './TriageJobRow'
import { TriagePdfModal } from './TriagePdfModal'

const COLLAPSED_ROW_LIMIT = 4

/**
 * 首页「分诊中枢」卡（位于左侧栏日历正下方、快捷工具上方）。
 *
 * 设计口径：
 * - 克制 Zinc 黑白灰，仅「待拍板」保留低饱和琥珀提示；
 * - 发票在后端 L0 静默直通右侧「待认领」，本卡只聚焦扫描/文件分流（4 桶：待拍板 / 寄出留痕 / 盖章定稿 / 收到材料）；
 * - 每行提供「预览」入口，展开态可点缩略图直开完整 PDF 翻页预览器。
 */
export function TriageCenterCard() {
  const queryClient = useQueryClient()
  const [bucket, setBucket] = useState<TriageBucket>('all')
  const [expandedId, setExpandedId] = useState<number | null>(null)
  const [showAll, setShowAll] = useState(false)
  const [previewTarget, setPreviewTarget] = useState<{ job: TriageJob; page: number } | null>(null)

  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: [...TRIAGE_JOBS_KEY, bucket],
    queryFn: () => listTriageJobs(bucket, 30),
    staleTime: 30_000,
  })

  const decideMutation = useMutation({
    mutationFn: ({ jobId, action }: { jobId: number; action: TriageAction }) =>
      decideTriageJob(jobId, { action }),
    onSuccess: (updated) => {
      toast.success(updated.reason || '已按拍板结果执行')
      void queryClient.invalidateQueries({ queryKey: TRIAGE_JOBS_KEY })
    },
    onError: () => {
      toast.error('执行失败，请稍后重试')
    },
  })

  const expressMutation = useMutation({
    mutationFn: (jobId: number) => triggerTriageExpressTrack(jobId),
    onSuccess: (res) => {
      toast.success(`已发起 ${res.carrier.toUpperCase()} 查件（${res.tracking_no}）`)
      void queryClient.invalidateQueries({ queryKey: TRIAGE_JOBS_KEY })
    },
    onError: () => {
      toast.error('发起快递查件失败')
    },
  })

  const counts = data?.counts ?? {
    all: 0,
    waiting_human: 0,
    outbound: 0,
    stamped: 0,
    inbound: 0,
    tracking_active: 0,
  }
  const items = data?.items ?? []
  const visible = showAll || bucket !== 'all' ? items : items.slice(0, COLLAPSED_ROW_LIMIT)
  const rest = items.length - visible.length

  const tabCount = (key: TriageBucket): number => counts[key] ?? 0

  return (
    <>
      <section className={`${PANEL} overflow-hidden`} aria-label="分诊中枢">
        <div className="flex items-center justify-between gap-3 px-4 pt-3.5 pb-2">
          <div className="flex items-baseline gap-2.5">
            <h2 className="text-body font-semibold text-foreground">分诊中枢</h2>
            <span className="text-meta text-muted-foreground">
              {counts.all > 0 ? `共 ${counts.all} 件 · 扫描件自动分流` : '扫描件自动分流'}
            </span>
          </div>
          <Link
            to={inboxPath()}
            className="text-meta text-muted-foreground underline underline-offset-3 transition-colors hover:text-foreground"
          >
            收件箱 →
          </Link>
        </div>

        {/* 下划线式极简分流页签 */}
        <div className="flex items-center gap-1 overflow-x-auto border-b border-border px-3" role="tablist">
          {TRIAGE_TABS.map((tab) => {
            const active = bucket === tab.key
            const n = tabCount(tab.key)
            const isWarnTab = tab.key === 'waiting_human' && n > 0
            return (
              <button
                key={tab.key}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => setBucket(tab.key)}
                className={cn(
                  'relative inline-flex cursor-pointer items-center gap-1.5 px-2.5 pt-1.5 pb-2 text-small whitespace-nowrap transition-colors',
                  active ? 'font-semibold text-foreground' : 'font-medium text-muted-foreground hover:text-foreground',
                )}
              >
                <span>{tab.label}</span>
                <span
                  className={cn(
                    'font-mono text-micro',
                    isWarnTab
                      ? 'rounded-pill border border-status-yellow/50 bg-status-yellow-bg px-1.5 font-bold text-status-yellow-fg'
                      : active
                        ? 'text-foreground'
                        : 'text-muted-foreground',
                  )}
                >
                  {n}
                </span>
                {active && <span className="absolute right-2 bottom-0 left-2 h-[2px] bg-foreground" />}
              </button>
            )
          })}
        </div>

        {/* 列表体 */}
        {isError ? (
          <div className="px-4 py-6 text-center text-small text-muted-foreground">
            分诊记录读取失败
            <button
              type="button"
              onClick={() => void refetch()}
              className="ml-2 cursor-pointer text-foreground underline underline-offset-3"
            >
              重试
            </button>
          </div>
        ) : isLoading ? (
          <div className="px-4 py-6 text-center text-small text-muted-foreground">正在加载分诊记录…</div>
        ) : visible.length === 0 ? (
          <div className="px-4 py-6 text-center text-small text-muted-foreground">
            {bucket === 'waiting_human' ? '暂无待拍板冲突件' : '暂无扫描分诊记录'}
          </div>
        ) : (
          <div>
            {visible.map((job) => (
              <TriageJobRow
                key={job.id}
                job={job}
                expanded={expandedId === job.id}
                busy={decideMutation.isPending || expressMutation.isPending}
                onToggle={() => setExpandedId((cur) => (cur === job.id ? null : job.id))}
                onPreview={(page) => setPreviewTarget({ job, page })}
                onDecide={(action) => decideMutation.mutate({ jobId: job.id, action })}
                onTrackExpress={() => expressMutation.mutate(job.id)}
              />
            ))}
          </div>
        )}

        {(rest > 0 || (showAll && items.length > COLLAPSED_ROW_LIMIT) || counts.tracking_active > 0) && (
          <div className="flex items-center justify-between border-t border-border/60 bg-background/50 px-4 py-2 text-meta text-muted-foreground">
            <span>
              {rest > 0 ? (
                <button
                  type="button"
                  onClick={() => setShowAll(true)}
                  className="cursor-pointer underline underline-offset-3 hover:text-foreground"
                >
                  展开其余 {rest} 条 ▾
                </button>
              ) : showAll && bucket === 'all' && items.length > COLLAPSED_ROW_LIMIT ? (
                <button
                  type="button"
                  onClick={() => setShowAll(false)}
                  className="cursor-pointer underline underline-offset-3 hover:text-foreground"
                >
                  收起 ▴
                </button>
              ) : null}
            </span>
            {counts.tracking_active > 0 && <span>快递追踪中 {counts.tracking_active} 单</span>}
          </div>
        )}
      </section>

      <TriagePdfModal
        job={previewTarget?.job ?? null}
        initialPage={previewTarget?.page ?? 1}
        onClose={() => setPreviewTarget(null)}
      />
    </>
  )
}
