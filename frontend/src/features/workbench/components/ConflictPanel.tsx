import { useState } from 'react'
import { Loader2 } from 'lucide-react'

import { cn } from '@/lib/utils'

import { humanizeConflictReason } from '../conflict-domain'

/**
 * 利冲预查的**展示层**：一个徽标 + 点开后的结论面板。
 *
 * 两处消费：新建项目对话框的当事人 chip（`new-project/PartyChips`）与项目编辑页的
 * 当事人行（`project-edit/PartiesSection`）。同一个结论在同一套口径上展示，所以放在
 * 两个子域之上，而不是让其中一个去 import 另一个。
 *
 * ═══ 为什么徽标和面板在同一个文件里 ═══
 * 「这个当事人有没有利冲」只有一个入口——当事人 chip 上的那一小块。徽标要能点开面板，
 * 面板又要显示同一份结果，拆成两个文件只会多一层 props 传递。对外只暴露两个组件。
 *
 * ═══ 五档 verdict（后端判定引擎的权威五档，这里只做展示）═══
 * - block   = 有在办冲突，不能接（红）
 * - approve = 命中已结案，需走审批（紫；设计系统里没有 orange 令牌，不另造色）
 * - review  = 撞单/同名，要人工核（黄）
 * - none    = 0 命中（绿）
 * - unknown = 没查成（灰 + 虚线）
 *
 * **unknown / 查询失败一律不许显示成绿色**：绿等于「没冲突」，而没查成时我们根本不知道有
 * 没有冲突。文案必须说「没查成」，并提示去 OA 手工核。
 *
 * 结论只对本次预查负责：正式结论在 OA 立项申请的利冲审批里，面板底部常驻这一句。
 */

export type ConflictVerdict = 'block' | 'approve' | 'review' | 'none' | 'unknown'

/** 一条命中。字段名与后端利冲检索的返回同形（role 已由后端判好归属）。 */
export interface ConflictHit {
  /** 命中主体是我们代理的一方（本所客户），还是案子里的他方 */
  role: '本所客户' | '案中他方'
  project_name: string
  project_no: string
  customer_name: string
  status: string
  status_open: boolean
  manager_name: string
  relation: string
  apptype: string
  card_no: string
}

/** 一次预查的结果，与后端 `POST /conflicts/check` 的返回同形。 */
export interface ConflictResultLike {
  verdict: ConflictVerdict
  advice: string
  total: number
  hits: ConflictHit[]
  /** verdict=unknown 时的原因（无 cookie / 超时 / OA 返回异常），null = 查成了 */
  degraded_reason: string | null
}

/** 单个当事人的查询态。idle 时不渲染徽标——没查过的东西不许显示成「无冲突」。 */
export interface ConflictLookup {
  loading: boolean
  result: ConflictResultLike | null
  /** 查询本身抛错（网络/后端），与 verdict=unknown 分开记，两者文案都要说「没查成」 */
  error: string | null
}

const BADGE: Record<ConflictVerdict, { label: string; className: string }> = {
  block: { label: '冲突', className: 'border-status-red/40 bg-status-red-bg text-status-red' },
  approve: { label: '需审批', className: 'border-status-purple/40 bg-status-purple-bg text-status-purple' },
  review: { label: '要核', className: 'border-status-yellow/40 bg-status-yellow-bg text-status-yellow' },
  none: { label: '无冲突', className: 'border-status-green/40 bg-status-green-bg text-status-green' },
  unknown: { label: '没查成', className: 'border-dashed border-border bg-card text-muted-foreground' },
}

const MUTED_BADGE = 'border-border bg-secondary text-muted-foreground'

const ADVICE_FALLBACK: Record<ConflictVerdict, string> = {
  block: '命中在办案件，先别立项，走 OA 利冲审批确认能不能接。',
  approve: '命中的是已结案案件，一般可接，但立项仍要过 OA 利冲审批。',
  review: '命中同名或关联记录，逐条核对后再决定接不接。',
  none: '没命中任何相关案件，可以接。',
  unknown: '这次没查成，不等于没冲突：先去 OA 利冲页手工核一遍再立项。',
}

/** 显示的条数：优先用后端给的 total，退回落在本地的命中条数 */
function hitCount(result: ConflictResultLike): number {
  return result.total > 0 ? result.total : result.hits.length
}

/** 徽标文案：命中时带条数（「冲突 2」），无冲突 / 没查成不带数 */
function badgeText(verdict: ConflictVerdict, count: number): string {
  const label = BADGE[verdict].label
  return verdict === 'none' || verdict === 'unknown' || count <= 0 ? label : `${label} ${count}`
}

/**
 * 当事人 chip 上的利冲徽标：点一下展开结论面板。
 *
 * `lookup` 为空（没查过）时不出徽标——不渲染「无冲突」，因为那会变成一句我们没核过的断言。
 */
