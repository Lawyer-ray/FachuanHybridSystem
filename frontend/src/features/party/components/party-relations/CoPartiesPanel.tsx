/**
 * 「对手方」面板：这个人在项目里当过谁的对面。
 *
 * 律师打开当事人 360 时最先要答的是「对家是谁」——此前只能一个项目一个项目点进去看。
 * 后端 `/clients/{id}/co-parties` 把对方当事人连同同案次数、最近项目一起聚合回来，
 * 前端原序渲染（后端已按同案次数降序、最近时间降序排好），不再排第二次。
 *
 * 自己取数、自己判三态：父级的 `relations` 是「详情 + 关联」同一批取回的大包，
 * 对手方是另一把聚合端点，塞进去会让 360 首屏多等一个多数访问用不上的请求；
 * 点开这个 tab 才发。
 */

import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router'

import { projectDetail } from '@/app/paths'
import { EmptyBlock, ErrorBlock, LoadingBlock } from '@/components/shared/AsyncState'
import { StatusBadge } from '@/components/shared/StatusBadge'
import { friendlyTime } from '@/lib/format'

import { listCoParties } from '../../api'
import { CLIENT_TYPE_LABEL, SIDE_LABEL } from '../../domain'
import type { CoParty } from '../../types'
import { PartyLink } from '../PartyLink'

/** 与当事人域其它 query 同前缀 `party`，将来按前缀批量失效只需写一次 */
const coPartiesKey = (partyId: number) => ['party', 'co-parties', partyId] as const

export function CoPartiesPanel({ partyId }: { partyId: number }) {
  const coParties = useQuery({
    queryKey: coPartiesKey(partyId),
    queryFn: ({ signal }) => listCoParties(partyId, signal),
  })
  const rows = coParties.data?.items ?? []

  if (coParties.isPending) return <LoadingBlock size="sm" text="正在加载对手方…" />
  if (coParties.error) {
    return <ErrorBlock error={coParties.error} onRetry={() => void coParties.refetch()} />
  }
  if (rows.length === 0) {
    return <EmptyBlock className="py-10">还没有对手方（这个人还没在项目里当过对方当事人）</EmptyBlock>
  }

  return (
    <div>
      <div className="px-4 pt-2.5 pb-1 text-[11.5px] text-muted-foreground tabular-nums">
        {rows.length} 个对手方
      </div>
      <ul className="divide-y divide-border-light">
        {rows.map((item) => (
          <li key={item.id} className="px-4 py-2.5">
            <CoPartyRow item={item} />
          </li>
        ))}
      </ul>
    </div>
  )
}

/** 行结构对齐 `PartyRelationsTabs` 的 `ContractRow`：姓名 + 副行；对手方没有状态，右侧不挂徽章 */
function CoPartyRow({ item }: { item: CoParty }) {
  return (
    <div className="min-w-0">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <PartyLink id={item.id} name={item.name} className="max-w-full break-words" />
        <StatusBadge tone="neutral" size="xs">
          {typeLabelOf(item)}
        </StatusBadge>
        {/* 阵营不做语义色（与当事人列表同口径）；但「我方」出现在对手方里是最该被看见的一行 */}
        <StatusBadge
          tone="neutral"
          size="xs"
          title={item.is_our_client ? '这个对手方也是我方客户，接案前先过利冲' : undefined}
        >
          {SIDE_LABEL[item.is_our_client ? 'ours' : 'theirs']}
        </StatusBadge>
      </div>
      <div className="mt-0.5 flex flex-wrap items-baseline gap-x-2 text-[11.5px] text-muted-foreground">
        <span className="tabular-nums">同案 {item.shared_contract_count} 次</span>
        {item.last_contract_name ? (
          <span className="inline-flex min-w-0 items-baseline gap-1">
            <span className="flex-none">· 最近</span>
            {item.last_contract_id == null ? (
              <span className="break-words">{item.last_contract_name}</span>
            ) : (
              <Link
                to={projectDetail(item.last_contract_id)}
                className="break-words border-b border-dashed border-muted-foreground/60 hover:border-foreground"
              >
                {item.last_contract_name}
              </Link>
            )}
          </span>
        ) : null}
        {item.last_at ? (
          <span className="tabular-nums">
            {friendlyTime(item.last_at, { else: 'md', fallback: item.last_at })}
          </span>
        ) : null}
      </div>
    </div>
  )
}

/** 后端回了中文名就直用；缺了按类型码查本地词表，再缺原样显示，不吞成空白 */
function typeLabelOf(item: CoParty): string {
  return item.client_type_label || CLIENT_TYPE_LABEL[item.client_type] || item.client_type
}
