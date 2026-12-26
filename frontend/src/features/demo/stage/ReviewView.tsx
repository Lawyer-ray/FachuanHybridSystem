/**
 * 律师视角 · 复审台：**按真实 `ReviewWorkbenchPage` 的页头 + 三栏排版**复刻。
 *
 * 页头：返回项目 / 合同复审 + 决策进度 / 编辑模式 / 版本链 / 保存定稿；
 * 三栏：左 AI 建议（真实 `RevisionList`）→ 中 OnlyOffice 画布 → 右助手与动作。
 * 与真实页的差别只在右栏多了两个演示动作（FBA 改写、法条核验）和样例数据。
 */

import { useState } from 'react'

import { ArrowLeft, FileText, GitBranch, Loader2, Sparkles } from 'lucide-react'

import { OfficeView, type OfficeEditorHandle, type PluginBridgeMessage } from '@/components/shared/onlyoffice/OfficeView'
import { progressText, type ReviewEditorMode } from '@/features/contract-review'

import type { EvidenceItem, RevisionFixture } from '../types'
import { DEMO_TARGETS as T } from '../types'
import { AssistantPanel, type AssistantMessage } from './components/AssistantPanel'
import { ContractPreview } from './components/ContractPreview'
import { EvidencePanel } from './components/EvidencePanel'
import { RevisionRail } from './components/RevisionRail'
import { VerifyCard, type VerifyCardState } from './components/VerifyCard'

export type AiState = 'waiting' | 'running' | 'done'

const MODES: Array<{ key: ReviewEditorMode; label: string }> = [
  { key: 'review', label: '锁定修订' },
  { key: 'view', label: '只读' },
  { key: 'edit', label: '完全编辑' },
]

