import { EmptyBlock, ErrorBlock, LoadingBlock } from '@/components/shared/AsyncState'
import { StatusBadge } from '@/components/shared/StatusBadge'
import { Button } from '@/components/ui/button'
import { DIRECTION_LABEL, EVIDENCE_TYPE_LABEL, ORIGINAL_STATUS_LABEL } from '../constants'
import type { AuditFinding, EvidenceItem } from '../types'

/**
 * 证据明细表。
 *
 * 列宽用 `<colgroup>` + `table-fixed` 钉死（同 deal-detail 的 PhaseTable）：证据名称、
 * 证明目的长短差很多，交给内容算宽会让「种类 / 方向 / 原件 / 页码」逐行错开。
 * 状态列（体检）永远最右。三态优先级 error > loading > empty：查询失败时不能
 * 落成「没有证据」的空态，那会把服务端故障读成案件没证据。
 */
export function EvidenceTable({
  items,
  error,
  isPending,
  onRetry,
  onCreate,
  findingsByItem,
  selectedItemId,
  onOpenItem,
}: {
  /** undefined = 还没取到（与 isPending / error 一起判三态） */
  items: EvidenceItem[] | undefined
  error: unknown
  isPending: boolean
  onRetry: () => void
  /** 空态里的出路：新增第一条 */
  onCreate: () => void
  /** 每条明细的体检发现（key = item_id，null = 清单级） */
  findingsByItem: Map<number | null, AuditFinding[]>
  selectedItemId: number | null
  onOpenItem: (item: EvidenceItem) => void
}) {
  if (error != null) {
    return <ErrorBlock error={error} onRetry={onRetry} fallback="证据清单读取失败" />
  }
  if (isPending || items === undefined) {
    return <LoadingBlock text="加载证据…" />
  }
  if (items.length === 0) {
    return (
      <EmptyBlock
        action={
          <Button size="sm" variant="outline" onClick={onCreate}>
            新增第一条证据
          </Button>
        }
      >
        这份清单还没有证据
      </EmptyBlock>
    )
  }

  const ordered = [...items].sort((a, b) => a.order - b.order)

  return (
    <div className="overflow-x-auto" tabIndex={0} role="region" aria-label="证据明细表">
      {/* 最小宽 680px：固定列宽总计 >360px，不设 min-w 时窄屏下 table-fixed 会把「证明目的」列压成 0px */}
      <table className="w-full min-w-[680px] table-fixed border-collapse text-small">
        <colgroup>
          <col className="w-[42px]" />
          <col className="w-[22%]" />
          <col />
          <col className="w-[72px] max-[760px]:w-[56px]" />
          <col className="w-[76px] max-[760px]:w-[60px]" />
          <col className="w-[84px] max-[760px]:w-[68px]" />
          <col className="w-[82px]" />
          <col className="w-[58px]" />
        </colgroup>
        <thead>
          <tr className="text-meta text-muted-foreground">
            <th className="px-2 py-1.5 text-left font-normal">序号</th>
            <th className="px-2 py-1.5 text-left font-normal">证据名称</th>
            <th className="px-2 py-1.5 text-left font-normal">证明目的</th>
            <th className="px-2 py-1.5 text-left font-normal">种类</th>
            <th className="px-2 py-1.5 text-left font-normal">方向</th>
            <th className="px-2 py-1.5 text-left font-normal">原件</th>
            <th className="px-2 py-1.5 text-left font-normal">页码</th>
            <th className="px-2 py-1.5 text-right font-normal">体检</th>
          </tr>
        </thead>
        <tbody>
          {ordered.map((item) => {
            const findings = findingsByItem.get(item.id) ?? []
            const hasRed = findings.some((f) => f.severity === 'red')
            return (
              <tr
                key={item.id}
                tabIndex={0}
                aria-selected={item.id === selectedItemId}
                onClick={() => onOpenItem(item)}
                onKeyDown={(e) => {
                  if (e.key !== 'Enter' && e.key !== ' ') return
                  e.preventDefault()
                  onOpenItem(item)
                }}
                className={
                  'cursor-pointer border-t border-border-light align-top transition-colors hover:bg-secondary/40 ' +
                  (item.id === selectedItemId ? 'bg-secondary/60' : '')
                }
              >
                <td className="px-2 py-1.5 text-muted-foreground tabular-nums">{item.order}</td>
                <td className="px-2 py-1.5">
                  <div className="truncate" title={item.name}>
                    {item.name}
                  </div>
                  {item.has_file ? null : (
                    <div className="mt-0.5 text-micro text-muted-foreground">未上传文件</div>
                  )}
                </td>
                <td className="px-2 py-1.5">
                  <div className="line-clamp-1 text-muted-foreground" title={item.purpose}>
                    {item.purpose || '-'}
                  </div>
                </td>
                <td className="px-2 py-1.5 whitespace-nowrap">
                  {item.evidence_type ? EVIDENCE_TYPE_LABEL[item.evidence_type] : '-'}
                </td>
                <td className="px-2 py-1.5 whitespace-nowrap">
                  {item.direction ? DIRECTION_LABEL[item.direction] : '-'}
                </td>
                <td className="px-2 py-1.5 whitespace-nowrap">
                  {item.original_status ? ORIGINAL_STATUS_LABEL[item.original_status] : '-'}
                </td>
                <td className="px-2 py-1.5 whitespace-nowrap tabular-nums">
                  {item.page_range_display || '-'}
                </td>
                <td className="px-2 py-1.5 text-right">
                  {findings.length === 0 ? (
                    <span className="text-muted-foreground/50">-</span>
                  ) : (
                    <StatusBadge tone={hasRed ? 'red' : 'yellow'} title={`${findings.length} 条体检发现`}>
                      {findings.length}
                    </StatusBadge>
                  )}
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}
