import { useState } from 'react'
import { ChevronDown, ChevronRight } from 'lucide-react'

import { StatusBadge } from '@/components/shared/StatusBadge'
import { AUDIT_SEVERITY_LABEL } from '../constants'
import type { EvidenceAudit } from '../types'

/**
 * 证据体检条：一条折叠横幅 + 展开后的逐条发现。
 *
 * 清单级发现（item_id 为 null）只展示、不可跳；指向某条明细的发现点一下就把那条
 * 选中并打开抽屉。没有发现时整块不渲染——「无问题」不占一条横幅的位置，列表本身
 * 就是结论。
 */
export function AuditPanel({
  audit,
  onSelectItem,
}: {
  audit: EvidenceAudit
  /** 点一条明细级发现：选中该行并开抽屉 */
  onSelectItem: (itemId: number) => void
}) {
  const [expanded, setExpanded] = useState(false)
  if (audit.findings.length === 0) return null

  return (
    <div className="rounded-[8px] border border-border-light">
      <button
        type="button"
        aria-expanded={expanded}
        onClick={() => setExpanded((v) => !v)}
        className="flex w-full items-center gap-1.5 px-3 py-2 text-left text-[12px] text-secondary-foreground transition-colors hover:bg-secondary/40"
      >
        {expanded ? <ChevronDown className="size-3.5" /> : <ChevronRight className="size-3.5" />}
        <span className="font-[550] tabular-nums">
          体检：{audit.red} 需处理 / {audit.yellow} 待确认
        </span>
        <span className="ml-auto text-[11px] text-muted-foreground">{expanded ? '收起' : '展开'}</span>
      </button>
      {expanded ? (
        <ul className="border-t border-border-light py-1">
          {audit.findings.map((finding, index) => {
            const itemId = finding.item_id
            const body = (
              <>
                <StatusBadge tone={finding.severity === 'red' ? 'red' : 'yellow'}>
                  {AUDIT_SEVERITY_LABEL[finding.severity]}
                </StatusBadge>
                <span className="min-w-0 flex-1">
                  <span className="block text-[12px] font-[550] text-secondary-foreground">{finding.title}</span>
                  <span className="mt-0.5 block text-[11.5px] leading-relaxed text-muted-foreground">
                    {finding.detail}
                  </span>
                </span>
              </>
            )
            return (
              <li key={`${finding.code}-${finding.item_id ?? 'list'}-${index}`}>
                {itemId === null ? (
                  <div className="flex items-start gap-2 px-3 py-1.5">{body}</div>
                ) : (
                  <button
                    type="button"
                    onClick={() => onSelectItem(itemId)}
                    className="flex w-full items-start gap-2 px-3 py-1.5 text-left transition-colors hover:bg-secondary/40"
                  >
                    {body}
                  </button>
                )}
              </li>
            )
          })}
        </ul>
      ) : null}
    </div>
  )
}
