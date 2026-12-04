/**
 * 当事人 360 右栏：六类关联面。
 *
 * 项目 / 子项目 / 证件 / 财产线索四栏的数据来自父级已取好的 `relations` 与详情里的
 * `identity_docs`；历史单独按需拉（`GET /clients/{id}/history`），点开历史 tab 才发
 * 请求——大多数访问是来核对「这个人还挂着哪些案子」，不该先等一屏变更记录。
 * 对手方同理：它是另一把聚合端点（`CoPartiesPanel` 自己取数），点开那一档才发。
 */

import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router'

import { projectDetail } from '@/app/paths'
import { EmptyBlock, ErrorBlock, LoadingBlock } from '@/components/shared/AsyncState'
import { StatusBadge } from '@/components/shared/StatusBadge'
import { cn } from '@/lib/utils'

import { getPartyHistory } from '../api'
import {
  CASE_TYPE_LABEL,
  CONTRACT_STATUS_LABEL,
  LEGAL_STATUS_LABEL,
  PARTY_ROLE_LABEL,
  labelOf,
} from '../domain'
import { partyKeys } from '../hooks/use-party-detail'
import type {
  PartyDetail,
  PartyIdentityDoc,
  PartyRelationCase,
  PartyRelationContract,
  PartyRelations,
} from '../types'
import { PropertyCluesPanel } from './party-clues/PropertyCluesPanel'
import { IdentityDocsPanel } from './party-docs/IdentityDocsPanel'
import { ActivitySummary } from './party-relations/ActivitySummary'
import { CoPartiesPanel } from './party-relations/CoPartiesPanel'
import { HistoryList } from './party-relations/HistoryList'

type TabKey = 'projects' | 'co-parties' | 'docs' | 'clues' | 'history'

/**
 * 界面词表：项目 / 子项目。产品里**没有「合同」「案件」这两个词**——
 * 委托合同就是项目，挂在它下面的诉讼/非诉程序就是子项目。后端表名仍是
 * contract / case，翻译只发生在这里。
 *
 * 「对手方」紧跟项目：律师在这个页面上最先要答的三件事是「对家是谁 / 这单谁接的 /
 * 最近发生了什么」，对家比证件、线索更靠前。
 */
const TABS: Array<{ key: TabKey; label: string }> = [
  { key: 'projects', label: '项目' },
  { key: 'co-parties', label: '对手方' },
  { key: 'docs', label: '证件' },
  { key: 'clues', label: '财产线索' },
  { key: 'history', label: '变更历史' },
]

export function PartyRelationsTabs({
  partyId,
  party,
  relations,
  identityDocs,
  onRefresh,
}: {
  partyId: number
  /**
   * 详情本身：「变更历史」tab 顶部要用它组装「最近动态」摘要（建档/更新时间、最近证件）。
   * 360 页与右侧抽屉都已持有详情，直接传；不传就只渲染历史列表，不额外补请求。
   */
  party?: PartyDetail
  relations: PartyRelations
  identityDocs: PartyIdentityDoc[]
  /**
   * 证件 / 线索两个 tab 现在有写动作（上传、身份证合成、增删线索）：写成功后要重取详情
   * 与关联面，否则 tab 计数与到期徽章还是旧的。360 页与右侧抽屉都传 `refetch`。
   */
  onRefresh?: () => void
}) {
  const [active, setActive] = useState<TabKey>('projects')
  const history = useQuery({
    queryKey: partyKeys.history(partyId, 1),
    queryFn: ({ signal }) => getPartyHistory(partyId, 1, signal),
    enabled: active === 'history',
  })

  const counts: Record<TabKey, number | undefined> = {
    projects: relations.contracts.length,
    // 对手方是独立端点、这里没有它的数据：不给计数徽章，别为了一个数字把它提前拉回来
    'co-parties': undefined,
    docs: identityDocs.length,
    clues: relations.property_clues.length,
    history: history.data?.total,
  }

  return (
    <section className="min-w-0 overflow-hidden rounded-[12px] border border-border bg-card shadow-sm">
      <div
        role="tablist"
        aria-label="当事人关联信息"
        className="flex flex-wrap gap-x-1 border-b border-border px-2.5"
      >
        {TABS.map((tab) => {
          const selected = active === tab.key
          const count = counts[tab.key]
          return (
            <button
              key={tab.key}
              type="button"
              role="tab"
              aria-selected={selected}
              onClick={() => setActive(tab.key)}
              className={cn(
                '-mb-px inline-flex items-center gap-1.5 border-b-2 px-2.5 pt-2.5 pb-2 text-[12.5px] transition-colors',
                selected
                  ? 'border-foreground font-semibold text-foreground'
                  : 'border-transparent text-muted-foreground hover:text-foreground',
              )}
            >
              {tab.label}
              {count == null ? null : (
                <span
                  className={cn(
                    'rounded-[99px] border px-1.5 text-[10.5px] leading-[1.5] tabular-nums',
                    selected
                      ? 'border-border bg-secondary text-secondary-foreground'
                      : 'border-border-light bg-secondary/60 text-muted-foreground',
                  )}
                >
                  {count}
                </span>
              )}
            </button>
          )
        })}
      </div>

      {/* 不留 240px 的空框：列表本身就短，空态与真实行都自带 padding，
          固定 min-height 只会在「只有一条」时留一大片白 */}
      <div role="tabpanel" aria-label="关联信息内容" className="min-h-[120px]">
        {active === 'projects' ? (
          <ProjectsList contracts={relations.contracts} cases={relations.cases} />
        ) : null}
        {active === 'co-parties' ? <CoPartiesPanel partyId={partyId} /> : null}
        {active === 'docs' ? (
          <IdentityDocsPanel partyId={partyId} docs={identityDocs} onChanged={() => onRefresh?.()} />
        ) : null}
        {active === 'clues' ? <PropertyCluesPanel partyId={partyId} onChanged={onRefresh} /> : null}
        {active === 'history' ? (
          <>
            {party ? <ActivitySummary party={party} relations={relations} /> : null}
            {history.isPending ? (
              <LoadingBlock size="sm" text="正在加载变更历史…" />
            ) : history.error ? (
              <ErrorBlock error={history.error} onRetry={() => void history.refetch()} />
            ) : !history.data || history.data.items.length === 0 ? (
              <EmptyBlock className="py-10">还没有变更记录</EmptyBlock>
            ) : (
              <HistoryList items={history.data.items} total={history.data.total} />
            )}
          </>
        ) : null}
      </div>
    </section>
  )
}

