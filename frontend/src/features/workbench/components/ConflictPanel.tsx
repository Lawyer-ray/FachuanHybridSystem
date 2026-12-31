import { Loader2, ShieldCheck, X } from 'lucide-react'

import { StatusBadge } from '@/components/shared/StatusBadge'
import { cn } from '@/lib/utils'

import { humanizeConflictReason } from '../conflict-domain'

/**
 * 利冲预查的**展示层**：一枚徽标 + 一个右侧详情栏。
 *
 * 两处消费：新建项目对话框的当事人 chip（`new-project/PartyChips`，详情进对话框右栏）与
 * 项目编辑页的当事人行（`project-edit/PartiesSection`，详情挂右侧栏）。同一个结论在同一套
 * 口径上展示，所以放在两个子域之上，而不是让其中一个去 import 另一个。
 *
 * ═══ 为什么详情不再是「chip 上的浮窗」═══
 * 浮窗盖住的就是它旁边那张表单（实测：浮窗一开，被问的当事人 chip 和项目名同时被挡住），
 * 而且 chip 在弹窗里、浮窗是绝对定位——弹窗一滚就跟着飘。现在改成**右侧详情栏**（与
 * 「OA 扫码登录」同一套：对话框就地开右列、项目编辑页贴视口右侧）：点开谁，右栏就说谁，
 * 表单一个字都不挡。
 *
 * ═══ 徽标只负责「有没有事」，详情负责「凭什么」═══
 * 徽标上只有两三个字（冲突 / 需审批 / 要核 / 无冲突 / 没查成），点开才是结论 + 命中列表。
 * 命中里除了案件名，还必须并排写出**判决依据**：`role`（本所客户 / 案中他方）是判定结论，
 * `party_type`（OA 对该主体的标注，如「客户名称」「对方当事人」）是结论的依据原文。
 * 少了依据那一列，律师看到「案中他方」只会问「明明是我们的案子怎么成了他方」。
 *
 * ═══ 五档 verdict（后端判定引擎的权威五档，这里只做展示）═══
 * - block   = 有在办冲突，不能接（红）
 * - approve = 命中对立面的已结案案件，需走审批（紫；设计系统里没有 orange 令牌，不另造色）
 * - review  = 撞单 / 老客户 / 同名，要人工核（黄）
 * - none    = 0 命中（绿）
 * - unknown = 没查成（灰 + 虚线）
 *
 * **unknown / 查询失败一律不许显示成绿色**：绿等于「没冲突」，而没查成时我们根本不知道有
 * 没有冲突。文案必须说「没查成」，并提示去 OA 手工核。
 *
 * 结论只对本次预查负责：正式结论在 OA 立项申请的利冲审批里，详情栏底部常驻这一句。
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
  /**
   * OA 对该主体在那件案子里的标注（`sct_typename`）：`客户名称` / `委托方` / `对方当事人`。
   * 是 `role` 的判决依据原文，直接上屏给律师看「凭什么」。老后端没有这个字段时不显示。
   */
  party_type?: string
  /**
   * 那件案子的负责人就是查利冲的人本人。上屏成「负责人 X（你负责）」：同侧在办命中
   * 为什么是绿的（自己的案子）还是黄的（别人的案子），全靠这一行说清楚。
   */
  manager_is_me?: boolean
  /**
   * 那件案子的负责人是查看者同律师团队成员（业务团队不参与）。上屏成「（同团队）」。
   * 老后端没有这个字段时按「不是同团队」理解。
   */
  manager_is_teammate?: boolean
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
  block: { label: '冲突', className: 'border-status-red/40 bg-status-red-bg text-status-red-fg' },
  approve: { label: '需审批', className: 'border-status-purple/40 bg-status-purple-bg text-status-purple' },
  review: { label: '要核', className: 'border-status-yellow/40 bg-status-yellow-bg text-status-yellow-fg' },
  none: { label: '无冲突', className: 'border-status-green/40 bg-status-green-bg text-status-green-fg' },
  unknown: { label: '没查成', className: 'border-dashed border-border bg-card text-muted-foreground' },
}

const MUTED_BADGE = 'border-border bg-secondary text-muted-foreground'

