import { QuickCapture } from '@/features/quick-capture'
import { EvidenceCasePanel } from '@/features/evidence'
import { CaseVerifyCard } from '@/features/material-prep'

import { caseLogCapture } from '../deal-detail/case-log-capture'
import type { TimelineEntry } from '../deal-detail/detail-domain'
import type { FolderEntryMutation } from '../deal-detail/folder-tree-types'
import { SegBtn } from '../deal-detail/ui'
import type { CaseListItem, ContractListItem } from '../../types'
import { CaseDetailFolder } from './CaseDetailFolder'
import { CaseLogsPanel } from './CaseLogsPanel'
import { CaseOverviewTab } from './CaseOverviewTab'
import { CaseTemplatesCard } from './CaseTemplatesCard'

export type CaseDetailTab = 'overview' | 'logs' | 'folder' | 'evidence' | 'verify' | 'templates'

const TABS: ReadonlyArray<{ key: CaseDetailTab; label: string }> = [
  { key: 'overview', label: '概览' },
  { key: 'logs', label: '日志' },
  { key: 'folder', label: '卷宗' },
  { key: 'evidence', label: '证据' },
  { key: 'verify', label: '回传核对' },
  { key: 'templates', label: '文书模板' },
]

/**
 * 案件独立页的六个页签：概览 / 日志 / 卷宗 / 证据 / 回传核对 / 文书模板。
 *
 * 项目页的案件卡把日志/文件夹/证据挤在卡片头部的分段切换里、同一时刻只能看一个且
 * 宽度与其它案件卡共享；独立页把每个页签摊成一整列，一屏只看一件事。数据归属与
 * 项目页完全一致（同一个 `CaseOut`、同一套 `CaseFolderPane` / `EvidenceCasePanel`），
 * 额外接上项目页装不下的后端已有能力：就绪度 / 材料齐备度 / 利冲预检 / 基本信息编辑 /
 * 案号与当事人维护 / 案件模板文书。
 */
export function CaseDetailTabs({
  tab,
  onTab,
  caseId,
  raw,
  contract,
  onChanged,
  logOpen,
  onToggleLog,
  onLogClose,
  entries,
  onOpenAttachment,
  onOpenFile,
  selectedSubpath,
  onFolderMutated,
}: {
  tab: CaseDetailTab
  onTab: (t: CaseDetailTab) => void
  caseId: number
  raw: CaseListItem
  contract: ContractListItem | null
  /** 任何写操作后刷新案件本体 / 合同 / 同项目案件 */
  onChanged: () => void
  logOpen: boolean
  onToggleLog: () => void
  onLogClose: () => void
  entries: TimelineEntry[]
  onOpenAttachment: (mediaUrl: string) => void | Promise<void>
  onOpenFile: (f: { subpath: string; name: string; size?: number; modified_at?: string }) => void
  selectedSubpath: string | null
  onFolderMutated: (e: FolderEntryMutation) => void
}) {
  const capture = caseLogCapture(caseId)
  return (
    <div className="space-y-[18px]">
      <div className="flex flex-wrap items-center gap-2 rounded-panel border border-border bg-card px-4 py-2.5 shadow-sm" role="tablist" aria-label="案件页签">
        <span className="flex flex-wrap rounded-ctl border border-border-light p-[2px]">
          {TABS.map((t) => (
            <SegBtn key={t.key} active={tab === t.key} onClick={() => onTab(t.key)}>
              {t.label}
            </SegBtn>
          ))}
        </span>
        {(tab === 'overview' || tab === 'logs') && (
          <button
            type="button"
            onClick={onToggleLog}
            title="记一条本案项目日志（写清日期会一并生成期限）"
            className="ml-auto cursor-pointer rounded-tag px-2 py-[3px] text-meta whitespace-nowrap text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground"
          >
            ＋ 记日志
          </button>
        )}
      </div>

      {logOpen && (
        <div className="rounded-panel border border-border bg-card px-4 py-3 shadow-sm">
          <QuickCapture
            strategy={capture}
            autoFocus
            onEscape={onLogClose}
            className="max-w-none"
            onSaved={onChanged}
            onCaptured={onLogClose}
          />
        </div>
      )}

      {tab === 'overview' && (
        <CaseOverviewTab raw={raw} contract={contract} caseId={caseId} onChanged={onChanged} />
      )}
      {tab === 'logs' && (
        <section className="rounded-panel border border-border bg-card px-4 py-4 shadow-sm">
          <CaseLogsPanel raw={raw} entries={entries} onOpenAttachment={onOpenAttachment} onChanged={onChanged} />
        </section>
      )}
      {tab === 'folder' && (
        <CaseDetailFolder
          caseId={caseId}
          onOpenFile={onOpenFile}
          selectedSubpath={selectedSubpath}
          onFolderMutated={onFolderMutated}
        />
      )}
      {tab === 'evidence' && (
        <section className="rounded-panel border border-border bg-card px-4 py-4 shadow-sm">
          <EvidenceCasePanel caseId={caseId} />
        </section>
      )}
      {tab === 'verify' && <CaseVerifyCard caseId={caseId} />}
      {tab === 'templates' && <CaseTemplatesCard caseId={caseId} raw={raw} />}
    </div>
  )
}
