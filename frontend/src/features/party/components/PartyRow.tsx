/**
 * 当事人库的一行：勾选框 + 姓名（`PartyLink`）+ 阵营 + 类型 + 脱敏手机号 +
 * 在办数 + 证件状态 + 更新时间。
 *
 * 证件档案本身不在这里——列表接口刻意不下发（避免 N+1），要看得点进 360。
 *
 * 行容器类抽成 `PARTY_ROW_SHELL`：后续要做首屏骨架屏时，骨架行必须与真行用
 * **同一串**类（工作台的 `DEAL_ROW_SHELL` / `DealRowSkeleton` 就是这么配对的），
 * 差 1px 内边距，数据到位时整页就会跳。本页暂未上骨架，原因见 PartyListPage。
 */

import { memo } from 'react'

import { StatusBadge } from '@/components/shared/StatusBadge'
import { friendlyTime } from '@/lib/format'
import type { Tone } from '@/lib/tone'

import { CLIENT_TYPE_LABEL, DOC_STATUS, SIDE_LABEL, maskPhone } from '../domain'
import type { PartyListItem } from '../types'
import { PartyLink } from './PartyLink'

/** 行结构类：分隔线 + 悬停底色。只放结构，勾选态底色留在 PartyRow 自己身上 */
export const PARTY_ROW_SHELL =
  'border-b border-border-light transition-colors last:border-b-0 hover:bg-secondary/40'

/** `DOC_STATUS.tone` 是本域的语义档（ok/warn/mute），落到徽章色档在组件层翻译 */
const DOC_TONE: Record<'ok' | 'warn' | 'mute', Tone> = {
  ok: 'green',
  warn: 'yellow',
  mute: 'neutral',
}

export interface PartyRowProps {
  party: PartyListItem
  selected: boolean
  onToggle: (id: number) => void
}

/** memo：翻页/勾选一行时不必把整表 20 行全部 reconcile（回调在页面层已稳定） */
export const PartyRow = memo(function PartyRow({ party, selected, onToggle }: PartyRowProps) {
  const doc = DOC_STATUS[party.identity_doc_status]
  return (
    <tr
      data-party-id={party.id}
      className={PARTY_ROW_SHELL + (selected ? ' bg-secondary/60' : '')}
    >
      <td className="py-2.5 pl-4 align-middle">
        <input
          type="checkbox"
          checked={selected}
          onChange={() => onToggle(party.id)}
          aria-label={`选择 ${party.name}`}
          className="h-3 w-3 cursor-pointer accent-foreground"
        />
      </td>

      <td className="py-2.5 pr-3 align-middle">
        <div className="flex items-center gap-2 overflow-hidden">
          <PartyLink id={party.id} name={party.name} className="max-w-full" />
          {party.duplicate_group ? (
            <StatusBadge tone="yellow" size="xs" title={`重复分组：${party.duplicate_group}`}>
              重复候选
            </StatusBadge>
          ) : null}
          {party.archived_at ? (
            <StatusBadge
              tone="neutral"
              size="xs"
              title={`归档于 ${friendlyTime(party.archived_at, { else: 'md', fallback: party.archived_at })}`}
            >
              已归档
            </StatusBadge>
          ) : null}
        </div>
      </td>

      <td className="px-2 py-2.5 align-middle">
        {/* 阵营用中性药丸而不是语义色：全页只有「证件状态」带颜色，颜色才不贬值 */}
        <span
          className={
            'inline-flex items-center rounded-[5px] border px-[5px] text-[10px] leading-[1.6] font-[550] whitespace-nowrap ' +
            (party.is_our_client
              ? 'border-border bg-secondary text-secondary-foreground'
              : 'border-border-light bg-card text-muted-foreground')
          }
        >
          {SIDE_LABEL[party.is_our_client ? 'ours' : 'theirs']}
        </span>
      </td>

      <td className="px-2 py-2.5 align-middle text-[11.5px] text-muted-foreground">
        {CLIENT_TYPE_LABEL[party.client_type]}
      </td>

      <td className="px-2 py-2.5 align-middle text-[11.5px] text-muted-foreground tabular-nums">
        {maskPhone(party.phone)}
      </td>

      <td className="px-2 py-2.5 align-middle text-[11.5px] tabular-nums">
        {party.case_count > 0 ? (
          `${party.case_count} 件`
        ) : (
          <span className="text-muted-foreground">—</span>
        )}
      </td>

      <td className="px-2 py-2.5 align-middle">
        <StatusBadge tone={DOC_TONE[doc.tone]} size="xs">
          {doc.label}
        </StatusBadge>
      </td>

      <td className="py-2.5 pr-4 pl-2 align-middle text-right text-[11.5px] text-muted-foreground tabular-nums">
        {friendlyTime(party.updated_at, { else: 'md', fallback: '—' })}
      </td>
    </tr>
  )
})
