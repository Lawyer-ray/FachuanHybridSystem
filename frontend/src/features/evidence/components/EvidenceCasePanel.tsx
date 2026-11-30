import { useState } from 'react'

import { EmptyBlock, ErrorBlock, LoadingBlock } from '@/components/shared/AsyncState'
import { Button } from '@/components/ui/button'
import { groupFindingsByItem } from '../domain'
import { useEvidenceAudit } from '../hooks/use-evidence-audit'
import { useEvidenceList } from '../hooks/use-evidence-list'
import { useEvidenceLists } from '../hooks/use-evidence-lists'
import type { EvidenceItem } from '../types'
import { AuditPanel } from './AuditPanel'
import { EvidenceItemDrawer } from './EvidenceItemDrawer'
import { EvidenceListSwitch } from './EvidenceListSwitch'
import { EvidenceTable } from './EvidenceTable'

/**
 * 案件卡里的证据段：清单切换 → 体检条 → 明细表 → 明细抽屉。
 *
 * 证据不依赖案件文件夹绑定，所以挂载与否只看 caseId（CaseSection 里也把它排在
 * bindingQ.isPending 之前判）。清单查询只管「有哪些清单」，单张清单的明细与体检
 * 交给 EvidenceListPane——这样没清单时不会拿 listId=0 发请求。
 */
export function EvidenceCasePanel({ caseId }: { caseId: number }) {
  const listsQ = useEvidenceLists(caseId)
  const [pickedListId, setPickedListId] = useState<number | null>(null)
  const lists = listsQ.data?.lists ?? []
  const activeListId = lists.some((list) => list.id === pickedListId)
    ? pickedListId
    : (lists[0]?.id ?? null)

  if (listsQ.isError) {
    return <ErrorBlock error={listsQ.error} fallback="证据清单读取失败" onRetry={() => void listsQ.refetch()} />
  }
  if (listsQ.isPending) {
    return <LoadingBlock text="加载证据清单…" />
  }
  if (lists.length === 0) {
    return (
      <EmptyBlock>
        本案还没有证据清单
        <div className="mt-1 text-[11px] text-muted-foreground/70">请在后台创建清单，或等后续版本在前端新建</div>
      </EmptyBlock>
    )
  }

  return (
    <div className="flex flex-col gap-2.5">
      <EvidenceListSwitch lists={lists} selectedListId={activeListId} onSelect={setPickedListId} />
      {activeListId === null ? null : <EvidenceListPane key={activeListId} caseId={caseId} listId={activeListId} />}
    </div>
  )
}

/** 单张清单：明细 + 体检 + 抽屉。清单一切换就整体重挂（抽屉与选中行随之清空） */
function EvidenceListPane({ caseId, listId }: { caseId: number; listId: number }) {
  const listQ = useEvidenceList(listId)
  const auditQ = useEvidenceAudit(listId)
  /** null = 抽屉关着；itemId 为 null = 新建 */
  const [drawer, setDrawer] = useState<{ itemId: number | null } | null>(null)
  const [selectedItemId, setSelectedItemId] = useState<number | null>(null)
  const items = listQ.data?.items
  const findingsByItem = groupFindingsByItem(auditQ.data?.findings ?? [])

  const openItem = (item: EvidenceItem) => {
    setSelectedItemId(item.id)
    setDrawer({ itemId: item.id })
  }
  const openFinding = (itemId: number) => {
    const target = items?.find((item) => item.id === itemId)
    if (target) openItem(target)
  }
  const drawerItem = drawer?.itemId == null ? null : (items?.find((item) => item.id === drawer.itemId) ?? null)

  return (
    <div className="flex flex-col gap-2">
      {auditQ.isError ? (
        <ErrorBlock error={auditQ.error} fallback="体检结果读取失败" onRetry={() => void auditQ.refetch()} />
      ) : null}
      {auditQ.data ? <AuditPanel audit={auditQ.data} onSelectItem={openFinding} /> : null}
      <EvidenceTable
        items={items}
        error={listQ.error}
        isPending={listQ.isPending}
        onRetry={() => void listQ.refetch()}
        onCreate={() => setDrawer({ itemId: null })}
        findingsByItem={findingsByItem}
        selectedItemId={selectedItemId}
        onOpenItem={openItem}
      />
      <div>
        <Button size="sm" onClick={() => setDrawer({ itemId: null })}>
          ＋ 新增证据
        </Button>
      </div>
      <EvidenceItemDrawer
        open={drawer !== null}
        onClose={() => setDrawer(null)}
        caseId={caseId}
        listId={listId}
        item={drawerItem}
      />
    </div>
  )
}
