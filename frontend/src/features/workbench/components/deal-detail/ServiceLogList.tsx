import { Pencil, Trash2 } from 'lucide-react'

import type { ContractLogRow } from '../../api'
import { Card } from './ui'

/**
 * 「手记」列表：没有素材的那类往来（电话答复、口头意见）。
 *
 * **为什么不并进事项流**：事项流是磁盘目录的镜像（有稿子、能点开预览）；手记不
 * 对应任何目录，混进去会让人以为点开就有文件。两类分开、各自可读，比混排诚实。
 *
 * 可改可删：记错了就地改——律师不会去 admin 改一条日志。
 */
export function ServiceLogList({
  logs,
  onEdit,
  onRemove,
}: {
  logs: ContractLogRow[]
  onEdit: (log: ContractLogRow) => void
  onRemove: (log: ContractLogRow) => void
}) {
  if (logs.length === 0) return null
  return (
    <Card>
      <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1 px-5 pt-3.5 pb-2 max-[680px]:px-3.5">
        <b className="text-body font-[680]">手记</b>
        <span className="text-meta text-muted-foreground/70">电话答复、口头意见这类没有素材的往来</span>
        <span className="ml-auto text-meta text-muted-foreground tabular-nums">{logs.length}</span>
      </div>
      <ul className="pb-1.5">
        {logs.map((l) => (
          <li
            key={l.id}
            className="group flex items-start gap-2 px-5 py-1.5 text-small leading-[1.6] max-[680px]:flex-wrap max-[680px]:px-3.5"
          >
            <span className="w-[84px] shrink-0 text-muted-foreground tabular-nums max-[680px]:w-auto max-[680px]:text-meta">
              {l.event_date}
            </span>
            <span className="min-w-0 flex-1 max-[680px]:order-3 max-[680px]:basis-full">
              <span className="font-[600]">{l.title}</span>
              {l.content && <span className="ml-2 text-muted-foreground">{l.content}</span>}
              {l.source_subfolder && (
                <span className="ml-2 rounded-full bg-secondary px-1.5 text-micro text-muted-foreground">
                  往来素材
                </span>
              )}
            </span>
            <span className="flex shrink-0 gap-1 opacity-0 transition-opacity group-hover:opacity-100 max-[680px]:ml-auto max-[680px]:opacity-80 [@media(hover:none)]:opacity-80">
              <button
                type="button"
                title="改"
                aria-label={`改：${l.title}`}
                onClick={() => onEdit(l)}
                className="cursor-pointer rounded-tag p-1 text-muted-foreground hover:bg-secondary hover:text-foreground"
              >
                <Pencil className="size-3.5" />
              </button>
              <button
                type="button"
                title="删"
                aria-label={`删：${l.title}`}
                onClick={() => onRemove(l)}
                className="cursor-pointer rounded-tag p-1 text-muted-foreground hover:bg-secondary hover:text-destructive"
              >
                <Trash2 className="size-3.5" />
              </button>
            </span>
          </li>
        ))}
      </ul>
    </Card>
  )
}