export function ReviewView({
  aiState,
  revisions,
  busyId,
  onDecide,
  onLocate,
  fileUrl,
  fileName,
  fallback,
  docClosed,
  onEditorReady,
  onPluginMessage,
  verify,
  onVerify,
  onLawyerEdit,
  lawyerEdited,
  onFinalize,
  onBack,
  messages,
  input,
  onInput,
  onSend,
  streaming,
  version,
  evidence,
}: {
  aiState: AiState
  revisions: RevisionFixture[]
  busyId: string | null
  onDecide: (id: string, action: 'accept' | 'reject') => void
  onLocate: (id: string) => void
  fileUrl: string
  fileName: string
  fallback: boolean
  docClosed: boolean
  onEditorReady: (h: OfficeEditorHandle | null) => void
  onPluginMessage: (m: PluginBridgeMessage) => void
  verify: VerifyCardState
  onVerify: () => void
  onLawyerEdit: () => void
  lawyerEdited: boolean
  onFinalize: () => void
  onBack: () => void
  messages: AssistantMessage[]
  input: string
  onInput: (v: string) => void
  onSend: () => void
  streaming: boolean
  version: number
  evidence: EvidenceItem[] | null
}) {
  const [mode, setMode] = useState<ReviewEditorMode>('review')
  /** 版本链面板开合：与真实复审页一样「点开才看」，不占首屏 */
  const [showVersions, setShowVersions] = useState(false)
  const total = revisions.length
  const pending = revisions.filter((r) => r.status === 'pending').length

  return (
    <main className="@container mx-auto flex h-[calc(var(--app-vh)*100-var(--app-navbar-h))] max-w-[1600px] flex-col px-[22px] pb-4 pt-3">
      {/* 页头：与真实复审页同一套结构（返回 / 标题+进度 / 模式 / 版本链 / 保存定稿） */}
      <div className="flex flex-none items-center gap-3 pb-2.5">
        <button
          type="button"
          className="inline-flex h-[31px] items-center gap-1.5 rounded-card border border-border bg-card px-2.5 text-small font-[550] text-secondary-foreground transition-colors hover:bg-secondary"
          onClick={onBack}
        >
          <ArrowLeft className="size-3.5" />
          返回项目
        </button>
        <div className="min-w-0 flex-1">
          <h1 className="text-lead font-[650] tracking-[-0.01em]">合同复审</h1>
          <p className="mt-0.5 text-meta text-muted-foreground">
            {aiState === 'done' ? progressText(total, pending) : 'AI 正在生成修订建议…'}
          </p>
        </div>
        <div className="flex flex-none items-center gap-1.5">
          {MODES.map((m) => (
            <button
              key={m.key}
              type="button"
              onClick={() => setMode(m.key)}
              className={
                mode === m.key
                  ? 'h-[27px] rounded-ctl border border-foreground bg-foreground px-2.5 text-meta font-medium text-background transition-colors'
                  : 'h-[27px] rounded-ctl border border-border bg-card px-2.5 text-meta font-medium text-secondary-foreground transition-colors hover:bg-secondary'
              }
            >
              {m.label}
            </button>
          ))}
          <button
            type="button"
            aria-expanded={showVersions}
            onClick={() => setShowVersions((open) => !open)}
            className="inline-flex h-[31px] items-center gap-1.5 rounded-card border border-border bg-card px-2.5 text-small text-secondary-foreground transition-colors hover:bg-secondary"
          >
            <GitBranch className="size-3.5" />
            版本链
            <span className="rounded-tag bg-secondary px-1 text-micro">{version}</span>
          </button>
          <button
            type="button"
            data-demo={T.reviewFinalize}
            className="ml-1 h-[31px] rounded-card border border-foreground bg-foreground px-3.5 text-small font-semibold text-background transition-opacity hover:opacity-85"
            onClick={onFinalize}
          >
            保存定稿
          </button>
        </div>
      </div>

      {/* 三栏断点与真实复审页一致：≥1150 三栏 / ≥850 建议+画布 / 再窄只留画布 */}
      <div className="grid min-h-0 flex-1 grid-cols-1 overflow-hidden rounded-panel border border-border bg-card shadow-sm @min-[850px]:grid-cols-[260px_minmax(0,1fr)] @min-[1150px]:grid-cols-[290px_minmax(0,1fr)_320px]">
        <aside className="min-h-0 border-r border-border-light @max-[850px]:hidden">
          {aiState !== 'done' ? (
            <div data-demo={T.reviewProgress} className="flex h-full flex-col gap-3 px-4 py-4">
              <div className="flex items-center gap-2 text-small font-semibold">
                <Loader2 className="size-3.5 animate-spin text-status-blue" />
                AI 正在审查
              </div>
              <ul className="space-y-2 text-meta text-muted-foreground">
                {['读取合同正文（中英对照）', '抽取 8 条条款与关键要素', '比对泰国法 playbook / FBA', '生成修订建议并排序'].map((s, i) => (
                  <li key={s} className="flex items-center gap-2">
                    <span className={i < 2 ? 'size-1.5 rounded-full bg-status-green' : 'size-1.5 animate-pulse rounded-full bg-status-blue'} />
                    {s}
                  </li>
                ))}
              </ul>
              <p className="mt-auto text-micro text-muted-foreground">演示数据：审查结果为样例，法源核验是真调。</p>
            </div>
          ) : (
            <RevisionRail
              revisions={revisions}
              busyId={busyId}
              onDecide={(id, action) => onDecide(id, action)}
              onLocate={onLocate}
              demoIdOf={(rev) => `review-item-${rev.id.replace(/^r/, '')}`}
            />
          )}
        </aside>

        <div data-demo={T.reviewDoc} className="min-h-0 overflow-hidden bg-muted">
          {fallback || docClosed ? (
            <div className="flex h-full min-h-0 flex-col">
              <div className="flex h-9 flex-none items-center gap-2 border-b border-border-light bg-card px-3 text-small">
                <FileText className="size-3.5 text-muted-foreground" />
                <span className="truncate font-[550]">{fileName}</span>
                <span className="ml-auto flex-none text-meta text-muted-foreground">{docClosed ? 'V2 · 已定稿' : 'V1 · 客户来稿'}</span>
              </div>
              <div className="min-h-0 flex-1 overflow-auto">
                <ContractPreview />
              </div>
            </div>
          ) : (
            <OfficeView
              fileUrl={fileUrl}
              fileName={fileName}
              mode={mode}
              demoActor="zhang"
              onEditorReady={onEditorReady}
              onPluginMessage={onPluginMessage}
            />
          )}
        </div>

        <aside className="flex min-h-0 flex-col border-l border-border-light @max-[1150px]:hidden">
          <div className="min-h-0 flex-1">
            <AssistantPanel
              messages={messages}
              value={input}
              onChange={onInput}
              onSend={onSend}
              streaming={streaming}
            />
          </div>

          <div className="max-h-[52%] flex-none space-y-2 overflow-y-auto border-t border-border-light px-3.5 py-3">
            <button
              type="button"
              data-demo={T.lawyerEdit}
              onClick={onLawyerEdit}
              disabled={lawyerEdited}
              className="inline-flex h-8 w-full items-center justify-center gap-1.5 rounded-ctl bg-foreground px-3 text-small font-semibold text-background transition-opacity hover:opacity-85 disabled:opacity-50"
            >
              <Sparkles className="size-3.5" />
              {lawyerEdited ? '第 4 条已改写' : '按 FBA §8 改写第 4 条'}
            </button>
            <button
              type="button"
              data-demo={T.verifyBtn}
              onClick={onVerify}
              className="inline-flex h-8 w-full items-center justify-center gap-1.5 rounded-ctl border border-border bg-card px-3 text-small font-[550] text-secondary-foreground hover:bg-secondary"
            >
              核验《外商经营法》第 8 条
            </button>
            <VerifyCard state={verify} />
            {showVersions && (
              <div className="rounded-ctl border border-border bg-muted px-2.5 py-2 text-meta">
                <div className="flex items-center justify-between">
                  <span className="font-semibold text-secondary-foreground">版本链</span>
                  <button
                    type="button"
                    className="text-meta text-muted-foreground transition-colors hover:text-foreground"
                    onClick={() => setShowVersions(false)}
                  >
                    收起
                  </button>
                </div>
                <ol className="mt-1.5 space-y-1 text-muted-foreground">
                  <li>V1 客户来稿</li>
                  <li className={version >= 2 ? 'text-status-green-fg' : undefined}>
                    {version >= 2
                      ? `V2 律师修订版（${docClosed ? '已定稿' : '待保存'}）`
                      : '尚未定稿，暂无下一版'}
                  </li>
                </ol>
              </div>
            )}
            {version >= 2 && !showVersions && (
              <div data-demo={T.versionCard} className="rounded-ctl border border-status-green/30 bg-status-green-bg px-2.5 py-2 text-meta text-status-green-fg">
                版本链：V1 客户来稿 → <b>V2 律师修订版</b>（{docClosed ? '已定稿' : '待保存'}）
              </div>
            )}
            {evidence && <EvidencePanel items={evidence} />}
          </div>
        </aside>
      </div>
    </main>
  )
}
