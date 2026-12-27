/**
 * 当事人库的**手机卡片行**（`<680px` 替代 8 列横滚表格）。
 *
 * 为什么用卡片而不是继续横滚：8 列表格 `min-w-[760px]` 在 320–430 宽屏幕上
 * 只能露出前 2–3 列（姓名 + 阵营），电话 / 案件 / 证件 / 更新都要横向拖出来
 * 才看得到，还容易和整页竖滚打架。卡片三行把主信息一次给全：
 *   第 1 行：勾选 + 姓名（链接）+ 重复候选徽标 + 预览眼睛
 *   第 2 行：阵营 · 主体类型 · 脱敏电话 · 案件数 · 证件状态
 *   第 3 行：更新时间
 * 交互与 `PartyRow` 完全一致（左键/右键/Enter 开速览抽屉，姓名是新窗口 360，
 * 勾选框只勾选），行级语义靠 `role="button"` + `aria-current` 对齐。
 */
import { memo } from 'react'
import { Eye } from 'lucide-react'

import { StatusBadge } from '@/components/shared/StatusBadge'
import { friendlyTime } from '@/lib/format'
import type { Tone } from '@/lib/tone'

import { CLIENT_TYPE_LABEL, DOC_STATUS, SIDE_LABEL, maskPhone } from '../domain'
import type { PartyListItem } from '../types'
import { PartyLink } from './PartyLink'

const DOC_TONE: Record<'ok' | 'warn' | 'mute', Tone> = {
  ok: 'green',
  warn: 'yellow',
  mute: 'neutral',
}

export interface PartyCardProps {
  party: PartyListItem
  selected: boolean
  onToggle: (id: number) => void
  onPreview: (id: number) => void
}

export const PartyCard = memo(function PartyCard({ party, selected, onToggle, onPreview }: PartyCardProps) {
  const doc = DOC_STATUS[party.identity_doc_status]
  const insideControl = (target: EventTarget | null) =>
    target instanceof Element && target.closest('a,button,input,label,[data-prev]') != null

  return (
    <li
      data-party-card={party.id}
      role="button"
      tabIndex={0}
      aria-current={selected ? 'true' : undefined}
      className={
        'cursor-pointer border-b border-border-light px-3 py-2.5 transition-colors last:border-b-0 focus-visible:bg-secondary/60 focus-visible:outline-none ' +
        (selected ? 'bg-secondary/60' : 'hover:bg-secondary/40')
      }
      onClick={(e) => {
        if (insideControl(e.target)) return
        onPreview(party.id)
      }}
      onContextMenu={(e) => {
        if (e.target instanceof Element && e.target.closest('a')) return
        e.preventDefault()
        onPreview(party.id)
      }}
      onKeyDown={(e) => {
        if (e.key !== 'Enter' && e.key !== ' ') return
        if (insideControl(e.target)) return
        e.preventDefault()
        onPreview(party.id)
      }}
    >
      <div className="flex items-center gap-2">
        <input
          type="checkbox"
          checked={selected}
          onChange={() => onToggle(party.id)}
          aria-label={`选择 ${party.name}`}
          className="size-5 flex-none cursor-pointer accent-foreground"
        />
        {/* 姓名允许折两行（原 truncate 在 320 宽只剩 198px，20 字公司名直接被截；
            当事人名称是全页主信息，不该读不全）。 */}
        <span className="min-w-0 flex-1 line-clamp-2">
          <PartyLink id={party.id} name={party.name} className="max-w-full break-words text-left" />
        </span>
        {party.duplicate_group ? (
          <StatusBadge tone="yellow" size="xs" className="flex-none" title={`重复分组：${party.duplicate_group}`}>
            重复候选
          </StatusBadge>
        ) : null}
        <button
          type="button"
          data-prev
          title="快速预览（右键行同效）"
          aria-label={`预览 ${party.name}（#${party.id}）`}
          className="flex size-9 flex-none items-center justify-center rounded-card text-muted-foreground/70 transition-colors hover:bg-foreground hover:text-background"
          onClick={(e) => {
            e.stopPropagation()
            onPreview(party.id)
          }}
        >
          <Eye className="size-4" />
        </button>
      </div>

      <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 pl-7 text-meta text-muted-foreground">

        <span
          className={
            'inline-flex items-center rounded-tag border px-[5px] text-micro leading-[1.6] font-[550] whitespace-nowrap ' +
            (party.is_our_client
              ? 'border-border bg-secondary text-secondary-foreground'
              : 'border-border-light bg-card text-muted-foreground')
          }
        >
          {SIDE_LABEL[party.is_our_client ? 'ours' : 'theirs']}
        </span>
        <span>{CLIENT_TYPE_LABEL[party.client_type]}</span>
        <span className="tabular-nums">{maskPhone(party.phone)}</span>
        <span className="tabular-nums">{party.case_count > 0 ? `${party.case_count} 件` : '—'}</span>
        <StatusBadge tone={DOC_TONE[doc.tone]} size="xs">
          {doc.label}
        </StatusBadge>
        <span className="ml-auto flex-none tabular-nums">
          {friendlyTime(party.updated_at, { else: 'md', fallback: '—' })}
        </span>
      </div>
    </li>
  )
})
