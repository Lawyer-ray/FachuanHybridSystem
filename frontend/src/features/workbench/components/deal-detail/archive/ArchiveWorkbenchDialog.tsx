import { useState } from 'react'
import { ChevronLeft } from 'lucide-react'

import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'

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
/**
 * 右栏只承载**预览**：模板替换词预览 / 从合同文件夹同步。
 *
 * 原来还有一个 `summary`（进度 + 缺口 + 确认归档），默认常驻 380px 侧栏——
 * 而它写的「8/15、必填齐备」清单头部本来就有，**不预览时整条侧栏是空的**
 * （2026-12-03 用户实指：「留空一点用都没有」）。现在默认 `null`：不开预览就不占位，
 * 确认归档挪到工具栏右端常驻。
 */
type Pane = { kind: 'template'; name: string; template: string } | { kind: 'sync' } | null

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
  const [pane, setPane] = useState<Pane>(null)
  /** 只为了让「扫描回放」拿到总项数（演示用；产品路径不渲染它） */
  const q = useArchiveChecklist(contractId, open && scanReplay)

  return (
    <Dialog
      open={open}
      onOpenChange={(v) => {
        if (!v) setPane(null)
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
            {/* 演示演出：先看见清单，再看见缺的几项是怎么被扫描补齐的（原来挂在摘要侧栏） */}
            {q.data && <DemoScanReplay enabled={scanReplay} totalItems={q.data.total_count} />}
            <ArchiveChecklistPanel
              contractId={contractId}
              onArchived={onArchived}
              wide
              onRequestSync={() => setPane({ kind: 'sync' })}
              onPreviewTemplate={(it) => setPane({ kind: 'template', name: it.name, template: it.template })}
            />
          </div>

          {/* 右：**只在预览时出现**（模板替换词 / 文件夹同步）。不预览就一点都不占位。 */}
          {pane && (
            <aside className="order-1 flex flex-none flex-col border-b border-border-light duration-200 animate-in fade-in slide-in-from-right-2 @[900px]:order-2 @[900px]:w-[380px] @[900px]:border-b-0 @[900px]:border-l">
              <button
                type="button"
                onClick={() => setPane(null)}
                className="flex flex-none items-center gap-1 border-b border-border-light px-3 py-2 text-[11.5px] text-muted-foreground transition-colors hover:text-foreground"
              >
                <ChevronLeft className="size-3.5" aria-hidden />
                收起预览
              </button>
              {/* 内嵌面板自己有 `h-full` 滚动区：窄容器没有确定高度，给一个 60vh 下限免得被压成一条 */}
              <div className="min-h-[60vh] overflow-hidden @[900px]:min-h-0 @[900px]:flex-1">
                {pane.kind === 'template' ? (
                  <ArchiveTemplatePreviewDialog
                    inline
                    open
                    onOpenChange={() => setPane(null)}
                    contractId={contractId}
                    itemName={pane.name}
                    templateSubtype={pane.template}
                  />
                ) : (
                  <ArchiveFolderSyncDialog
                    inline
                    open
                    onOpenChange={() => setPane(null)}
                    contractId={contractId}
                  />
                )}
              </div>
            </aside>
          )}
        </div>
      </DialogContent>
    </Dialog>
  )
}
