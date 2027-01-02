import { QuickCapture } from '@/features/quick-capture'
import { EvidenceCasePanel } from '@/features/evidence'
import { CaseVerifyCard } from '@/features/material-prep'

import { caseLogCapture } from '../deal-detail/case-log-capture'
import type { FolderEntryMutation } from '../deal-detail/folder-tree-types'
import type { CaseListItem } from '../../types'
import { CaseDetailFolder } from './CaseDetailFolder'
import { CaseLogsPanel } from './CaseLogsPanel'
import { CaseOverviewTab } from './CaseOverviewTab'
import { CaseTemplatesCard } from './CaseTemplatesCard'

import { CASE_DETAIL_TABS as TABS, type CaseDetailTab } from './tabs'

/**
 * 案件详情页通栏页签条：紧贴页头下方、置于 `DealDocLayout` 两栏之上，
 * 保证左主列首卡与右档案列首卡顶边严格齐平，不出现左低右高的视觉错位。
 */
export function CaseDetailTabBar({
  tab,
  onTab,
  onToggleLog,
}: {
  tab: CaseDetailTab
  onTab: (t: CaseDetailTab) => void
  onToggleLog: () => void
}) {
  return (
    <div className="mb-3.5 flex flex-wrap items-center gap-2 border-b border-border-light pb-2.5">
      <div
        className="flex max-w-full min-w-0 flex-nowrap items-center gap-[2px] overflow-x-auto pb-0.5 [scroll-snap-type:inline_proximity]"
        role="tablist"
        aria-label="案件页签"
      >
        {TABS.map((t) => (
          <button
            key={t.key}
            type="button"
            role="tab"
            aria-selected={tab === t.key}
            onClick={(e) => {
              onTab(t.key)
              e.currentTarget.scrollIntoView?.({ block: 'nearest', inline: 'nearest' })
            }}
            className={
              'flex flex-none snap-start cursor-pointer items-center rounded-card px-3 py-[5px] text-body whitespace-nowrap transition-colors pointer-coarse:min-h-11 max-[680px]:px-2.5 max-[680px]:py-1.5 ' +
              (tab === t.key
                ? 'bg-secondary font-[600] text-foreground'
                : 'text-muted-foreground hover:bg-secondary/60 hover:text-foreground')
            }
          >
            {t.label}
          </button>
        ))}
      </div>
      {(tab === 'overview' || tab === 'logs') && (
        <button
          type="button"
          onClick={onToggleLog}
          title="记一条本案项目日志（写清日期会一并生成期限）"
          className="ml-auto flex flex-none cursor-pointer items-center rounded-card px-2.5 py-[5px] text-body whitespace-nowrap text-secondary-foreground transition-colors hover:bg-secondary pointer-coarse:min-h-11"
        >
          ＋ 记日志
        </button>
      )}
    </div>
  )
}

/**
 * 案件详情页左主列内容区：记日志快捷条 + 当前激活页签内容。
 *
 * 页签顺序按律师办案时的阅读习惯：概览（就绪度/材料/案件清单；档案卡归位右栏）→
 * 日志（大事记）→ 卷宗 → 证据 → 回传核对 → 文书模板。
 */
export function CaseDetailTabs({
  tab,
  caseId,
  raw,
  onChanged,
  logOpen,
  onLogClose,
  onOpenAttachment,
  onOpenFile,
  selectedSubpath,
  onFolderMutated,
}: {
  tab: CaseDetailTab
  caseId: number
  raw: CaseListItem
  /** 任何写操作后刷新案件本体 / 合同 / 同项目案件 */
  onChanged: () => void
  logOpen: boolean
  onLogClose: () => void
  onOpenAttachment: (mediaUrl: string) => void | Promise<void>
  onOpenFile: (f: { subpath: string; name: string; size?: number; modified_at?: string }) => void
  selectedSubpath: string | null
  onFolderMutated: (e: FolderEntryMutation) => void
}) {
  const capture = caseLogCapture(caseId)
  return (
    <div className="space-y-3">
      {logOpen && (
        <div className="rounded-panel border border-border bg-card px-4 py-3">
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

      {tab === 'overview' && <CaseOverviewTab raw={raw} caseId={caseId} />}
      {tab === 'logs' && (
        <section className="rounded-panel border border-border bg-card">
          <CaseLogsPanel raw={raw} onOpenAttachment={onOpenAttachment} onChanged={onChanged} />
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
        <section className="rounded-panel border border-border bg-card px-4 py-4 max-[680px]:px-3 max-[680px]:py-3">
          <EvidenceCasePanel caseId={caseId} />
        </section>
      )}
      {tab === 'verify' && <CaseVerifyCard caseId={caseId} standalone />}
      {tab === 'templates' && <CaseTemplatesCard caseId={caseId} raw={raw} />}
    </div>
  )
}
