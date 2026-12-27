import { useEffect, useState } from 'react'
import { ArrowDown, ArrowUp } from 'lucide-react'

import type { CaseListItem, ContractListItem } from '../../types'
import { BasicInfoCard } from './CaseBasicInfoCard'
import { LawyersCard } from './CaseLawyersCard'
import { CaseNumbersCard } from './CaseNumbersCard'
import { PartiesCard } from './CasePartiesCard'
import { ConflictCard, MaterialStatusCard, ReadinessCard } from './CaseReadinessCards'
import {
  PINNED_FIRST,
  defaultOrder,
  loadOrder,
  moveBlock,
  saveOrder,
  type OverviewBlockId,
} from './overview-block-order'

const BLOCK_LABELS: Record<OverviewBlockId, string> = {
  'readiness-material': '就绪与材料',
  conflict: '利冲预检',
  basic: '基本信息',
  numbers: '案号',
  parties: '当事人',
  lawyers: '办案律师',
}

/**
 * 案件独立页「概览」页签：就绪度（起诉/答辩条件）· 材料齐备度 · 利冲预检 ·
 * 基本信息（可编辑）· 案号 · 当事人 · 办案律师。
 *
 * 这几块在项目页里没有位置（案件卡要在一屏里塞日志/文件夹/证据），但「这个案子现在
 * 能不能递、还缺什么、有没有冲突」是律师最先要看的答案——后端 `cases` 域早已提供
 * 三个只读判断端点，这里第一次把结论摆到律师面前。
 *
 * 块顺序可自定义（上移 / 下移，首块「就绪与材料」钉死不可移动），按律师习惯持久化到
 * localStorage；「恢复默认顺序」一键回到默认布局。
 */
export function CaseOverviewTab({
  raw,
  contract,
  caseId,
  onChanged,
}: {
  raw: CaseListItem
  contract: ContractListItem | null
  caseId: number
  /** 任何写操作后刷新案件本体 / 合同 / 同项目案件 */
  onChanged: () => void
}) {
  const [order, setOrder] = useState<OverviewBlockId[]>(() => loadOrder())

  useEffect(() => {
    saveOrder(order)
  }, [order])

  function renderBlock(id: OverviewBlockId) {
    switch (id) {
      case 'readiness-material':
        return (
          <div className="grid gap-[18px] @min-[980px]:grid-cols-2">
            <ReadinessCard caseId={caseId} />
            <MaterialStatusCard caseId={caseId} />
          </div>
        )
      case 'conflict':
        return <ConflictCard caseId={caseId} />
      case 'basic':
        return <BasicInfoCard raw={raw} contract={contract} caseId={caseId} onChanged={onChanged} />
      case 'numbers':
        return <CaseNumbersCard raw={raw} caseId={caseId} onChanged={onChanged} />
      case 'parties':
        return <PartiesCard raw={raw} caseId={caseId} onChanged={onChanged} />
      case 'lawyers':
        return <LawyersCard raw={raw} onChanged={onChanged} />
    }
  }

  function canMove(id: OverviewBlockId, delta: -1 | 1): boolean {
    if (id === PINNED_FIRST) return false
    const idx = order.indexOf(id)
    if (idx < 0) return false
    const target = idx + delta
    // 不低于 1：首格永远留给钉住的块
    return target >= 1 && target < order.length
  }

  return (
    <div className="space-y-[18px]">
      <div className="flex justify-end">
        <button
          type="button"
          onClick={() => setOrder(defaultOrder())}
          className="cursor-pointer rounded-tag px-1 py-0.5 text-small text-muted-foreground outline-none transition-colors hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring pointer-coarse:min-h-11 pointer-coarse:px-2"
        >
          恢复默认顺序
        </button>
      </div>
      {order.map((id) => {
        const label = BLOCK_LABELS[id]
        const upDisabled = !canMove(id, -1)
        const downDisabled = !canMove(id, 1)
        return (
          <div key={id} className="relative" data-overview-block={id}>
            <div className="absolute -top-3 right-2 z-10 flex items-center gap-0.5 rounded-ctl border border-border bg-card px-0.5">
              <button
                type="button"
                aria-label={`上移 ${label}`}
                title={`上移 ${label}`}
                disabled={upDisabled}
                onClick={() => setOrder((prev) => moveBlock(prev, id, -1))}
                className="grid size-6 cursor-pointer place-items-center rounded-tag text-muted-foreground outline-none transition-colors hover:bg-secondary hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-default disabled:opacity-30 disabled:hover:bg-transparent disabled:hover:text-muted-foreground pointer-coarse:size-11"
              >
                <ArrowUp className="size-3" aria-hidden />
              </button>
              <button
                type="button"
                aria-label={`下移 ${label}`}
                title={`下移 ${label}`}
                disabled={downDisabled}
                onClick={() => setOrder((prev) => moveBlock(prev, id, 1))}
                className="grid size-6 cursor-pointer place-items-center rounded-tag text-muted-foreground outline-none transition-colors hover:bg-secondary hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-default disabled:opacity-30 disabled:hover:bg-transparent disabled:hover:text-muted-foreground pointer-coarse:size-11"
              >
                <ArrowDown className="size-3" aria-hidden />
              </button>
            </div>
            {renderBlock(id)}
          </div>
        )
      })}
    </div>
  )
}
