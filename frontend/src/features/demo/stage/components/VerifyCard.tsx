import { ExternalLink, Loader2, ShieldCheck } from 'lucide-react'

import { StatusBadge } from '@/components/shared/StatusBadge'
import type { Tone } from '@/lib/tone'
import { cn } from '@/lib/utils'

import { DEMO_TARGETS } from '../../types'

/** 核验取回的法条原文（法名 / 条号 / 原文 / 来源链接） */
export interface VerifyArticle {
  law: string
  article: string
  text: string
  sourceUrl: string
  /** 判定结论（支持/矛盾/未提及…，来自 MCP 判定器） */
  verdict?: string
  /** MCP 调用轨迹：证明这次不是预置文本 */
  trace?: { name: string; detail?: string; ok?: boolean; ms?: number }[]
  elapsedMs?: number
}

/** 四态：未核验 / 检索中 / 已核验 / 离线降级（法源不可达，用预置原文） */
export type VerifyCardState =
  | { status: 'idle' }
  | { status: 'loading' }
  | { status: 'verified'; article: VerifyArticle }
  | { status: 'offline'; article: VerifyArticle }

const STATUS_TONE: Record<VerifyCardState['status'], { label: string; tone: Tone }> = {
  idle: { label: '未核验', tone: 'neutral' },
  loading: { label: '检索中', tone: 'blue' },
  verified: { label: '已核验', tone: 'green' },
  offline: { label: '离线样例', tone: 'yellow' },
}

/**
 * 「把依据取回来」的结果卡。
 *
 * 离线与已核验**分开显示**，不是同一种绿的两种说法：法源不可达时观众必须一眼
 * 看到「离线样例」，否则预置原文会被当成刚查到的真结果——这条链路的可信度
 * 全靠「不假装查到了」。
 */
export function VerifyCard({ state }: { state: VerifyCardState }) {
  const badge = STATUS_TONE[state.status]
  const article = state.status === 'verified' || state.status === 'offline' ? state.article : null
  return (
    <section
      data-demo={DEMO_TARGETS.verifyCard}
      className="rounded-[12px] border border-border bg-card px-3.5 py-3 shadow-sm"
    >
      <div className="flex items-center gap-2">
        <ShieldCheck
          className={cn(
            'size-3.5 flex-none',
            state.status === 'verified'
              ? 'text-status-green'
              : state.status === 'offline'
                ? 'text-status-yellow'
                : 'text-muted-foreground/60',
          )}
          aria-hidden
        />
        <span className="text-[12.5px] font-semibold">外国法核验</span>
        <StatusBadge tone={badge.tone} size="xs" className="ml-auto">
          {badge.label}
        </StatusBadge>
      </div>

      {state.status === 'idle' && (
        <p className="mt-2 text-[11.5px] leading-[1.55] text-muted-foreground">
          还没核验：点「外国法核验」去法源取原文，AI 不背法条。
        </p>
      )}

      {state.status === 'loading' && (
        <div className="mt-2 flex items-center gap-1.5 text-[11.5px] text-muted-foreground">
          <Loader2 className="size-3 animate-spin" aria-hidden />
          正在检索法源…
        </div>
      )}

      {state.status === 'offline' && (
        <p className="mt-2 rounded-[6px] bg-status-yellow-bg px-2 py-1 text-[10.5px] leading-[1.5] text-status-yellow">
          法源暂不可达：以下为预置原文，不是本次查询结果。
        </p>
      )}

      {article && (
        <div className="mt-2">
          <div className="flex items-baseline gap-1.5">
            <span className="text-[12px] font-semibold">{article.law}</span>
            <span className="text-[11.5px] text-muted-foreground tabular-nums">{article.article}</span>
          </div>
          <blockquote className="mt-1.5 rounded-[8px] border border-border-light bg-secondary/40 px-2.5 py-2 text-[11.5px] leading-[1.6] text-secondary-foreground">
            {article.text}
          </blockquote>
          {(article.verdict || article.trace?.length) && (
            <div className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-[10.5px] text-muted-foreground">
              {article.verdict && (
                <span className="rounded-[5px] bg-status-green-bg px-1.5 py-0.5 font-semibold text-status-green">
                  判定：{article.verdict}
                </span>
              )}
              {article.trace && article.trace.length > 0 && (
                <span title={article.trace.map((t) => `${t.name}${t.ms ? ` ${t.ms}ms` : ''}`).join(' → ')}>
                  MCP · asean_law_verify
                  {article.trace.length ? ` · ${article.trace.length} 步` : ''}
                  {article.elapsedMs ? ` · ${Math.round(article.elapsedMs)}ms` : ''}
                </span>
              )}
            </div>
          )}
          {article.sourceUrl && (
            <a
              href={article.sourceUrl}
              target="_blank"
              rel="noreferrer"
              title={article.sourceUrl}
              className="mt-1.5 inline-flex items-center gap-1 text-[10.5px] text-muted-foreground underline underline-offset-3 transition-colors hover:text-foreground"
            >
              查看来源
              <ExternalLink className="size-[11px]" aria-hidden />
            </a>
          )}
        </div>
      )}
    </section>
  )
}
