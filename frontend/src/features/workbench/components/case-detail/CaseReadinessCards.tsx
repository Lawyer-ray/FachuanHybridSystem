import { useQuery } from '@tanstack/react-query'
import { RefreshCw, Sparkles } from 'lucide-react'

import { LoadingBlock } from '@/components/shared/AsyncState'
import { StatusBadge } from '@/components/shared/StatusBadge'
import { prefillCopilot } from '@/features/copilot/launch'
import { errMessage } from '@/lib/errors'

import { getCaseMaterialStatus, getCaseReadiness } from '../../api'
import {
  materialSlotMeta,
  readinessFieldLabel,
  readinessModeLabel,
  readinessSummary,
} from './notices'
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
          className="flex cursor-pointer items-center gap-1 text-meta text-muted-foreground transition-colors hover:text-foreground pointer-coarse:min-h-11 pointer-coarse:px-2"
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
          <button
            type="button"
            className="ml-2 cursor-pointer underline pointer-coarse:min-h-11 pointer-coarse:px-2"
            onClick={() => void q.refetch()}
          >
            重试
          </button>
        </div>
      ) : (
        <>
          <div className="mb-2.5 flex flex-wrap items-center gap-2 text-small">
            <StatusBadge tone={q.data.ready ? 'green' : 'yellow'}>
              {q.data.ready ? '就绪' : '有缺口'}
            </StatusBadge>
            <span className="text-meta text-muted-foreground">
              {readinessModeLabel(q.data.mode)} · {readinessSummary(q.data.passed, q.data.total)}
            </span>
          </div>
          {q.data.checks.length === 0 ? (
            <p className="text-small text-muted-foreground">
              当前阶段暂无专项校验（就绪度按「一审起诉条件」「二审答辩条件」两套问题分流）。
            </p>
          ) : (
            <ul className="space-y-1.5">
              {q.data.checks.map((c) => {
                const sourceLabel = c.field ? readinessFieldLabel(c.field) : ''
                return (
                  <li key={c.key} className="flex items-start gap-2 text-small leading-[1.6]">
                    <span
                      aria-hidden
                      className={
                        'mt-[7px] size-[6px] flex-none rounded-full ' +
                        (c.ok ? 'bg-status-green' : 'bg-status-yellow')
                      }
                    />
                    <span className="min-w-0 flex-1">
                      <span className={c.ok ? 'text-secondary-foreground' : 'font-[600] text-foreground'}>
                        {c.label}
                      </span>
                      {c.detail && <span className="ml-1.5 text-meta text-muted-foreground">{c.detail}</span>}
                      {sourceLabel && (
                        <span
                          className="ml-1.5 text-micro text-muted-foreground"
                          title={c.field ? `数据字段：${c.field}` : undefined}
                        >
                          · {sourceLabel}
                        </span>
                      )}
                    </span>
                  </li>
                )
              })}
            </ul>
          )}
        </>
      )}
    </SectionCard>
  )
}

/* ───────────────────────── 材料齐备度 ───────────────────────── */

const AGENT_MATERIAL_AUDIT_PROMPT =
  '请结合本案案由、卷宗文件与已上传材料，逐项梳理起诉/抗辩所需核心证据与缺口材料清单，并说明每项缺失对立案或举证的影响。'

export function MaterialStatusCard({ caseId, caseName }: { caseId: number; caseName?: string }) {
  const q = useQuery({
    queryKey: ['workbench', 'case-material-status', caseId],
    queryFn: () => getCaseMaterialStatus(caseId),
    staleTime: 60_000,
  })
  const askAgentAudit = () => {
    prefillCopilot(AGENT_MATERIAL_AUDIT_PROMPT, {
      origin: 'case',
      refId: caseId,
      title: caseName || `案件 #${caseId}`,
    })
  }
  return (
    <SectionCard
      title="材料齐备度"
      action={
        <div className="flex items-center gap-3">
          <button
            type="button"
            onClick={askAgentAudit}
            title="打开右侧全局 Bot，结合本案卷宗做 AI 深度材料核查"
            className="flex cursor-pointer items-center gap-1 text-meta font-[550] text-secondary-foreground transition-colors hover:text-foreground pointer-coarse:min-h-11 pointer-coarse:px-2"
          >
            <Sparkles className="size-3" aria-hidden /> Agent 核查
          </button>
          <button
            type="button"
            onClick={() => void q.refetch()}
            className="flex cursor-pointer items-center gap-1 text-meta text-muted-foreground transition-colors hover:text-foreground pointer-coarse:min-h-11 pointer-coarse:px-2"
          >
            <RefreshCw className={q.isFetching ? 'size-3 animate-spin' : 'size-3'} aria-hidden /> 刷新
          </button>
        </div>
      }
    >
      {q.isPending ? (
        <LoadingBlock size="sm" text="正在核对材料…" className="justify-start py-2" />
      ) : q.isError ? (
        <div className="text-small text-muted-foreground">
          材料齐备度读取失败：{errMessage(q.error, '请稍后重试')}
          <button
            type="button"
            className="ml-2 cursor-pointer underline pointer-coarse:min-h-11 pointer-coarse:px-2"
            onClick={() => void q.refetch()}
          >
            重试
          </button>
        </div>
      ) : (
        <>
          <div className="mb-2.5 flex flex-wrap items-center gap-2 text-small">
            <StatusBadge tone={q.data.ready ? 'green' : 'red'}>
              {q.data.ready ? '可递立案' : `缺 ${q.data.missing_count} 项`}
            </StatusBadge>
            <span className="text-meta text-muted-foreground tabular-nums">
              齐 {q.data.ok_count} / 需 {q.data.need_count}
              {q.data.stale_count > 0 ? ` · 待更新 ${q.data.stale_count}` : ''}
            </span>
            {q.data.profile_label && (
              <span className="rounded-tag border border-border-light bg-secondary px-1.5 py-px text-micro text-muted-foreground">
                {q.data.profile_label}规则
              </span>
            )}
          </div>
          <ul className="space-y-1.5">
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
                    <span className="text-meta text-muted-foreground">{s.reason}</span>
                  )}
                </li>
              )
            })}
          </ul>
          <p className="mt-2.5 border-t border-border-light pt-2 text-micro text-muted-foreground">
            基于已归案材料名称按案由规则快速匹配；需结合卷宗全文研判请点右上角「Agent 核查」。
          </p>
        </>
      )}
    </SectionCard>
  )
}
