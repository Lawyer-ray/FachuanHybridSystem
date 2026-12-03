import { FolderInput, Globe, Loader2, MoreHorizontal, Send, Sparkles, Trash2 } from 'lucide-react'

import { cn } from '@/lib/utils'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'

/**
 * 归档清单的批量动作条（对标 admin `.ac-toolbar`，但**做了主次分层**）。
 *
 * ═══ 为什么不再七连排 ═══
 * admin 那排是 7 个同尺寸按钮，一眼看去没有主次：律师真正天天点的只有前两个
 * （生成归档文件夹 / 从合同文件夹同步），其余是「偶尔补一次」的动作。
 * 所以这里：
 * - **常驻 3 个**：生成归档文件夹（主，实心）+ 从合同文件夹同步 + 提交归档到 OA（次，描边）；
 *   第三个是这条链路的终点（把 Final PDF 交给律所 OA），且**只在本次真的生成了 Final PDF
 *   之后才可用**（`canSubmitOA`）；不可用的原因写在它下面那条产物条里，不由按钮自己解释；
 * - **收进「⋯」**：同步案件材料 / A4 缩放 / 学习分类规则 / 打开 OA / 清空材料；
 * - 清空材料在菜单里单独一段、红字——它和「生成」长得一样是危险的。
 *
 * 「精简」开关不属于动作，挪到进度那一行（它改的是**看得见多少**，不是做什么）。
 */
export function ArchiveToolbar({
  busy,
  onGenerateFolder,
  onOpenSync,
  onSubmitOA,
  canSubmitOA,
  oaRunning,
  onOpenMatchMap,
  onSyncCaseMaterials,
  onResetResync,
  onScaleA4,
  onLearnRules,
  onExportRules,
  onOpenOA,
  onRequestClearAll,
  canArchive,
  archiveHint,
  onConfirmArchive,
}: {
  busy: string | null
  onGenerateFolder: () => void
  onOpenSync: () => void
  /** 把 Final PDF 提交到律所 OA（全自动，轮询会话，不弹浏览器） */
  onSubmitOA: () => void
  /** 本次生成真的产出了「5-Final案卷材料」才为 true */
  canSubmitOA: boolean
  /** OA 会话还在跑（提交中 / 轮询中）：按钮转圈并禁用，允许再点会建出第二个会话 */
  oaRunning: boolean
  /** 同步前看映射（案件材料 → 归档项），确认后才真写 */
  onOpenMatchMap: () => void
  onSyncCaseMaterials: () => void
  /** 重置并重新同步：清掉按案件材料同步的旧条目再整批重建（admin 同名动作） */
  onResetResync: () => void
  onScaleA4: () => void
  onLearnRules: () => void
  /** 把学到的分类规则导出成数据文件（全局，仅管理员） */
  onExportRules: () => void
  onOpenOA: () => void
  onRequestClearAll: () => void
  /** 确认归档（终局动作）：右端主按钮，缺项时禁用并把原因挂 tooltip */
  canArchive: boolean
  archiveHint?: string
  onConfirmArchive: () => void
}) {
  return (
    // flex-wrap：清单窄到放不下这几个按钮时**换行**，而不是把按钮压到按字竖排（按钮标签不可读）
    <div className="flex flex-wrap items-center gap-1.5 border-b border-border-light px-3.5 py-2">
      <PrimaryButton running={busy === 'generate'} onClick={onGenerateFolder}>
        生成归档文件夹
      </PrimaryButton>

      {/* 主次分层照 admin：**主按钮靠左，次要动作整组靠右**，中间留白。
          原来三个按钮挤在左边、右边只有「确认归档」，视线从左扫到右要跨过一整片空白，
          看不出「哪些是日常动作、哪些是收尾动作」（用户实指 admin 更干净）。 */}
      <span className="flex-1" />

      <SecondaryButton running={busy === 'sync-folder'} onClick={onOpenSync} icon={<FolderInput className="size-[11px]" />}>
        从合同文件夹同步
      </SecondaryButton>
      <SecondaryButton
        running={oaRunning}
        disabled={!canSubmitOA}
        onClick={onSubmitOA}
        icon={<Send className="size-[11px]" />}
        title={
          canSubmitOA
            ? '把「5-Final案卷材料」提交到律所 OA 的案件业务卷宗（后台跑，不弹浏览器）'
            : '先生成归档文件夹：只有产出了「5-Final案卷材料」才能提交'
        }
      >
        提交归档到 OA
      </SecondaryButton>

      {/* 终局动作放右端：它原来是右侧「归档准入」侧栏的底部按钮，而那条侧栏在
          不预览时整条都是空的（2026-12-03 用户实指）——概览信息清单头部已经有了，
          真正需要常驻的只有这一个按钮。 */}
      <span className="flex-none" title={canArchive ? '确认归档这个项目（不可逆）' : archiveHint}>
        <PrimaryButton running={false} disabled={!canArchive} onClick={onConfirmArchive}>
          确认归档
        </PrimaryButton>
      </span>

      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <button
            type="button"
            aria-label="更多归档动作"
            className="grid size-[26px] place-items-center rounded-[6px] text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground data-[state=open]:bg-secondary data-[state=open]:text-foreground"
          >
            <MoreHorizontal className="size-4" aria-hidden />
          </button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" className="w-[196px]">
          <DropdownMenuLabel className="text-[10.5px] font-[650] tracking-[0.05em] text-muted-foreground/80">
            材料
          </DropdownMenuLabel>
          <MenuItem running={busy === 'sync'} onClick={onOpenMatchMap}>
            同步案件材料…（先看映射）
          </MenuItem>
          <MenuItem running={busy === 'sync'} onClick={onSyncCaseMaterials}>
            直接同步案件材料
          </MenuItem>
          <MenuItem running={busy === 'reset-resync'} onClick={onResetResync}>
            重置并重新同步
          </MenuItem>
          <MenuItem running={busy === 'a4'} onClick={onScaleA4}>
            A4 缩放
          </MenuItem>
          <DropdownMenuSeparator />
          <DropdownMenuLabel className="text-[10.5px] font-[650] tracking-[0.05em] text-muted-foreground/80">
            其他
          </DropdownMenuLabel>
          <MenuItem running={busy === 'learn-rules'} onClick={onLearnRules} icon={<Sparkles className="size-3" />}>
            学习分类规则
          </MenuItem>
          <MenuItem running={busy === 'export-rules'} onClick={onExportRules} icon={<Sparkles className="size-3" />}>
            导出分类规则
          </MenuItem>
          <MenuItem running={busy === 'open-oa'} onClick={onOpenOA} icon={<Globe className="size-3" />}>
            打开 OA 归档页
          </MenuItem>
          <DropdownMenuSeparator />
          <DropdownMenuItem
            onSelect={onRequestClearAll}
            className="gap-1.5 text-[12px] text-status-red focus:bg-status-red-bg focus:text-status-red"
          >
            <Trash2 className="size-3" aria-hidden />
            清空全部材料…
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
    </div>
  )
}