export function ConflictBadge({
  name,
  lookup,
  onRetry,
}: {
  name: string
  lookup: ConflictLookup
  onRetry?: () => void
}) {
  const [open, setOpen] = useState(false)

  if (lookup.loading) {
    return (
      <span className={cn('inline-flex items-center gap-1 rounded-[5px] border px-1.5 py-[1px] text-[10.5px]', MUTED_BADGE)}>
        <Loader2 className="size-3 animate-spin" aria-hidden /> 查利冲…
      </span>
    )
  }

  if (lookup.error || !lookup.result) {
    // 失败态：文案只说「没查成」，绝不暗示「没冲突」
    return (
      // 用 div：里面要挂面板（block 子元素），span 装 div 是无效 HTML
      <div className="relative inline-flex">
        <button
          type="button"
          aria-expanded={open}
          onClick={() => setOpen((v) => !v)}
          className={cn('rounded-[5px] border px-1.5 py-[1px] text-[10.5px]', BADGE.unknown.className)}
        >
          没查成
        </button>
        {open && <ConflictPanel name={name} lookup={lookup} onRetry={onRetry} />}
      </div>
    )
  }

  const { verdict } = lookup.result
  return (
    <div className="relative inline-flex">
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
        className={cn('rounded-[5px] border px-1.5 py-[1px] text-[10.5px]', BADGE[verdict].className)}
      >
        {badgeText(verdict, hitCount(lookup.result))}
      </button>
      {open && <ConflictPanel name={name} lookup={lookup} onRetry={onRetry} />}
    </div>
  )
}

/**
 * 结论面板：一句话结论 + 命中列表 + 免责那一行。
 *
 * 命中列表按「本所客户 / 案中他方」着色：本所客户+在办 = 最危险（我方两边都代理），
 * 所以按后端判好的 role 上色，前端不重新推断。
 */
export function ConflictPanel({
  name,
  lookup,
  onRetry,
}: {
  name: string
  lookup: ConflictLookup
  onRetry?: () => void
}) {
  const result = lookup.result
  const verdict = result?.verdict ?? 'unknown'
  const advice = result?.advice?.trim() || ADVICE_FALLBACK[verdict]
  const reason = humanizeConflictReason(lookup.error ?? result?.degraded_reason)

  return (
    <div className="absolute top-[calc(100%+4px)] left-0 z-50 w-[400px] max-w-[80vw] rounded-[9px] border border-border bg-popover p-2.5 text-left shadow-md">
      <p className="text-[11.5px] font-[620] text-foreground">{name} · 利冲预查</p>
      <p className="mt-1 text-[11.5px] leading-[1.6] text-secondary-foreground">{advice}</p>
      {reason && <p className="mt-1 text-[11px] leading-[1.6] text-status-yellow">没查成：{reason}</p>}

      {result && result.hits.length > 0 && (
        <div className="mt-1.5 flex max-h-[220px] flex-col overflow-y-auto">
          {result.hits.map((hit, i) => (
            <div
              key={`${hit.project_no}-${hit.customer_name}-${i}`}
              className="flex flex-col gap-0.5 border-b border-border-light py-1 last:border-0"
            >
              <div className="flex items-baseline gap-1.5">
                <span
                  className={cn(
                    'flex-none rounded-[4px] px-1 text-[10px]',
                    hit.role === '本所客户'
                      ? 'bg-status-purple-bg text-status-purple'
                      : 'bg-secondary text-secondary-foreground',
                  )}
                >
                  {hit.role}
                </span>
                <span className="min-w-0 flex-1 truncate text-[11.5px] font-[560] text-foreground">
                  {hit.project_name || '（案件名为空）'}
                </span>
                {hit.project_no && (
                  <span className="flex-none text-[10.5px] text-muted-foreground">{hit.project_no}</span>
                )}
              </div>
              <div className="flex flex-wrap gap-x-2 text-[10.5px] text-muted-foreground">
                <span className={hit.status_open ? 'text-status-red' : undefined}>
                  {hit.status || '状态未知'}
                  {hit.status_open ? '（在办）' : ''}
                </span>
                {hit.manager_name && <span>负责人 {hit.manager_name}</span>}
                {hit.relation && <span>法律地位 {hit.relation}</span>}
              </div>
            </div>
          ))}
        </div>
      )}

      <div className="mt-1.5 flex items-center justify-between gap-2">
        <span className="text-[10.5px] leading-[1.5] text-muted-foreground/80">
          预查结果，正式结论以 OA 立项申请里的利冲审批为准
        </span>
        {onRetry && (lookup.error || verdict === 'unknown') && (
          <button
            type="button"
            className="flex-none text-[10.5px] underline underline-offset-2 hover:text-foreground"
            onClick={onRetry}
          >
            重查
          </button>
        )}
      </div>
    </div>
  )
}
