import { useMutation, useQuery } from '@tanstack/react-query'
import { Loader2, RefreshCw, ShieldAlert } from 'lucide-react'
import { toast } from 'sonner'

import { LoadingBlock } from '@/components/shared/AsyncState'
import { StatusBadge } from '@/components/shared/StatusBadge'
import { errMessage } from '@/lib/errors'

import { checkCaseConflict, getCaseMaterialStatus, getCaseReadiness } from '../../api'
import { conflictLevelMeta, materialSlotMeta, readinessModeLabel, readinessSummary } from './notices'
import { SectionCard } from './SectionCard'

/* ───────────────────────── 就绪度 ───────────────────────── */

export function ReadinessCard({ caseId }: { caseId: number }) {
  const q = useQuery({
    queryKey: ['workbench', 'case-readiness', caseId],
    queryFn: () => getCaseReadiness(caseId),
    staleTime: 60_000,
  })
  return (
    <SectionCard
      title="案件就绪度"
      action={
        <button
          type="button"
          onClick={() => void q.refetch()}
          className="flex items-center gap-1 text-meta text-muted-foreground transition-colors hover:text-foreground pointer-coarse:min-h-11 pointer-coarse:px-2"
        >
          <RefreshCw className={q.isFetching ? 'size-3 animate-spin' : 'size-3'} aria-hidden /> 刷新
        </button>
      }
    >
      {q.isPending ? (
        <LoadingBlock size="sm" text="正在校验就绪度…" className="justify-start py-2" />
      ) : q.isError ? (
        <div className="text-small text-muted-foreground">
          就绪度读取失败：{errMessage(q.error, '请稍后重试')}
          <button type="button" className="ml-2 underline pointer-coarse:min-h-11 pointer-coarse:px-2" onClick={() => void q.refetch()}>
            重试
          </button>
        </div>
      ) : (
        <>
          <div className="mb-2 flex flex-wrap items-center gap-2 text-small">
            <StatusBadge tone={q.data.ready ? 'green' : 'yellow'}>
              {q.data.ready ? '就绪' : '有缺口'}
            </StatusBadge>
            <span className="text-meta text-muted-foreground">
              {readinessModeLabel(q.data.mode)} · {readinessSummary(q.data.passed, q.data.total)}
            </span>
          </div>
          {q.data.checks.length === 0 ? (
            <p className="text-small text-muted-foreground/75">
              当前阶段暂无专项校验（就绪度按「一审起诉条件」「二审答辩条件」两套问题分流）。
            </p>
          ) : (
            <ul className="space-y-1.5">
              {q.data.checks.map((c) => (
                <li key={c.key} className="flex items-start gap-2 text-small leading-[1.6]">
                  <span
                    aria-hidden
                    className={
                      'mt-[6px] size-[6px] flex-none rounded-full ' +
                      (c.ok ? 'bg-status-green' : 'bg-status-yellow')
                    }
                  />
                  <span className="min-w-0 flex-1">
                    <span className={c.ok ? 'text-secondary-foreground' : 'font-[600] text-foreground'}>
                      {c.label}
                    </span>
                    {c.detail && <span className="ml-1.5 text-meta text-muted-foreground">{c.detail}</span>}
                    {c.field && <span className="ml-1.5 text-micro text-muted-foreground/60">依据 {c.field}</span>}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </>
      )}
    </SectionCard>
  )
}

/* ───────────────────────── 材料齐备度 ───────────────────────── */

export function MaterialStatusCard({ caseId }: { caseId: number }) {
  const q = useQuery({
    queryKey: ['workbench', 'case-material-status', caseId],
    queryFn: () => getCaseMaterialStatus(caseId),
    staleTime: 60_000,
  })
  return (
    <SectionCard
      title="材料齐备度"
      action={
        <button
          type="button"
          onClick={() => void q.refetch()}
          className="flex items-center gap-1 text-meta text-muted-foreground transition-colors hover:text-foreground pointer-coarse:min-h-11 pointer-coarse:px-2"
        >
          <RefreshCw className={q.isFetching ? 'size-3 animate-spin' : 'size-3'} aria-hidden /> 刷新
        </button>
      }
    >
      {q.isPending ? (
        <LoadingBlock size="sm" text="正在核对材料…" className="justify-start py-2" />
      ) : q.isError ? (
        <div className="text-small text-muted-foreground">
          材料齐备度读取失败：{errMessage(q.error, '请稍后重试')}
          <button type="button" className="ml-2 underline pointer-coarse:min-h-11 pointer-coarse:px-2" onClick={() => void q.refetch()}>
            重试
          </button>
        </div>
      ) : (
        <>
          <div className="mb-2 flex flex-wrap items-center gap-2 text-small">
            <StatusBadge tone={q.data.ready ? 'green' : 'red'}>
              {q.data.ready ? '可递立案' : `缺 ${q.data.missing_count} 项`}
            </StatusBadge>
            <span className="text-meta text-muted-foreground tabular-nums">
              齐 {q.data.ok_count} / 需 {q.data.need_count}
              {q.data.stale_count > 0 ? ` · 待更新 ${q.data.stale_count}` : ''}
            </span>
          </div>
          <ul className="space-y-1">
            {q.data.slots.map((s) => {
              const meta = materialSlotMeta(s.status)
              return (
                <li key={s.key} className="flex flex-wrap items-baseline gap-2 text-small leading-[1.6]">
                  <StatusBadge tone={meta.tone} size="xs">
                    {meta.label}
                  </StatusBadge>
                  <span className="font-[550] text-secondary-foreground">{s.label}</span>
                  {s.file_names.length > 0 && (
                    <span className="min-w-0 truncate text-meta text-muted-foreground" title={s.file_names.join('、')}>
                      {s.file_names.join('、')}
                    </span>
                  )}
                  {s.status === 'miss' && s.reason && (
                    <span className="text-meta text-muted-foreground/70">{s.reason}</span>
                  )}
                </li>
              )
            })}
          </ul>
        </>
      )}
    </SectionCard>
  )
}

/* ───────────────────────── 利冲预检 ───────────────────────── */

export function ConflictCard({ caseId }: { caseId: number }) {
  const m = useMutation({
    mutationFn: () => checkCaseConflict(caseId),
    onError: (e) => toast.error(errMessage(e, '利冲预检失败，请重试')),
  })
  const data = m.data
  return (
    <SectionCard
      title="利益冲突预检"
      action={
        <button
          type="button"
          disabled={m.isPending}
          onClick={() => m.mutate()}
          className="flex items-center gap-1 text-meta text-muted-foreground transition-colors hover:text-foreground disabled:opacity-50 pointer-coarse:min-h-11 pointer-coarse:px-2"
        >
          {m.isPending && <Loader2 className="size-3 animate-spin" aria-hidden />}
          {m.isPending ? '正在比对…' : data ? '重新检查' : '开始检查'}
        </button>
      }
    >
      {!data ? (
        <p className="text-small text-muted-foreground/75">
          把本案当事人与既有客户 / 在办案件比对（同名+证件号同 → 确定冲突；同名不同证件号 → 疑似，需人工复核）。
          点右上角「开始检查」。
        </p>
      ) : data.blocked ? (
        <div className="mb-2 flex items-center gap-2 rounded-card border border-destructive/30 bg-destructive/5 px-3 py-2 text-small text-destructive">
          <ShieldAlert className="size-4 flex-none" aria-hidden />
          存在确定冲突（{data.hits.filter((h) => h.level === 'red').length} 条），请先停手并走利冲审批。
        </div>
      ) : (
        <p className="mb-2 text-small text-secondary-foreground">
          已比对 {data.checked_parties} 位当事人，
          {data.hits.length === 0 ? '未发现同名冲突。' : `有 ${data.hits.length} 条提示需人工核对。`}
        </p>
      )}
      {data && data.hits.length > 0 && (
        <ul className="space-y-2">
          {data.hits.map((h, i) => {
            const meta = conflictLevelMeta(h.level)
            return (
              <li key={i} className="rounded-card border border-border-light px-3 py-2 text-small">
                <div className="flex flex-wrap items-center gap-2">
                  <StatusBadge tone={meta.tone} size="xs">
                    {meta.label}
                  </StatusBadge>
                  <span className="font-[600] text-secondary-foreground">{h.party_name}</span>
                  <span className="text-meta text-muted-foreground">{h.legal_status}</span>
                  {h.matched_case_name && (
                    <span className="ml-auto min-w-0 break-words text-meta text-muted-foreground max-[680px]:ml-0">
                      命中案件：{h.matched_case_name}
                    </span>
                  )}
                </div>
                <div className="mt-1 text-meta leading-[1.55] text-muted-foreground">{h.reason || meta.hint}</div>
              </li>
            )
          })}
        </ul>
      )}
    </SectionCard>
  )
}