/**
 * 项目栏：**项目在前，子项目缩进挂在各自项目下面**。
 *
 * 为什么不并排两个 tab：产品里「项目 / 子项目」是父子关系，不是并列的两个类别。
 * 分成两个 tab 的代价是律师要自己把「（20XX）浙某民初某某号」和它上面那个委托
 * 对上号，而且两个 tab 里常常一个满、一个空。
 */
function ProjectsList({
  contracts,
  cases,
}: {
  contracts: PartyRelationContract[]
  cases: PartyRelationCase[]
}) {
  if (contracts.length === 0 && cases.length === 0) {
    return <EmptyBlock className="py-10">这个当事人还没有关联项目</EmptyBlock>
  }

  const byContract = new Map<number, PartyRelationCase[]>()
  const orphans: PartyRelationCase[] = []
  const contractIds = new Set(contracts.map((c) => c.id))
  for (const item of cases) {
    if (item.contract_id != null && contractIds.has(item.contract_id)) {
      const bucket = byContract.get(item.contract_id) ?? []
      bucket.push(item)
      byContract.set(item.contract_id, bucket)
    } else {
      // 挂在案子、但没挂在该项目合同上：单独列，别把它们悄悄丢掉
      orphans.push(item)
    }
  }

  return (
    <div>
      <div className="flex flex-wrap items-baseline gap-x-2 px-4 pt-2.5 pb-1 text-[11.5px] text-muted-foreground tabular-nums">
        <span>{contracts.length} 个项目</span>
        <span>·</span>
        <span>{cases.length} 个子项目</span>
      </div>
      <ul className="divide-y divide-border-light">
        {contracts.map((item) => (
          <li key={`c-${item.id}`} className="px-4 py-2.5">
            <ContractRow item={item} />
            {(byContract.get(item.id) ?? []).length > 0 ? (
              <ul className="mt-1.5 flex flex-col gap-1 border-l border-border-light pl-3">
                {(byContract.get(item.id) ?? []).map((child) => (
                  <CaseRow key={`s-${child.id}`} item={child} />
                ))}
              </ul>
            ) : null}
          </li>
        ))}
      </ul>

      {orphans.length > 0 ? (
        <>
          <div className="border-t border-border-light px-4 pt-2.5 pb-1 text-[11.5px] text-muted-foreground">
            未挂在上述项目下的子项目
          </div>
          <ul className="divide-y divide-border-light">
            {orphans.map((item) => (
              <li key={`o-${item.id}`} className="px-4 py-2">
                <CaseRow item={item} />
              </li>
            ))}
          </ul>
        </>
      ) : null}
    </div>
  )
}

function ContractRow({ item }: { item: PartyRelationContract }) {
  return (
    <div className="flex items-start gap-3">
      <div className="min-w-0 flex-1">
        <Link
          to={projectDetail(item.id)}
          className="break-words border-b border-dashed border-muted-foreground/60 text-[13px] font-[550] text-foreground hover:border-foreground"
        >
          {item.name}
        </Link>
        <div className="mt-0.5 flex flex-wrap gap-x-2 text-[11.5px] text-muted-foreground">
          {item.role ? <span>{labelOf(PARTY_ROLE_LABEL, item.role)}</span> : null}
          {item.case_type ? <span>{labelOf(CASE_TYPE_LABEL, item.case_type)}</span> : null}
          {/* 主办律师：回答「这单谁接的」，没填就不占行 */}
          {item.manager_name ? <span>主办 {item.manager_name}</span> : null}
        </div>
      </div>
      {item.status ? (
        <StatusBadge tone="neutral">{labelOf(CONTRACT_STATUS_LABEL, item.status)}</StatusBadge>
      ) : null}
    </div>
  )
}

function CaseRow({ item }: { item: PartyRelationCase }) {
  return (
    <div className="flex items-start gap-2">
      <span aria-hidden className="mt-[3px] flex-none text-[11px] text-muted-foreground/60">
        └
      </span>
      <div className="min-w-0 flex-1">
        <div className="break-words text-[12.5px] text-secondary-foreground" title={item.name}>
          {item.name}
        </div>
        <div className="mt-0.5 flex flex-wrap gap-x-2 text-[11px] text-muted-foreground">
          {item.legal_status ? <span>{labelOf(LEGAL_STATUS_LABEL, item.legal_status)}</span> : null}
          {item.case_type ? <span>{labelOf(CASE_TYPE_LABEL, item.case_type)}</span> : null}
        </div>
      </div>
      {item.status ? <StatusBadge tone="neutral">{item.status}</StatusBadge> : null}
    </div>
  )
}