const ADVICE_FALLBACK: Record<ConflictVerdict, string> = {
  block: '命中在办案件，先别立项，走 OA 利冲审批确认能不能接。',
  approve: '命中的是对立面的已结案案件，一般可接，但立项仍要过 OA 利冲审批。',
  review: '命中的是本所已经代理过的同一方或同名主体，多半是撞单（同一件事已在本所立过项）：确认是不是同一主体、要不要重复立项。',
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
 * 结论文案 + 降级原因。两件事必须一起算，因为后端两种降级会给出**重叠**的两句：
 * - 服务层降级：`advice` = 「利冲没查成（原因见 degraded_reason）…」；
 * - API 层降级：`advice` = 「没查成：<原因原文>。这不等于…”——原因已经被拼进 advice 了。
 * 直接把 `degraded_reason` 再印一行，界面上就是同一句话出现两次（且带 `JTN_OA_COOKIE_MISSING:`
 * 这种排障码）。所以：advice 里已经含着原因时，把人话换进去、不再另起一行。
 */
function describeAdvice(verdict: ConflictVerdict, result: ConflictResultLike | null, error: string | null) {
  const rawReason = (error ?? result?.degraded_reason ?? '').trim()
  const reason = humanizeConflictReason(rawReason)
  const given = result?.advice?.trim() || ADVICE_FALLBACK[verdict]
  const advice = rawReason && given.includes(rawReason) ? given.replace(rawReason, reason) : given
  return { advice, reason, showReason: reason !== '' && !advice.includes(reason) }
}

/** 本次查询的档位（没结果就是 unknown）与文案，徽标与右栏共用一份 */
function describe(lookup: ConflictLookup) {
  const verdict: ConflictVerdict = lookup.result?.verdict ?? 'unknown'
  return {
    verdict,
    text: lookup.result ? badgeText(verdict, hitCount(lookup.result)) : BADGE.unknown.label,
  }
}

/**
 * 当事人 chip 上的利冲徽标：点一下把详情开在右侧栏里（`active` 表示右边现在说的是它）。
 *
 * `lookup` 为空（没查过）时不出徽标——不渲染「无冲突」，因为那会变成一句我们没核过的断言。
 */
export function ConflictBadge({
  name,
  lookup,
  active = false,
  onToggle,
}: {
  name: string
  lookup: ConflictLookup
  /** 详情栏当前是否在看这个当事人 */
  active?: boolean
  /** 点开 / 收起详情。没接就是纯展示的徽标（比如只读页面） */
  onToggle?: () => void
}) {
  if (lookup.loading) {
    return (
      <span
        className={cn('inline-flex items-center gap-1 rounded-tag border px-1.5 py-[1px] text-micro', MUTED_BADGE)}
      >
        <Loader2 className="size-3 animate-spin" aria-hidden /> 查利冲…
      </span>
    )
  }

  const { verdict, text } = describe(lookup)
  const className = cn(
    'rounded-tag border px-1.5 py-[1px] text-micro transition-colors',
    // 失败态与 unknown 都走灰色虚线：没查成 ≠ 没冲突，配色上就不许给它「安全」的绿
    lookup.error ? BADGE.unknown.className : BADGE[verdict].className,
    active && 'ring-1 ring-ring/50',
  )

  if (!onToggle) {
    return <span className={className}>{text}</span>
  }

  return (
    <button
      type="button"
      aria-expanded={active}
      // 可访问名就是可见文案（「冲突 2」）：别再叠 aria-label，那会把徽标上的条数从
      // 读屏与测试里抹掉。当事人在 title 里给，不影响可访问名。
      title={`${name}：${text}（点一下在右侧展开详情）`}
      onClick={onToggle}
      className={className}
    >
      {text}
    </button>
  )
}

/**
 * 右侧利冲详情栏：当事人名 + 档位 + 结论 + 命中列表 + 免责那一行。
 *
 * 只排内容与滚动，**不负责定位**：对话框里它是右栏的一列，项目编辑页由调用方挂到视口
 * 右侧（见 `project-edit/PartiesSection`）。定位写进这里，两处就必然有一处是错的。
 */
export function ConflictSidePanel({
  name,
  lookup,
  onRetry,
  onClose,
  className,
}: {
  name: string
  lookup: ConflictLookup
  onRetry?: () => void
  onClose?: () => void
  className?: string
}) {
  const result = lookup.result
  const loading = lookup.loading
  const { verdict, text } = describe(lookup)
  const { advice, reason, showReason } = describeAdvice(verdict, result, lookup.error)

  return (
    <aside
      // 右栏是「就地展开的一列」：容器撑满高度时内容自己滚，不把下面的表单顶下去
      className={cn(
        'flex min-h-0 flex-col overflow-hidden rounded-panel border border-border bg-card text-left shadow-sm',
        className,
      )}
    >
      <header className="flex flex-none items-center gap-2 border-b border-border-light px-3 py-2">
        <span className="min-w-0 flex-1 truncate text-small font-[620] text-foreground" title={name}>
          {name}
        </span>
        {/* 查询中不是「没查成」：徽标给中性色，不与 spinner 同屏说失败 */}
        <span
          className={cn(
            'flex-none rounded-tag border px-1.5 py-[1px] text-micro',
            loading ? MUTED_BADGE : BADGE[verdict].className,
          )}
        >
          {loading ? '正在查…' : text}
        </span>
        {onClose && (
          <button
            type="button"
            onClick={onClose}
            aria-label="关闭利冲详情"
            title="关闭"
            className="flex-none rounded-tag p-[1px] text-muted-foreground hover:bg-secondary-foreground/10 hover:text-foreground"
          >
            <X className="size-3.5" />
          </button>
        )}
      </header>

      <div className="flex min-h-0 flex-1 flex-col gap-2 px-3 py-2.5">
        {loading ? (
          <p className="flex flex-none items-center gap-1.5 text-meta text-muted-foreground">
            <Loader2 className="size-3 animate-spin" aria-hidden /> 正在查…
          </p>
        ) : (
          <>
            <p className="flex-none text-meta leading-[1.65] text-secondary-foreground">{advice}</p>
            {showReason && (
              <p className="flex-none text-meta leading-[1.65] text-status-yellow-fg">没查成：{reason}</p>
            )}
          </>
        )}

        {!loading && result && result.hits.length > 0 && (
          <>
            <div className="flex flex-none items-center justify-between text-micro text-muted-foreground">
              <span>共 {hitCount(result)} 条命中</span>
            </div>
            {/* 唯一滚动源：卡片列表自己滚，结论 / 统计 / 底部提示固定，不出现外层双滚动条 */}
            <div
              data-testid="conflict-hit-list"
              className="flex min-h-0 flex-1 flex-col gap-2 overflow-y-auto overscroll-contain pr-0.5"
            >
              {result.hits.map((hit, i) => (
                <ConflictHitRow key={`${hit.project_no}-${hit.customer_name}-${i}`} hit={hit} />
              ))}
            </div>
            {/* 两个身份标签反复出现在这个栏里，就地给一行解释：不带这句，「案中他方」在律师眼里
                就是「是我们自己的案子却被判成对方」，而这恰恰是判定依据最该被看懂的地方。 */}
            <p className="flex-none text-micro leading-[1.55] text-muted-foreground">
              「本所客户」= 那件案子里我们代理的就是这个人；「案中他方」= 我们代理的是别人。
            </p>
          </>
        )}

        {!loading && result && result.hits.length === 0 && verdict === 'none' && !lookup.error && (
          <div
            role="status"
            className="flex flex-none items-center gap-2 rounded-card border border-dashed border-border bg-secondary/40 px-3 py-2.5"
          >
            <ShieldCheck className="size-4 flex-none text-status-green-fg" aria-hidden />
            <span className="text-small font-medium text-secondary-foreground">无利冲命中</span>
          </div>
        )}
      </div>

      <footer className="flex flex-none items-center justify-between gap-2 border-t border-border-light px-3 py-1.5">
        <span className="text-micro leading-[1.5] text-muted-foreground">
          预查结果，正式结论以 OA 立项申请里的利冲审批为准
        </span>
        {onRetry && !loading && (lookup.error || verdict === 'unknown') && (
          <button
            type="button"
            className="flex-none text-micro underline underline-offset-2 hover:text-foreground"
            onClick={onRetry}
          >
            重查
          </button>
        )}
      </footer>
    </aside>
  )
}

/**
 * 一条命中。身份标签按后端判好的 `role` 上色（本所客户+在办 = 我方两边都代理，最危险），
 * 前端不重新推断；`party_type` 是 OA 的原始标注，与结论并排，方便当场核对。
 */
function ConflictHitRow({ hit }: { hit: ConflictHit }) {
  const caseSide = hit.party_type?.trim() || hit.relation?.trim() || ''
  const title = hit.project_name || '（案件名为空）'
  return (
    <div className="flex flex-none flex-col gap-1 rounded-card border border-border-light bg-card px-2.5 py-2">
      <div className="flex items-start gap-2">
        <span
          className="min-w-0 flex-1 line-clamp-2 text-body font-medium leading-snug text-foreground"
          title={title}
        >
          {title}
        </span>
        <StatusBadge tone={hit.status_open ? 'red' : 'neutral'} size="xs" className="mt-0.5">
          {hit.status || '状态未知'}
        </StatusBadge>
      </div>
      <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-meta text-muted-foreground">
        <span
          className={cn(
            'flex-none rounded-tag px-1 text-micro leading-[1.5]',
            hit.role === '本所客户'
              ? 'bg-status-purple-bg text-status-purple'
              : 'bg-secondary text-secondary-foreground',
          )}
        >
          {hit.role}
        </span>
        {hit.project_no && <span className="tabular-nums">{hit.project_no}</span>}
        {caseSide && <span>本案地位 {caseSide}</span>}
      </div>
      {(hit.customer_name || hit.manager_name) && (
        <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-meta text-muted-foreground">
          {hit.customer_name && <span>OA 客户 {hit.customer_name}</span>}
          {hit.manager_name && (
            <span>
              负责人 {hit.manager_name}
              {hit.manager_is_me ? '（你负责）' : hit.manager_is_teammate ? '（同团队）' : ''}
            </span>
          )}
        </div>
      )}
    </div>
  )
}
