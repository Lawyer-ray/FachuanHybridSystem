import type { CaseListItem, ContractListItem } from '../../types'
import { BasicInfoCard } from './CaseBasicInfoCard'
import { LawyersCard } from './CaseLawyersCard'
import { CaseNumbersCard } from './CaseNumbersCard'
import { PartiesCard } from './CasePartiesCard'
import { ConflictCard, MaterialStatusCard, ReadinessCard } from './CaseReadinessCards'

/**
 * 案件独立页「概览」页签：就绪度（起诉/答辩条件）· 材料齐备度 · 利冲预检 ·
 * 基本信息（可编辑）· 案号 · 当事人 · 办案律师。
 *
 * 这几块在项目页里没有位置（案件卡要在一屏里塞日志/文件夹/证据），但「这个案子现在
 * 能不能递、还缺什么、有没有冲突」是律师最先要看的答案——后端 `cases` 域早已提供
 * 三个只读判断端点，这里第一次把结论摆到律师面前。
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
  return (
    <div className="space-y-[18px]">
      <div className="grid gap-[18px] @min-[980px]:grid-cols-2">
        <ReadinessCard caseId={caseId} />
        <MaterialStatusCard caseId={caseId} />
      </div>
      <ConflictCard caseId={caseId} />
      <BasicInfoCard raw={raw} contract={contract} caseId={caseId} onChanged={onChanged} />
      <CaseNumbersCard raw={raw} caseId={caseId} onChanged={onChanged} />
      <PartiesCard raw={raw} caseId={caseId} onChanged={onChanged} />
      <LawyersCard raw={raw} onChanged={onChanged} />
    </div>
  )
}
