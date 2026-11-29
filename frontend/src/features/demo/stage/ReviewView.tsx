/**
 * 律师视角 · 复审台：三栏与真实 `ReviewWorkbenchPage` 一一对应
 * （左 AI 建议 → 中 OnlyOffice 画布 → 右助手/动作）。
 *
 * 左栏复用真实的 `RevisionRail`（内部是 `RevisionList`），中栏复用 `OfficeView`；
 * 右栏的动作卡承载「按 FBA §8 改写」「核验法条」「发送给客户」三个动作用例。
 */

import { Loader2, Send, Sparkles } from 'lucide-react'

import { OfficeView, type OfficeEditorHandle, type PluginBridgeMessage } from '@/components/shared/onlyoffice/OfficeView'

import type { EvidenceItem, RevisionFixture } from '../types'
import { DEMO_TARGETS as T } from '../types'
import { AssistantPanel, type AssistantMessage } from './components/AssistantPanel'
import { ContractCard } from './components/ContractCard'
import { ContractPreview } from './components/ContractPreview'
import { EvidencePanel } from './components/EvidencePanel'
import { RevisionRail } from './components/RevisionRail'
import { VerifyCard, type VerifyCardState } from './components/VerifyCard'

export type AiState = 'waiting' | 'running' | 'done'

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
  onSendClient,
  onFinalize,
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
  onSendClient: () => void
  onFinalize: () => void
  messages: AssistantMessage[]
  input: string
  onInput: (v: string) => void
  onSend: () => void
  streaming: boolean
  version: number
  evidence: EvidenceItem[] | null
}) {
  return (
    <main className="@container mx-auto flex h-[calc(100vh-84px)] max-w-[1500px] flex-col px-5 pt-4">
      <div className="mb-3 flex items-center gap-2 text-[11.5px] text-muted-foreground">
        <span className="font-semibold text-foreground">复审台</span>
        <span>/</span>
        <span className="truncate">{fileName}</span>
        <span className="ml-auto rounded-[5px] bg-secondary px-1.5 text-[10.5px]">客户来稿 · 待律师定稿</span>
      </div>

      <div className="grid min-h-0 flex-1 grid-cols-1 overflow-hidden rounded-[12px] border border-border bg-card shadow-sm @min-[900px]:grid-cols-[290px_minmax(0,1fr)] @min-[1200px]:grid-cols-[290px_minmax(0,1fr)_340px]">
        <section className="min-h-0 overflow-hidden border-b border-border-light @min-[900px]:border-b-0 @min-[900px]:border-r">
          {aiState !== 'done' ? (
            <div data-demo={T.reviewProgress} className="flex h-full flex-col gap-3 px-4 py-4">
              <div className="flex items-center gap-2 text-[12.5px] font-semibold">
                <Loader2 className="size-3.5 animate-spin text-status-blue" />
                AI 正在审查
              </div>
              <ul className="space-y-2 text-[11.5px] text-muted-foreground">
                {['读取合同正文（中英对照）', '抽取 8 条条款与关键要素', '比对泰国法 playbook / FBA', '生成修订建议并排序'].map((s, i) => (
                  <li key={s} className="flex items-center gap-2">
                    <span className={i < 2 ? 'size-1.5 rounded-full bg-status-green' : 'size-1.5 animate-pulse rounded-full bg-status-blue'} />
                    {s}
                  </li>
                ))}
              </ul>
              <p className="mt-auto text-[10.5px] text-muted-foreground">演示数据：审查结果为样例，法源核验是真调。</p>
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
        </section>

        <section data-demo={T.reviewDoc} className="min-h-0 bg-[#f6f6f7]">
          <ContractCard
            fileName={fileName}
            status={docClosed ? '已定稿 · V2' : 'AI 初审 · 律师复审中'}
            saving={false}
            onSave={onFinalize}
          >
            {fallback || docClosed ? (
              <ContractPreview />
            ) : (
              <div className="h-full min-h-[420px]">
                <OfficeView
                  fileUrl={fileUrl}
                  fileName={fileName}
                  mode="edit"
                  demoActor="zhang"
                  onEditorReady={onEditorReady}
                  onPluginMessage={onPluginMessage}
                />
              </div>
            )}
          </ContractCard>
        </section>

        <section className="flex min-h-0 flex-col border-t border-border-light @min-[1200px]:border-t-0 @min-[1200px]:border-l">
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
              className="inline-flex h-8 w-full items-center justify-center gap-1.5 rounded-[7px] bg-foreground px-3 text-[12px] font-semibold text-background transition-opacity hover:opacity-85 disabled:opacity-50"
            >
              <Sparkles className="size-3.5" />
              {lawyerEdited ? '第 4 条已改写' : '按 FBA §8 改写第 4 条'}
            </button>
            <button
              type="button"
              data-demo={T.verifyBtn}
              onClick={onVerify}
              className="inline-flex h-8 w-full items-center justify-center gap-1.5 rounded-[7px] border border-border bg-card px-3 text-[12px] font-[550] text-secondary-foreground hover:bg-secondary"
            >
              核验《外商经营法》第 8 条
            </button>
            <VerifyCard state={verify} />
            <button
              type="button"
              data-demo={T.sendClient}
              onClick={onSendClient}
              disabled={!lawyerEdited}
              className="inline-flex h-8 w-full items-center justify-center gap-1.5 rounded-[7px] border border-status-blue/40 bg-status-blue-bg px-3 text-[12px] font-semibold text-status-blue hover:opacity-85 disabled:opacity-50"
            >
              <Send className="size-3.5" />
              发送修订稿给客户法务
            </button>
            {version >= 2 && (
              <div data-demo={T.versionCard} className="rounded-[7px] border border-status-green/30 bg-status-green-bg px-2.5 py-2 text-[11.5px] text-status-green">
                版本链：V1 客户来稿 → <b>V2 律师修订版</b>（{docClosed ? '已定稿' : '待保存'}）
              </div>
            )}
            {evidence && <EvidencePanel items={evidence} />}
          </div>
        </section>
      </div>
    </main>
  )
}
