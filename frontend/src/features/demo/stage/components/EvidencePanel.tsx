import type { EvidenceItem } from '../../types'
import { DEMO_TARGETS } from '../../types'

/** 定稿后：落盘 docx 的 w:ins / comments 与界面时间线对账 */
export function EvidencePanel({ items }: { items: EvidenceItem[] }) {
  return (
    <div data-demo={DEMO_TARGETS.evidencePanel} className="rounded-panel border border-border bg-card px-3.5 py-3 shadow-sm">
      <div className="flex items-baseline gap-2">
        <span className="text-small font-semibold">落盘证据 · 谁改了什么</span>
        <span className="text-micro text-muted-foreground">读自 docx 的 w:ins / comments</span>
      </div>
      {items.length === 0 ? (
        <p className="mt-2 text-meta text-status-yellow-fg">未读到落盘修订：可能保存回调还在路上，或 DS 未连上。</p>
      ) : (
        <ul className="mt-2 space-y-1.5">
          {items.map((it, i) => (
            <li key={`${it.author}-${i}`} className="text-meta text-muted-foreground">
              <span className="font-semibold text-foreground">{it.author}</span>
              <span className="mx-1 text-muted-foreground/60">{it.kind === 'comment' ? '批注' : it.kind === 'del' ? '删除' : '修订'}</span>
              <span>{it.text}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
