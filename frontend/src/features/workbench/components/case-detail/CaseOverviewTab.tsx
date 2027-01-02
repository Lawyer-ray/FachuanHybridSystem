import type { FolderEntryMutation } from '../deal-detail/folder-tree-types'
import type { CaseListItem } from '../../types'
import { CaseDetailFolder } from './CaseDetailFolder'
import { CaseLogsPanel } from './CaseLogsPanel'
import { MaterialStatusCard, ReadinessCard } from './CaseReadinessCards'

/**
 * 案件独立页「概览」左主列工作台：
 * 1. 首行双卡并排（左列 ≥760px 时并排，中窄屏自动叠排）：案件就绪度 · 材料齐备度
 * 2. 卷宗文件夹：未绑定时可一键绑定或生成案件文件夹；绑定后浏览文件树，点文件即在
 *    当前页右侧展开 OnlyOffice 在线预览/编辑画布（由外层 `DealDocLayout` 托管）
 * 3. 办案日志：本案大事记时间轴 + 附件直开 + 编辑/删除
 *
 * 结构化档案卡（期限 / 基本信息 / 案号 / 当事人 / 办案律师）归位到右栏 `CaseOverviewRail`。
 */
export function CaseOverviewTab({
  raw,
  caseId,
  onChanged,
  onOpenAttachment,
  onOpenFile,
  selectedSubpath,
  onFolderMutated,
}: {
  raw: CaseListItem
  caseId: number
  onChanged: () => void
  onOpenAttachment: (mediaUrl: string) => void | Promise<void>
  onOpenFile: (f: { subpath: string; name: string; size?: number; modified_at?: string }) => void
  selectedSubpath: string | null
  onFolderMutated: (e: FolderEntryMutation) => void
}) {
  return (
    <div className="@container space-y-[18px]">
      <div className="grid gap-[18px] @min-[760px]:grid-cols-2">
        <ReadinessCard caseId={caseId} />
        <MaterialStatusCard caseId={caseId} caseName={raw.name} />
      </div>

      <CaseDetailFolder
        caseId={caseId}
        onOpenFile={onOpenFile}
        selectedSubpath={selectedSubpath}
        onFolderMutated={onFolderMutated}
      />

      <section className="rounded-panel border border-border bg-card">
        <CaseLogsPanel raw={raw} onOpenAttachment={onOpenAttachment} onChanged={onChanged} />
      </section>
    </div>
  )
}
