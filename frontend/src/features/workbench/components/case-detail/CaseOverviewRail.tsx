import type { CaseListItem, ContractListItem, ReminderOut } from '../../types'
import type { Deadline } from '../deal-detail/detail-domain'
import { BasicInfoCard } from './CaseBasicInfoCard'
import { CaseDetailRail } from './CaseDetailRail'
import { LawyersCard } from './CaseLawyersCard'
import { CaseNumbersCard } from './CaseNumbersCard'
import { PartiesCard } from './CasePartiesCard'
import type { CaseDetailLawyer, LinkedPartyGroup } from './domain'

/**
 * 案件独立页「概览」页签的右侧档案列：
 * 期限（含日志提醒/法院联系人）· 基本信息（可编辑）· 案号 · 当事人 · 办案律师。
 *
 * 与左列（就绪度 / 材料齐备度 / 案件清单）按「左诊断宽表、右结构化档案」分工，
 * 外层自带 `@container`，保证 340–400px 窄栏里 `BasicInfoCard` 等表单保持单列排布、
 * 不被外层 `<main>` 宽度误触成双列挤扁。
 */
export function CaseOverviewRail({
  raw,
  contract,
  caseId,
  lawyers,
  partyGroups,
  deadlines,
  reminders,
  today,
  onAddDue,
  onChanged,
}: {
  raw: CaseListItem
  contract: ContractListItem | null
  caseId: number
  lawyers: CaseDetailLawyer[]
  partyGroups: LinkedPartyGroup[]
  deadlines: Deadline[]
  reminders: ReminderOut[]
  today: Date
  onAddDue?: () => void
  onChanged: () => void
}) {
  return (
    <div className="@container space-y-[18px]">
      <CaseDetailRail
        raw={raw}
        lawyers={lawyers}
        partyGroups={partyGroups}
        deadlines={deadlines}
        reminders={reminders}
        today={today}
        compact
        onAddDue={onAddDue}
      />
      <BasicInfoCard raw={raw} contract={contract} caseId={caseId} onChanged={onChanged} />
      <CaseNumbersCard raw={raw} caseId={caseId} onChanged={onChanged} />
      <PartiesCard raw={raw} contract={contract} caseId={caseId} onChanged={onChanged} />
      <LawyersCard raw={raw} onChanged={onChanged} />
    </div>
  )
}
