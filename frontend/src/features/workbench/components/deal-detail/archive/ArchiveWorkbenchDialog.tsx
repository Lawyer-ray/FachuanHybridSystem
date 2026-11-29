import { useState } from 'react'
import { ChevronLeft } from 'lucide-react'

import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { cn } from '@/lib/utils'

import { ActionButton } from '../ui'
import { ArchiveConfirmDialog } from '../ArchiveConfirmDialog'
import { ArchiveChecklistPanel } from './ArchiveChecklistPanel'
import { ArchiveFolderSyncDialog } from './ArchiveFolderSyncDialog'
import { ArchiveTemplatePreviewDialog } from './ArchiveTemplatePreviewDialog'
import { useArchiveChecklist } from './use-archive-checklist'

/**
 * 归档**工作台**：左清单 + 右详情（主从），不再叠弹窗。
 *
 * ═══ 为什么是两栏 ═══
 * 归档清单是 15~20 行的**长列表**，每行还要挂材料名、来源、多个动作。塞进单栏 980px 时，
 * 右边一大片空白、每行却被挤成两行文字——宽度没用上，长度还翻倍。
 * 现在：左栏（1fr）放清单，右栏（380px）放「进度 / 缺口 / 确认归档」，滚动各管各的。
 *
 * ═══ 为什么预览不再弹第二个 Dialog ═══
 * 工作台本身就是 Dialog；在它上面再开 Dialog 是 **modal-on-modal**：
 * 两层遮罩、Esc 先关内层、焦点陷阱互相抢、回到工作台还要再点一次关闭。
 * 替换词预览 / 文件夹同步都改成**右栏主从切换**（点清单项 → 右栏换成该面板 → 「返回」回摘要）。
 *
 * 用 Dialog 而不是独立路由：不新增 URL、不碰 router 测试、关掉就回项目页；
 * 将来要深链（分享某项目的归档）再加 `/projects/:id/archive` 把这组件整块搬过去。
 */
type Pane = { kind: 'summary' } | { kind: 'template'; name: string; template: string } | { kind: 'sync' }

