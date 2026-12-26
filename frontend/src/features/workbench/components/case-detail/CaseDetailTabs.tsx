import { QuickCapture } from '@/features/quick-capture'
import { EvidenceCasePanel } from '@/features/evidence'
import { CaseVerifyCard } from '@/features/material-prep'

import { caseLogCapture } from '../deal-detail/case-log-capture'
import type { FolderEntryMutation } from '../deal-detail/folder-tree-types'
import type { CaseListItem, ContractListItem } from '../../types'
import { CaseDetailFolder } from './CaseDetailFolder'
import { CaseLogsPanel } from './CaseLogsPanel'
import { CaseOverviewTab } from './CaseOverviewTab'
import { CaseTemplatesCard } from './CaseTemplatesCard'

import { CASE_DETAIL_TABS as TABS, type CaseDetailTab } from './tabs'

/**
 * 案件详情页的内容区：顶上一排**胶囊页签**（参考 new-litigation-visualization 的设计层 v2：
 * 无下划线、无外框面板，选中只换底色并加粗，gap 2px），下面是当前页签的内容。
 *
 * 页签顺序按律师办案时的阅读习惯：概览（就绪度/材料/利冲/基本信息）→ 日志（大事记）
 * → 卷宗 → 证据 → 回传核对 → 文书模板。项目页的案件卡把日志/文件夹/证据挤在卡片里的
 * 分段切换；独立页把每个页签摊成一整列，一屏只看一件事。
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
  onOpenAttachment: (mediaUrl: string) => void | Promise<void>
  onOpenFile: (f: { subpath: string; name: string; size?: number; modified_at?: string }) => void
  selectedSubpath: string | null
  onFolderMutated: (e: FolderEntryMutation) => void
}) {
  const capture = caseLogCapture(caseId)
  return (
    <div className="space-y-3">
      {/* 页签：单行胶囊按钮，窄屏横向滚动不换行（换行会打乱 tab 顺序与选中态视觉锚点）；
          role="tablist" 仅包裹 tab 按钮，「＋ 记日志」放在同排右侧或窄屏次行 */}
      <div className="flex flex-wrap items-center gap-2">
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
                'flex flex-none snap-start items-center rounded-card px-3 py-[5px] text-body whitespace-nowrap transition-colors pointer-coarse:min-h-11 max-[680px]:px-2.5 max-[680px]:py-1.5 ' +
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

      {tab === 'overview' && (
        <CaseOverviewTab raw={raw} contract={contract} caseId={caseId} onChanged={onChanged} />
      )}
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
