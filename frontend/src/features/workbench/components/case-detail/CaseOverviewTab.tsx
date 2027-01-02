import type { CaseListItem } from '../../types'
import { MaterialStatusCard, ReadinessCard } from './CaseReadinessCards'

/**
 * 案件独立页「概览」左主列：聚焦本案自身的办理诊断——
 * 案件就绪度（起诉/答辩条件）与材料齐备度（按阶段与案由分流规则 + Agent 核查入口）。
 *
 * - 同项目其他案件已有右栏 `SiblingCasesCard`、页头 `⋯` 菜单与返回项目入口，
 *   不再在单案概览里重复塞整张项目级案件宽表。
 * - 结构化档案卡（期限 / 基本信息 / 案号 / 当事人 / 办案律师）归位到右栏 `CaseOverviewRail`。
 */
export function CaseOverviewTab({
  raw,
  caseId,
}: {
  raw: CaseListItem
  caseId: number
}) {
  return (
    <div className="space-y-[18px]">
      <ReadinessCard caseId={caseId} />
      <MaterialStatusCard caseId={caseId} caseName={raw.name} />
    </div>
  )
}
