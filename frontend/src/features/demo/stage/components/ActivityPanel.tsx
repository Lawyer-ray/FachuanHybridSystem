import type { ActivityFixture } from '../../types'
import { Panel } from './Panel'

/** 协作动态：按真实动作追加（页面在 join / 落笔 / 驳回 / 接受 / 保存时 push） */
export function ActivityPanel({ items }: { items: ActivityFixture[] }) {
  return (
    <Panel className="px-3.5 py-3">
      <div className="text-meta font-semibold">协作动态</div>
      {items.length === 0 && <p className="mt-2 text-meta text-muted-foreground">还没有动作。</p>}
      <ul className="mt-2 space-y-1.5">
        {items.map((a) => (
          <li key={a.id} className="flex items-baseline gap-2 text-meta text-muted-foreground">
            <span className="tabular-nums text-micro text-muted-foreground/70">{a.at}</span>
            <span className="text-foreground">{a.text}</span>
          </li>
        ))}
      </ul>
    </Panel>
  )
}