export function ArchiveWorkbenchDialog({
  open,
  onOpenChange,
  contractId,
  contractName,
  onArchived,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  contractId: number
  contractName?: string
  onArchived: () => void
}) {
  const [pane, setPane] = useState<Pane>({ kind: 'summary' })
  const q = useArchiveChecklist(contractId, open)
  const [askArchive, setAskArchive] = useState(false)

  const missingRequired =
    q.data?.items.filter((i) => i.required && !i.completed && i.template == null) ?? []
  const ready = q.data != null && missingRequired.length === 0

  return (
    <Dialog
      open={open}
      onOpenChange={(v) => {
        if (!v) setPane({ kind: 'summary' })
        onOpenChange(v)
      }}
    >
      <DialogContent className="flex h-[90vh] w-[min(1180px,94vw)] max-w-none flex-col gap-0 p-0">
        <DialogHeader className="flex-none border-b border-border-light px-5 py-3">
          <DialogTitle className="text-[15px]">归档工作台</DialogTitle>
          <DialogDescription className="text-[11.5px] leading-[1.6]">
            {contractName || `合同 #${contractId}`} · 左栏逐项材料，右栏进度与确认
          </DialogDescription>
        </DialogHeader>

        <div className="flex min-h-0 flex-1">
          {/* 左：清单 */}
          <div className="min-w-0 flex-1 overflow-y-auto px-3 py-2">
            <ArchiveChecklistPanel
              contractId={contractId}
              onArchived={onArchived}
              wide
              onRequestSync={() => setPane({ kind: 'sync' })}
              onPreviewTemplate={(it) => setPane({ kind: 'template', name: it.name, template: it.template })}
            />
          </div>

          {/* 右：主从详情 */}
          <aside className="flex w-[380px] flex-none flex-col border-l border-border-light">
            {pane.kind === 'summary' ? (
              <div className="flex min-h-0 flex-1 flex-col">
                <div className="flex-1 overflow-y-auto px-4 py-3">
                  <p className="text-[10.5px] font-[700] tracking-[0.05em] text-muted-foreground/80">归档准入</p>
                  <div className="mt-2 flex items-center gap-2">
                    <div className="h-[3px] min-w-0 flex-1 overflow-hidden rounded-full bg-secondary">
                      <div
                        className="h-full rounded-full bg-foreground transition-[width]"
                        style={{ width: `${Math.max(0, Math.min(100, q.data?.completion_percentage ?? 0))}%` }}
                      />
                    </div>
                    <span className="flex-none text-[10.5px] text-muted-foreground tabular-nums">
                      {q.data?.completed_count ?? 0}/{q.data?.total_count ?? 0}
                    </span>
                  </div>

                  {q.isPending && <p className="mt-2 text-[11.5px] text-muted-foreground">清单读取中…</p>}
                  {q.isError && <p className="mt-2 text-[11.5px] text-status-yellow">归档清单读取失败</p>}

                  {q.data && (
                    <div className="mt-3">
                      <p
                        className={cn(
                          'text-[11.5px] leading-[1.6]',
                          missingRequired.length ? 'text-status-yellow' : 'text-muted-foreground',
                        )}
                      >
                        {missingRequired.length
                          ? `还差 ${missingRequired.length} 项必填`
                          : '必填案卷齐备，可以归档'}
                      </p>
                      {missingRequired.length > 0 && (
                        <ul className="mt-1.5 flex flex-col gap-1">
                          {missingRequired.map((i) => (
                            <li key={i.code} className="flex items-start gap-1.5 text-[11px] leading-[1.5] text-muted-foreground">
                              <span className="mt-[5px] size-[3px] flex-none rounded-full bg-status-yellow" aria-hidden />
                              <span className="min-w-0">{i.name}</span>
                            </li>
                          ))}
                        </ul>
                      )}
                    </div>
                  )}

                  <p className="mt-4 border-t border-border-light pt-3 text-[11px] leading-[1.65] text-muted-foreground/85">
                    归档会把项目状态改为「已归档」，名下在办案件一并结案；改回「在办」不会重开。
                  </p>
                </div>
                <div className="flex flex-none items-center gap-2 border-t border-border-light px-4 py-2.5">
                  <span className="flex-1" />
                  <ActionButton
                    dark
                    disabled={!ready}
                    title={ready ? '确认归档这个项目（不可逆）' : `必填案卷还缺 ${missingRequired.length} 项`}
                    onClick={() => setAskArchive(true)}
                  >
                    确认归档
                  </ActionButton>
                </div>
              </div>
            ) : (
              <>
                <button
                  type="button"
                  onClick={() => setPane({ kind: 'summary' })}
                  className="flex flex-none items-center gap-1 border-b border-border-light px-3 py-2 text-[11.5px] text-muted-foreground transition-colors hover:text-foreground"
                >
                  <ChevronLeft className="size-3.5" aria-hidden />
                  返回归档摘要
                </button>
                <div className="min-h-0 flex-1 overflow-hidden">
                  {pane.kind === 'template' ? (
                    <ArchiveTemplatePreviewDialog
                      inline
                      open
                      onOpenChange={() => setPane({ kind: 'summary' })}
                      contractId={contractId}
                      itemName={pane.name}
                      templateSubtype={pane.template}
                    />
                  ) : (
                    <ArchiveFolderSyncDialog
                      inline
                      open
                      onOpenChange={() => setPane({ kind: 'summary' })}
                      contractId={contractId}
                    />
                  )}
                </div>
              </>
            )}
          </aside>
        </div>
      </DialogContent>

      <ArchiveConfirmDialog
        open={askArchive}
        onOpenChange={setAskArchive}
        contractId={contractId}
        onArchived={() => {
          setAskArchive(false)
          onArchived()
        }}
      />
    </Dialog>
  )
}
