import { useCallback, useEffect, useState } from 'react'
import { ChevronLeft } from 'lucide-react'

import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { cn } from '@/lib/utils'

import { ArchiveChecklistPanel } from './ArchiveChecklistPanel'
import { ArchiveFolderSyncDialog } from './ArchiveFolderSyncDialog'
import { ArchiveTemplatePreviewDialog } from './ArchiveTemplatePreviewDialog'
import { DemoScanReplay } from './DemoScanReplay'
import { EMPTY_SCAN_FILED, type ScanFiledState } from './scan-replay'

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

/**
 * 侧栏收放动画时长（毫秒）。JS 里那个「动画结束后卸载内容」的定时器与 CSS 过渡
 * **必须同源**：两处各写一个数字，改一个漏一个就会出现「内容先没、框还在」的抖动。
 */
const RAIL_ANIM_MS = 300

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
  /**
   * 收起动画期间**继续渲染上一份预览**，动画结束才卸载。
   *
   * 不这么做的话：点「收起预览」→ 内容瞬间消失、侧栏再慢慢收窄，看起来像闪了一下。
   * 这里让 `open`（动画开关）与 `displayPane`（内容）分开：延时 300ms 与过渡同长。
   */
  const [displayPane, setDisplayPane] = useState<Pane>(null)
  const railOpen = pane != null
  useEffect(() => {
    if (pane) {
      setDisplayPane(pane)
      return
    }
    const t = window.setTimeout(() => setDisplayPane(null), RAIL_ANIM_MS)
    return () => window.clearTimeout(t)
  }, [pane])
  /**
   * 演示「扫描回放」的归位结果：交给清单去长出来（材料行、变绿、进度）。
   *
   * 为什么放在这里：回放面板与清单是同一个容器里的**兄弟**（面板在上、清单在下），
   * 归位结果要同时影响两边，只能提上来。为什么不让回放面板直接改清单查询：
   * 那是服务端数据，演出**不写库**（关掉工作台就没了），只能叠一层只读的显示态。
   */
  const [scanFiled, setScanFiled] = useState<ScanFiledState>(EMPTY_SCAN_FILED)
  /** 引用要稳：回放那边按引用比较决定要不要回调（每次渲染传新函数会变成每帧 setState） */
  const onScanFiled = useCallback((state: ScanFiledState) => setScanFiled(state), [])
  // 关掉 / 切走演示开关就清空：下次打开不该还挂着上一场扫出来的那份材料
  useEffect(() => {
    if (!open || !scanReplay) setScanFiled(EMPTY_SCAN_FILED)
  }, [open, scanReplay])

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
            <ArchiveChecklistPanel
              contractId={contractId}
              onArchived={onArchived}
              wide
              scanFiledByItemNo={scanReplay ? scanFiled.byItemNo : null}
              scanStrip={scanReplay ? <DemoScanReplay enabled onFiled={onScanFiled} /> : null}
              onRequestSync={() => setPane({ kind: 'sync' })}
              onPreviewTemplate={(it) => setPane({ kind: 'template', name: it.name, template: it.template })}
            />
          </div>

          {/*
            右：**只在预览时占位**。收起不是「消失」，是收窄 —— 所以这个元素常驻 DOM：
            · 宽容器（≥900px）：定宽侧栏，`width` 0 ↔ 380 过渡；
            · 窄容器（单栏竖排）：整块高度用 `max-height` 收放（内层 min-h 只在展开时给，
              否则 min-height 会顶住 max-height，永远收不回去）。
            两处都配 `overflow-hidden` + 内容淡入淡出，收/放都跟手。
          */}
          <aside
            aria-hidden={!railOpen}
            className={cn(
              'order-1 flex flex-none flex-col overflow-hidden border-border-light',
              'transition-[width,max-height] duration-300 ease-out motion-reduce:transition-none',
              '@[900px]:order-2 @[900px]:max-h-none @[900px]:border-l',
              railOpen
                ? 'max-h-[calc(60vh+56px)] border-b opacity-100 @[900px]:w-[380px] @[900px]:border-b-0'
                : 'max-h-0 border-b-0 opacity-0 @[900px]:w-0 @[900px]:border-l-0',
            )}
          >
            <div
              className={cn(
                'flex min-h-0 flex-1 flex-col transition-opacity duration-200 motion-reduce:transition-none',
                railOpen ? 'opacity-100' : 'opacity-0',
              )}
            >
              <button
                type="button"
                tabIndex={railOpen ? 0 : -1}
                onClick={() => setPane(null)}
                className="flex flex-none items-center gap-1 border-b border-border-light px-3 py-2 text-[11.5px] text-muted-foreground transition-colors hover:text-foreground"
              >
                <ChevronLeft className="size-3.5" aria-hidden />
                收起预览
              </button>
              {/* 内嵌面板自己有 `h-full` 滚动区：窄容器没有确定高度，展开时给一个 60vh 下限免得被压成一条 */}
              <div
                className={cn(
                  'overflow-hidden @[900px]:min-h-0 @[900px]:flex-1',
                  railOpen ? 'min-h-[60vh]' : 'min-h-0',
                )}
              >
                {displayPane?.kind === 'template' && (
                  <ArchiveTemplatePreviewDialog
                    inline
                    open
                    onOpenChange={() => setPane(null)}
                    contractId={contractId}
                    itemName={displayPane.name}
                    templateSubtype={displayPane.template}
                  />
                )}
                {displayPane?.kind === 'sync' && (
                  <ArchiveFolderSyncDialog inline open onOpenChange={() => setPane(null)} contractId={contractId} />
                )}
              </div>
            </div>
          </aside>
        </div>
      </DialogContent>
    </Dialog>
  )
}
