import { useState } from 'react'
import { ChevronLeft } from 'lucide-react'

import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { cn } from '@/lib/utils'

import { ActionButton } from '../ui'
import { ArchiveConfirmDialog } from '../ArchiveConfirmDialog'
import { ArchiveChecklistPanel } from './ArchiveChecklistPanel'
import { ArchiveFolderSyncDialog } from './ArchiveFolderSyncDialog'
import { ArchiveTemplatePreviewDialog } from './ArchiveTemplatePreviewDialog'
import { DemoScanReplay } from './DemoScanReplay'
import { useArchiveChecklist } from './use-archive-checklist'

/**
 * 归档**工作台**：左清单 + 右详情（主从），不再叠弹窗。
 *
 * ═══ 为什么是两栏 ═══
 * 归档清单是 15~20 行的**长列表**，每行还要挂材料名、来源、多个动作。塞进单栏 980px 时，
 * 右边一大片空白、每行却被挤成两行文字——宽度没用上，长度还翻倍。
 * 现在：左栏（1fr）放清单，右栏（380px）放「进度 / 缺口 / 确认归档」，滚动各管各的。
 *
 * ═══ 窄容器（笔记本分屏 / 小窗 / 手机）：不许「硬两栏」═══
 * 两栏是**容器宽度够**时的形态，不是所有宽度下的形态。右栏定宽 380px（`w-[380px] flex-none`）、
 * 左栏 `flex-1 min-w-0`——容器一旦不够宽，左栏就被挤到 min-content：每个中文标签按字竖排、
 * 「生成归档文件夹」被按钮自己截断，整个工作台等于不可用。两种触发都已实测：
 *   · 弹窗被 `sm:max-w-lg` 压到 512px（见下面对 `DialogContent` 的注释）→ 左栏 132px；
 *   · 窗口本身只有 600px（Orca 窄窗 / 分屏）→ 左栏约 180px。
 * 所以按**容器**（不是视口）断点 900px 切换：够宽 = 主从两栏（与原来一致）；不够宽 = 单栏竖排，
 * 且摘要（进度 / 缺口 / 确认归档）排到**上面**——清单有 15~20 行，把准入口放到它后面等于让人滚到底才看得见能不能归档。
 * 用容器查询而不是 `md:`/`lg:`：弹窗宽度是 `min(1180px, 94vw)`，视口断点算不出它到底还剩多少可用宽度。
 * 900px 这个值是按左侧最小可用宽度反推的：1180 − 380（右栏）= 800 是舒适区，
 * 再往下到 900 时左栏只剩约 520，行内「名称 + 两个标签 + 三个图标」刚好还占一行。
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
  scanReplay = false,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  contractId: number
  contractName?: string
  onArchived: () => void
  /**
   * 右栏「扫描导入」演出开关（演示深链 `?demoSection=archive` 才为 true，由外层判定）。
   * 默认 false：正常办案路径不渲染这一段，也不起任何定时器。
   */
  scanReplay?: boolean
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
      {/*
        两个写法都有代价，别“简化”：
        1) `@container` 挂在弹窗外壳、不是下面那行：容器查询**对容器元素自己不生效**（只对后代生效），
           挂在要写 `@[900px]:flex-row` 的那个 div 上，断点永远不会命中。
        2) `max-w-none` **必须配一个 `sm:max-w-none`**：`DialogContent` 默认带 `sm:max-w-lg`，
           tailwind-merge 按修饰符分组，**无前缀的 `max-w-*` 覆盖不掉 `sm:` 变体**；而 CSS 里
           `@media (min-width:40rem)` 里的 `.sm:max-w-lg` 又排在 `.max-w-none` 后面 → 实测（1280 视口）
           弹窗被压到 **512px**，左栏只剩 132px，整张清单按字竖排——就是 2026-11-29 的那个“UI 乱了”。
           全仓其他弹窗都写 `sm:max-w-[…]` 就是在绕这个坑（见 ConverterHistoryDialog 等）。
      */}
      <DialogContent className="@container flex h-[90vh] w-[min(1180px,94vw)] max-w-none flex-col gap-0 p-0 sm:max-w-none">
        <DialogHeader className="flex-none border-b border-border-light px-5 py-3">
          <DialogTitle className="text-[15px]">归档工作台</DialogTitle>
          <DialogDescription className="text-[11.5px] leading-[1.6]">
            {/* 不写「左栏/右栏」：窄容器会变成单栏竖排（见文件头），写死的方位词会跟着变成假话 */}
            {contractName || `合同 #${contractId}`} · 逐项核对材料，达标后确认归档
          </DialogDescription>
        </DialogHeader>

        {/* 窄 → 单栏整体滚动；≥900px → 两栏各自滚动（`@container` 让下面两条断点跟着弹窗宽度走） */}
        <div className="flex min-h-0 flex-1 flex-col overflow-y-auto @[900px]:flex-row @[900px]:overflow-hidden">
          {/* 左：清单（窄容器排到摘要**下面**：order-2；宽容器回到左侧 order-1） */}
          <div className="order-2 min-w-0 flex-1 px-3 py-2 @[900px]:order-1 @[900px]:overflow-y-auto">
            <ArchiveChecklistPanel
              contractId={contractId}
              onArchived={onArchived}
              wide
              onRequestSync={() => setPane({ kind: 'sync' })}
              onPreviewTemplate={(it) => setPane({ kind: 'template', name: it.name, template: it.template })}
            />
          </div>

          {/* 右：主从详情（窄容器 = 通栏 + 上边框的「首屏摘要」，宽容器 = 380px 定宽侧栏） */}
          <aside className="order-1 flex flex-none flex-col border-b border-border-light @[900px]:order-2 @[900px]:w-[380px] @[900px]:border-b-0 @[900px]:border-l">
            {pane.kind === 'summary' ? (
              <div className="flex flex-col @[900px]:min-h-0 @[900px]:flex-1">
                <div className="px-4 py-3 @[900px]:flex-1 @[900px]:overflow-y-auto">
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

                  {/* 演示演出排在准入摘要之后：先看见「还差几项」，再看见缺的这几项是怎么被扫描补齐的 */}
                  {q.data && <DemoScanReplay enabled={scanReplay} totalItems={q.data.total_count} />}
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
                {/* 内嵌面板自己有 `h-full` 滚动区：窄容器没有确定高度，给一个 60vh 下限免得被压成一条 */}
                <div className="min-h-[60vh] overflow-hidden @[900px]:min-h-0 @[900px]:flex-1">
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
