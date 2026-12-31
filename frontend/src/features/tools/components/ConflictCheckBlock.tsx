/**
 * 小工具页 · 利冲检查块。
 *
 * 复用当事人域真实 hook `usePartyConflict`（`POST /api/v1/contracts/conflicts/check`，
 * 请求 `{names:[name], side}`；后端把「没查成」包成 200 + verdict:unknown，hook 统一
 * 收口成 `needs_oa_login`）。界面按 verdict / hits / degraded 展示，登录态失效时就地
 * 渲染共享的 `OaLoginPanel`，扫码成功后自动重查上一次的名称与立场。
 */

import { useState } from 'react'
import { Scale } from 'lucide-react'

import { OaLoginPanel } from '@/components/shared/OaLoginPanel'
import { StatusBadge } from '@/components/shared/StatusBadge'
import { Button } from '@/components/ui/button'
import {
  CONFLICT_VERDICT,
  usePartyConflict,
  type ConflictSide,
  type PartyConflictResult,
} from '@/features/party'
import { PANEL } from '../ui'

const SIDE_OPTIONS: ReadonlyArray<{ value: ConflictSide; label: string }> = [
  { value: 'PRINCIPAL', label: '我方（委托人）' },
  { value: 'OPPOSING', label: '对方（对方代理人）' },
]

function ConflictResultView({
  result,
  onLoggedIn,
}: {
  result: PartyConflictResult
  onLoggedIn: () => void
}) {
  const view = CONFLICT_VERDICT[result.verdict]
  const countText =
    result.total > 0
      ? `命中 ${result.total} 条`
      : result.verdict === 'unknown'
        ? '本次没有结论'
        : '没有命中记录'

  return (
    <div className="flex flex-col gap-3">
      <section className="rounded-card border border-border bg-secondary/30 px-3 py-2.5">
        <div className="flex flex-wrap items-center gap-2">
          <StatusBadge tone={view.tone}>{view.label}</StatusBadge>
          <span className="text-meta text-muted-foreground">{countText}</span>
        </div>
        <p className="mt-1.5 text-small leading-[1.7] text-secondary-foreground">
          {result.advice || view.advice}
        </p>
      </section>

      {result.needs_oa_login ? <OaLoginPanel open onSuccess={onLoggedIn} /> : null}

      {result.degraded_reason && !result.needs_oa_login ? (
        <p className="rounded-card border border-status-yellow/40 bg-status-yellow-bg px-3 py-2 text-small leading-relaxed text-secondary-foreground">
          {result.degraded_reason}
        </p>
      ) : null}

      {result.hits.length > 0 ? (
        <section>
          <div className="mb-1.5 flex items-baseline gap-2 text-meta text-muted-foreground">
            <span>OA 命中记录</span>
            <span aria-hidden>·</span>
            <span className="tabular-nums">{result.hits.length} 条</span>
          </div>
          <ul className="divide-y divide-border-light overflow-hidden rounded-card border border-border">
            {result.hits.map((hit, index) => (
              <li key={`${hit.project_no}-${index}`} className="px-3 py-2">
                <div className="flex flex-wrap items-baseline gap-x-2">
                  <span className="text-small font-[550] text-foreground">
                    {hit.project_name || '（项目名为空）'}
                  </span>
                  {hit.project_no ? (
                    <span className="text-micro text-muted-foreground tabular-nums">{hit.project_no}</span>
                  ) : null}
                  {hit.status ? (
                    <StatusBadge tone={hit.status_open ? 'red' : 'neutral'}>{hit.status}</StatusBadge>
                  ) : null}
                </div>
                <div className="mt-1 flex flex-wrap gap-x-2.5 text-meta text-muted-foreground">
                  {hit.role ? <span>{hit.role}</span> : null}
                  {hit.manager_name ? (
                    <span>
                      负责人 {hit.manager_name}
                      {hit.manager_is_me ? '（你负责）' : hit.manager_is_teammate ? '（同团队）' : ''}
                    </span>
                  ) : null}
                  {hit.relation ? <span>法律地位 {hit.relation}</span> : null}
                  {hit.customer_name ? <span>客户 {hit.customer_name}</span> : null}
                </div>
              </li>
            ))}
          </ul>
        </section>
      ) : null}
    </div>
  )
}

export function ConflictCheckBlock() {
  const { loading, result, check } = usePartyConflict()
  const [name, setName] = useState('')
  const [side, setSide] = useState<ConflictSide>('PRINCIPAL')
  /** 上次提交的名称 / 立场：OA 扫码登录成功后按同一组参数自动重查 */
  const [lastQuery, setLastQuery] = useState<{ name: string; side: ConflictSide } | null>(null)

  const submit = (input?: { name: string; side: ConflictSide }) => {
    const nextName = (input?.name ?? name).trim()
    const nextSide = input?.side ?? side
    if (!nextName || loading) return
    setLastQuery({ name: nextName, side: nextSide })
    void check({ name: nextName, side: nextSide })
  }

  return (
    <section className={`${PANEL} overflow-hidden`} aria-label="利冲检查">
      <div className="flex items-center gap-2 px-4 pt-[15px] pb-1">
        <Scale className="size-3.5 flex-none text-muted-foreground" aria-hidden />
        <b className="text-body font-semibold">利冲检查</b>
        <span className="min-w-0 truncate text-meta text-muted-foreground">查 OA 历史项目</span>
      </div>

      <div className="flex flex-col gap-3 px-4 pt-2 pb-4">
        <form
          className="flex flex-wrap items-center gap-2"
          onSubmit={(e) => {
            e.preventDefault()
            submit()
          }}
        >
          <input
            type="text"
            aria-label="当事人名称"
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="输入当事人名称"
            className="h-8 min-w-[180px] flex-1 rounded-card border border-input bg-background px-2.5 text-small text-foreground outline-none placeholder:text-muted-foreground focus-visible:border-ring focus-visible:ring-ring/50 focus-visible:ring-[3px]"
          />
          <select
            aria-label="立场"
            value={side}
            onChange={(e) => setSide(e.target.value as ConflictSide)}
            className="h-8 flex-none rounded-card border border-input bg-background px-2 text-small text-foreground outline-none focus-visible:border-ring"
          >
            {SIDE_OPTIONS.map((o) => (
              <option key={o.value} value={o.value}>
                {o.label}
              </option>
            ))}
          </select>
          <Button type="submit" size="sm" disabled={loading || name.trim() === ''}>
            {loading ? '检查中…' : '检查利冲'}
          </Button>
        </form>
        <p className="text-meta leading-[1.6] text-muted-foreground">
          预查仅供参考，正式结论以 OA 利冲审批为准；「没查成」会明确标为无法判定，不等于无冲突。
        </p>

        {result ? (
          <ConflictResultView
            result={result}
            onLoggedIn={() => {
              if (lastQuery) submit(lastQuery)
            }}
          />
        ) : null}
      </div>
    </section>
  )
}
