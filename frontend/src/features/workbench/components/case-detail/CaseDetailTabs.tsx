import { QuickCapture } from '@/features/quick-capture'
import { EvidenceCasePanel } from '@/features/evidence'
import { CaseVerifyCard } from '@/features/material-prep'

import { caseLogCapture } from '../deal-detail/case-log-capture'
import { CaseLogTimeline } from '../deal-detail/CaseLogTimeline'
import type { TimelineEntry } from '../deal-detail/detail-domain'
import type { FolderEntryMutation } from '../deal-detail/folder-tree-types'
import { SegBtn } from '../deal-detail/ui'
import { CaseDetailFolder } from './CaseDetailFolder'

export type CaseDetailTab = 'logs' | 'folder' | 'evidence' | 'verify'

const TABS: ReadonlyArray<{ key: CaseDetailTab; label: string }> = [
  { key: 'logs', label: '日志' },
  { key: 'folder', label: '卷宗' },
  { key: 'evidence', label: '证据' },
  { key: 'verify', label: '回传核对' },
]

/**
 * 案件独立页的四个页签：日志 / 卷宗 / 证据 / 回传核对。
 *
 * 项目页的案件卡把这三样挤在卡片头部的分段切换里、同一时刻只能看一个且宽度
 * 与其它案件卡共享；独立页把每个页签摊成一整列，一屏只看一件事，内容多的案件
 * 终于装得下。日志/卷宗/证据的数据归属与项目页完全一致（同一个 `CaseOut`、
 * 同一套 `CaseFolderPane`、同一个 `EvidenceCasePanel`），只是排布不同。
 */
export function CaseDetailTabs({
  tab,
  onTab,
  caseId,
  logOpen,
  onToggleLog,
  onLogClose,
  onScheduleChanged,
  entries,
  onOpenAttachment,
  onOpenFile,
  selectedSubpath,
  onFolderMutated,
}: {
  tab: CaseDetailTab
  onTab: (t: CaseDetailTab) => void
  caseId: number
  logOpen: boolean
  onToggleLog: () => void
  onLogClose: () => void
  onScheduleChanged: () => void
  entries: TimelineEntry[]
  onOpenAttachment: (mediaUrl: string) => void | Promise<void>
  onOpenFile: (f: { subpath: string; name: string; size?: number; modified_at?: string }) => void
  selectedSubpath: string | null
  onFolderMutated: (e: FolderEntryMutation) => void
}) {
  const capture = caseLogCapture(caseId)
  return (
    <div className="space-y-[18px]">
      <div className="flex flex-wrap items-center gap-2 rounded-panel border border-border bg-card px-4 py-2.5 shadow-sm">
        <span className="flex rounded-ctl border border-border-light p-[2px]">
          {TABS.map((t) => (
            <SegBtn key={t.key} active={tab === t.key} onClick={() => onTab(t.key)}>
              {t.label}
            </SegBtn>
          ))}
        </span>
        <button
          type="button"
          onClick={onToggleLog}
          title="记一条本案项目日志（写清日期会一并生成期限）"
          className="ml-auto cursor-pointer rounded-tag px-2 py-[3px] text-meta whitespace-nowrap text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground"
        >
          ＋ 记日志
        </button>
      </div>

      {logOpen && (
        <div className="rounded-panel border border-border bg-card px-4 py-3 shadow-sm">
          <QuickCapture
            strategy={capture}
            autoFocus
            onEscape={onLogClose}
            className="max-w-none"
            onSaved={onScheduleChanged}
            onCaptured={onLogClose}
          />
        </div>
      )}

      {tab === 'logs' && (
        <section className="rounded-panel border border-border bg-card px-4 py-4 shadow-sm">
          <CaseLogTimeline entries={entries} onOpenAttachment={onOpenAttachment} />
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
    </div>
  )
}
