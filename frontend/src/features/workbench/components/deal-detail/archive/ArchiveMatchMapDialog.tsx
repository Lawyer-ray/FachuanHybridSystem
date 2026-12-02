import { useQuery } from '@tanstack/react-query'
import { Loader2 } from 'lucide-react'

import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'

import { getCaseMaterialMatchMap } from '../../../api'
import { ActionButton } from '../ui'

/**
 * 「同步案件材料」之前先看会落到哪一项。
 *
 * 为什么需要它：同步是**写**动作（把案件材料挂进归档清单、按关键词归到某项），
 * 而归类的依据是 `type_name → archive_item_code` 的关键词表——归错了要去清单里
 * 逐条移走。后台 admin 早就有这个映射预览（`case-material-match-map`），前端原先
 * 只有「点一下、看结果」，这一版把预览补上：命中多少份、进哪一项、哪些材料没被认出来。
 */
interface MatchRow {
  archive_item_code: string
  archive_item_name: string
  total_count: number
  case_count: number
  already_synced: boolean
}
interface MatchMap {
  archive_category?: string
  summary?: MatchRow[]
  unmatched_case_materials?: { id: number; type_name: string; case_name?: string }[]
  synced_count?: number
  matchable_count?: number
}

export function ArchiveMatchMapDialog({
  open,
  onOpenChange,
  contractId,
  syncing,
  onSync,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  contractId: number
  /** 「开始同步」正在跑（复用抽屉的 busy 槽位） */
  syncing?: boolean
  onSync: () => void
}) {
  const q = useQuery({
    queryKey: ['workbench', 'archive-match-map', contractId],
    queryFn: () => getCaseMaterialMatchMap(contractId) as unknown as Promise<MatchMap>,
    enabled: open,
    staleTime: 0,
  })
  const map = q.data
  const summary = map?.summary ?? []
  const unmatched = map?.unmatched_case_materials ?? []

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-[560px]">
        <DialogHeader>
          <DialogTitle className="text-[15px]">案件材料会同步到哪里</DialogTitle>
          <DialogDescription className="text-[11.5px] leading-[1.6]">
            按材料类型名匹配归档项；归错了可以在清单里拖动移到别项。
          </DialogDescription>
        </DialogHeader>

        {q.isPending && (
          <p className="flex items-center gap-1.5 text-[11.5px] text-muted-foreground">
            <Loader2 className="size-3 animate-spin" aria-hidden />
            读取映射…
          </p>
        )}
        {q.isError && <p className="text-[11.5px] text-status-yellow">映射读取失败</p>}

        {map && (
          <div className="space-y-2">
            {summary.length === 0 ? (
              <p className="rounded-[8px] border border-border bg-secondary/30 px-3 py-2 text-[11.5px] text-muted-foreground">
                这个项目的案件里还没有能匹配上的材料——先去案件卡上传材料，或直接在清单里手动上传。
              </p>
            ) : (
              <ul className="divide-y divide-border-light overflow-hidden rounded-[8px] border border-border">
                {summary.map((row) => (
                  <li key={row.archive_item_code} className="flex items-center gap-2 px-3 py-1.5 text-[11.5px]">
                    <span className="min-w-0 flex-1 truncate">{row.archive_item_name}</span>
                    <span className="flex-none text-muted-foreground tabular-nums">{row.total_count} 份</span>
                    {row.already_synced && (
                      <span className="flex-none rounded-[4px] border border-border-light bg-secondary px-1 text-[10px] text-muted-foreground">
                        已同步
                      </span>
                    )}
                  </li>
                ))}
              </ul>
            )}
            {unmatched.length > 0 && (
              <p className="text-[11px] leading-[1.5] text-muted-foreground">
                {unmatched.length} 份材料没认出来（{unmatched.slice(0, 3).map((m) => m.type_name).join('、')}
                {unmatched.length > 3 ? '…' : ''}），不会被同步。
              </p>
            )}
          </div>
        )}

        <DialogFooter className="gap-2">
          <ActionButton onClick={() => onOpenChange(false)}>关闭</ActionButton>
          <ActionButton
            dark
            disabled={syncing || q.isPending || summary.length === 0}
            onClick={() => {
              onSync()
              onOpenChange(false)
            }}
            title={summary.length === 0 ? '没有可同步的材料' : '把这批材料写进归档清单'}
          >
            {syncing ? '同步中…' : '开始同步'}
          </ActionButton>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
