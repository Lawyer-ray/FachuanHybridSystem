import { useRef, useState, type DragEvent, type ReactNode } from 'react'
import { toast } from 'sonner'

import { cn } from '@/lib/utils'

/** 共用的转圈图标（工具卡 busy 态都用它） */
export function Spinner() {
  return (
    <svg className="h-3.5 w-3.5 animate-spin" viewBox="0 0 24 24" fill="none" aria-hidden>
      <circle cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="3" opacity=".25" />
      <path d="M22 12a10 10 0 0 0-10-10" stroke="currentColor" strokeWidth="3" strokeLinecap="round" />
    </svg>
  )
}

/** 从 accept 串（".doc,.docx" 等）提取扩展名列表，供拖放过滤 */
function acceptExts(accept?: string): string[] {
  return (accept ?? '')
    .split(',')
    .map((s) => s.trim().toLowerCase())
    .filter((s) => s.startsWith('.'))
}

/** 整卡拖放处理：按 accept 过滤拖入文件，全部不匹配时提示 */
function useCardDrop(accept: string | undefined, onDropFiles: ((files: File[]) => void) | undefined) {
  const [dragOver, setDragOver] = useState(false)
  const depth = useRef(0)

  const handlers = onDropFiles
    ? {
        onDragEnter: (e: DragEvent) => {
          e.preventDefault()
          depth.current += 1
          setDragOver(true)
        },
        onDragOver: (e: DragEvent) => {
          e.preventDefault()
        },
        onDragLeave: (e: DragEvent) => {
          // 只在真正离开卡片（relatedTarget 不在卡片内）时熄灭高亮
          if (e.currentTarget.contains(e.relatedTarget as Node | null)) return
          depth.current = 0
          setDragOver(false)
        },
        onDrop: (e: DragEvent) => {
          e.preventDefault()
          depth.current = 0
          setDragOver(false)
          const files = Array.from(e.dataTransfer?.files ?? [])
          if (files.length === 0) return
          const exts = acceptExts(accept)
          const matched = exts.length === 0 ? files : files.filter((f) => exts.some((ext) => f.name.toLowerCase().endsWith(ext)))
          if (matched.length === 0) {
            toast.warning(`请拖入 ${exts.join(' / ')} 文件`)
            return
          }
          onDropFiles(matched)
        },
      }
    : {}

  return { dragOver, cardDragProps: handlers }
}

/** 工具卡外壳：图标 + 标题 + 内容区。
 *  headerExtra 放头部右侧小入口；给 dropAccept + onDropFiles 即成为拖放目标，
 *  拖文件悬停时整卡高亮（浏览器默认「丢上来就打开文件」由 ToolDock 全局拦截）。
 *
 *  title 收 ReactNode 而不是 string：合并卡（DocToolCard）把标题位让给了
 *  「要素式转换 / DOC 转 DOCX」切换器，标题不再是纯文本。
 *  testId 落成 data-testid，供 e2e 在首页一票文件输入框里精确定位某张卡。 */
export function ToolShell({
  icon,
  title,
  headerExtra,
  titleFullRow = false,
  dropAccept,
  onDropFiles,
  testId,
  children,
}: {
  icon: ReactNode
  title: ReactNode
  headerExtra?: ReactNode
  /** 卡片窄（四卡并排）时让标题整行下移：合并卡的标题是两段式切换器，一行放不下 */
  titleFullRow?: boolean
  dropAccept?: string
  onDropFiles?: (files: File[]) => void
  testId?: string
  children: ReactNode
}) {
  const { dragOver, cardDragProps } = useCardDrop(dropAccept, onDropFiles)
  return (
    // 窄卡紧凑样式由外层 cell 的 `@container` 驱动（ToolDock 每格一个容器）：卡片自身
    // 宽度 <280px 时 `@max-[280px]:` 收紧内边距 / 图标 / 副文案；`h-full` 保证并排时等高。
    <div
      {...cardDragProps}
      data-testid={testId}
      className={cn(
        'relative flex h-full flex-col rounded-panel border bg-secondary/30 p-[13px] transition-colors @max-[280px]:p-2',
        dragOver ? 'border-status-blue bg-status-blue-bg' : 'border-border',
      )}
    >
      {dragOver && (
        <div className="pointer-events-none absolute inset-0 z-10 flex items-center justify-center rounded-panel bg-background/70">
          <span className="rounded-card border border-status-blue/40 bg-status-blue-bg px-3 py-1.5 text-small font-semibold text-status-blue">
            松开以选择文件
          </span>
        </div>
      )}
      <div
        className={cn(
          'mb-[11px] flex items-center gap-2.5 @max-[280px]:mb-1.5 @max-[280px]:gap-1.5',
          titleFullRow && '@max-[280px]:flex-wrap @max-[280px]:gap-y-1',
        )}
      >
        <div className="flex h-7 w-7 flex-none items-center justify-center rounded-card border border-border bg-card text-secondary-foreground @max-[280px]:h-5 @max-[280px]:w-5">
          {icon}
        </div>
        <div
          className={cn(
            'min-w-0 flex-1',
            titleFullRow && '@max-[280px]:order-last @max-[280px]:basis-full',
          )}
        >
          <div className="text-small leading-[1.2] font-semibold">{title}</div>
        </div>
        {headerExtra ? <div className="flex-none @max-[280px]:ml-auto">{headerExtra}</div> : null}
      </div>
      {children}
    </div>
  )
}

/** 虚线文件选择框（要素式转换 / DOC 转 DOCX 共用） */
export function FilePicker({
  label,
  hint,
  accept,
  multiple,
  disabled,
  onPick,
}: {
  label: string
  hint: string
  accept: string
  multiple?: boolean
  disabled?: boolean
  onPick: (files: File[]) => void
}) {
  return (
    <label
      className={cn(
        'flex cursor-pointer items-center gap-2 rounded-card border border-dashed border-input bg-secondary/30 px-[9px] py-[6px] transition-colors hover:border-ring/40 hover:bg-card @max-[280px]:flex-col @max-[280px]:items-start @max-[280px]:gap-0.5 @max-[280px]:px-1.5 @max-[280px]:py-1',
        disabled && 'pointer-events-none opacity-60',
      )}
    >
      <input
        type="file"
        accept={accept}
        multiple={multiple}
        className="hidden"
        disabled={disabled}
        onChange={(e) => {
          onPick(Array.from(e.target.files ?? []))
          // 清空 value：连续选同一文件时浏览器不再派发 change
          e.target.value = ''
        }}
      />
      <span className="text-meta font-medium whitespace-nowrap text-secondary-foreground">{label}</span>
      <span className="min-w-0 max-w-full truncate text-micro text-muted-foreground @max-[280px]:line-clamp-2 @max-[280px]:whitespace-normal">{hint}</span>
    </label>
  )
}
