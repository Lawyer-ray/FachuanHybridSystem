/**
 * 当事人 360 右栏：五类关联面。
 *
 * 项目 / 子项目 / 证件 / 财产线索四栏的数据来自父级已取好的 `relations` 与详情里的
 * `identity_docs`；历史单独按需拉（`GET /clients/{id}/history`），点开历史 tab 才发
 * 请求——大多数访问是来核对「这个人还挂着哪些案子」，不该先等一屏变更记录。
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
  FIELD_LABEL,
  LEGAL_STATUS_LABEL,
  PARTY_ROLE_LABEL,
  labelOf,
} from '../domain'
import { partyKeys } from '../hooks/use-party-detail'
import type {
  PartyHistoryItem,
  PartyIdentityDoc,
  PartyRelationCase,
  PartyRelationContract,
  PartyRelationSimple,
  PartyRelations,
} from '../types'

type TabKey = 'projects' | 'docs' | 'clues' | 'history'

/**
 * 界面词表：项目 / 子项目。产品里**没有「合同」「案件」这两个词**——
 * 委托合同就是项目，挂在它下面的诉讼/非诉程序就是子项目。后端表名仍是
 * contract / case，翻译只发生在这里。
 */
const TABS: Array<{ key: TabKey; label: string }> = [
  { key: 'projects', label: '项目' },
  { key: 'docs', label: '证件' },
  { key: 'clues', label: '财产线索' },
  { key: 'history', label: '变更历史' },
]

const ACTION_LABEL: Record<PartyHistoryItem['action'], string> = {
  created: '建档',
  updated: '更新',
  archived: '停用',
  unarchived: '恢复',
  merged: '合并',
}

export function PartyRelationsTabs({
  partyId,
  relations,
  identityDocs,
}: {
  partyId: number
  relations: PartyRelations
  identityDocs: PartyIdentityDoc[]
}) {
  const [active, setActive] = useState<TabKey>('projects')
  const history = useQuery({
    queryKey: partyKeys.history(partyId, 1),
    queryFn: ({ signal }) => getPartyHistory(partyId, 1, signal),
    enabled: active === 'history',
  })

  const counts: Record<TabKey, number | undefined> = {
    projects: relations.contracts.length,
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
        {active === 'docs' ? <DocList items={identityDocs} /> : null}
        {active === 'clues' ? <ClueList items={relations.property_clues} /> : null}
        {active === 'history' ? (
          history.isPending ? (
            <LoadingBlock size="sm" text="正在加载变更历史…" />
          ) : history.error ? (
            <ErrorBlock error={history.error} onRetry={() => void history.refetch()} />
          ) : !history.data || history.data.items.length === 0 ? (
            <EmptyBlock className="py-10">还没有变更记录</EmptyBlock>
          ) : (
            <HistoryList items={history.data.items} total={history.data.total} />
          )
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

function DocList({ items }: { items: PartyIdentityDoc[] }) {
  if (items.length === 0) return <EmptyBlock className="py-10">还没有上传证件</EmptyBlock>
  return (
    <ul className="divide-y divide-border-light">
      {items.map((item) => (
        <li key={item.id} className="flex items-center gap-3 px-4 py-2.5">
          <div className="min-w-0 flex-1">
            <div className="text-[13px] font-[550] text-foreground">
              {item.doc_type_label || item.doc_type}
            </div>
            <div className="mt-0.5 text-[11.5px] text-muted-foreground">
              到期 {formatDate(item.expiry_date)}
            </div>
          </div>
          {item.file_path ? (
            <a
              href={item.file_path}
              target="_blank"
              rel="noreferrer"
              className="flex-none text-[11.5px] text-secondary-foreground underline underline-offset-2 hover:text-foreground"
            >
              查看
            </a>
          ) : null}
        </li>
      ))}
    </ul>
  )
}

function ClueList({ items }: { items: PartyRelationSimple[] }) {
  if (items.length === 0) return <EmptyBlock className="py-10">还没有财产线索</EmptyBlock>
  return (
    <ul className="divide-y divide-border-light">
      {items.map((item) => (
        <li key={item.id} className="px-4 py-2.5 text-[13px] text-foreground">
          {item.name}
        </li>
      ))}
    </ul>
  )
}

function HistoryList({ items, total }: { items: PartyHistoryItem[]; total: number }) {
  return (
    <>
      <ul className="divide-y divide-border-light">
        {items.map((item, index) => (
          <li key={`${item.at}-${item.field ?? item.action}-${index}`} className="px-4 py-2.5">
            <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
              <span className="text-[11.5px] text-muted-foreground tabular-nums">
                {formatWhen(item.at)}
              </span>
              <span className="text-[11.5px] text-muted-foreground">{item.user || '系统'}</span>
              <span className="text-[12.5px] font-[550] text-foreground">{fieldName(item)}</span>
            </div>
            {item.old_value == null && item.new_value == null ? null : (
              <div className="mt-1 flex flex-wrap items-center gap-1.5 text-[12px]">
                {item.old_value == null ? null : (
                  <del className="rounded-[4px] bg-status-red-bg px-1 py-[1px] text-status-red line-through decoration-status-red/50">
                    {item.old_value || '（空）'}
                  </del>
                )}
                {item.old_value == null || item.new_value == null ? null : (
                  <span className="text-muted-foreground">→</span>
                )}
                {item.new_value == null ? null : (
                  <ins className="rounded-[4px] bg-status-green-bg px-1 py-[1px] text-status-green no-underline">
                    {item.new_value || '（空）'}
                  </ins>
                )}
              </div>
            )}
          </li>
        ))}
      </ul>
      {total > items.length ? (
        <p className="border-t border-border-light px-4 py-2 text-[11px] text-muted-foreground">
          仅显示最近 {items.length} 条，共 {total} 条
        </p>
      ) : null}
    </>
  )
}

/** 字段中文名：优先查 `FIELD_LABEL`（与列表/提示共用同一份），后端 label 兜底 */
function fieldName(item: PartyHistoryItem): string {
  if (item.field) return FIELD_LABEL[item.field] ?? item.field_label ?? item.field
  return ACTION_LABEL[item.action]
}

/** 到期日只显示日期：后端给的是 `YYYY-MM-DD`，不要用 Date 做时区换算 */
function formatDate(raw: string | null): string {
  if (!raw) return '未登记'
  const day = raw.slice(0, 10)
  return /^\d{4}-\d{2}-\d{2}$/.test(day) ? day : raw
}

function formatWhen(raw: string): string {
  const date = new Date(raw)
  if (Number.isNaN(date.getTime())) return raw || '—'
  return date.toLocaleString('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  })
}