function PrimaryButton({
  running,
  disabled,
  onClick,
  children,
}: {
  running: boolean
  /** 额外禁用（例如必填项没齐时的「确认归档」）；原因由外层 title 说 */
  disabled?: boolean
  onClick: () => void
  children: React.ReactNode
}) {
  return (
    <button
      type="button"
      disabled={running || disabled}
      onClick={onClick}
      className="inline-flex h-[26px] items-center gap-1 rounded-[6px] bg-foreground px-2.5 text-[11.5px] font-[600] whitespace-nowrap text-background transition-opacity hover:opacity-85 disabled:cursor-not-allowed disabled:opacity-55"
    >
      {running && <Loader2 className="size-[11px] animate-spin" aria-hidden />}
      {children}
    </button>
  )
}

function SecondaryButton({
  running,
  disabled = false,
  title,
  onClick,
  icon,
  children,
}: {
  running: boolean
  /** 条件不满足时**仍然渲染**、只降透明度（原因写在旁边，不由按钮自己扛） */
  disabled?: boolean
  title?: string
  onClick: () => void
  icon?: React.ReactNode
  children: React.ReactNode
}) {
  return (
    <button
      type="button"
      disabled={running || disabled}
      title={title}
      onClick={onClick}
      className={cn(
        'inline-flex h-[26px] items-center gap-1 rounded-[6px] border border-border bg-card px-2.5 text-[11.5px] font-[550] whitespace-nowrap text-secondary-foreground transition-colors hover:border-input hover:bg-secondary disabled:cursor-not-allowed disabled:opacity-55',
      )}
    >
      {running ? <Loader2 className="size-[11px] animate-spin" aria-hidden /> : icon}
      {children}
    </button>
  )
}

function MenuItem({
  running,
  onClick,
  icon,
  children,
}: {
  running: boolean
  onClick: () => void
  icon?: React.ReactNode
  children: React.ReactNode
}) {
  return (
    <DropdownMenuItem onSelect={onClick} disabled={running} className="gap-1.5 text-[12px]">
      {running ? <Loader2 className="size-3 animate-spin" aria-hidden /> : icon}
      {children}
    </DropdownMenuItem>
  )
}
