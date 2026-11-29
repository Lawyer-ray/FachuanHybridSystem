import { FileText, GripVertical, Loader2, Trash2 } from 'lucide-react'

import { cn } from '@/lib/utils'

import type { ArchiveMaterial } from '../../../api'
import { dragPropsFor, useArchiveDnd } from './archive-dnd'

/**
 * 一条归档材料（清单项的子项）。**可拖**：
 * 拖到同项内另一位 = 排序；拖到另一项上 = 移动过去。
 *
 * 拖拽 props 来自 `ArchiveDnd` 的 reducer（见那个文件的取舍说明）。这里只做三件事：
 * 报告「我被拖了」「我悬在第几位」，以及自己被拖时降透明度——**落点提示用一条
 * 插入线**而不是整行高亮，50 条材料里整行高亮会分不清是「替换」还是「插入」。
 */
export function ArchiveMaterialRow({
  material,
  code,
  index,
  busy,
  onPreview,
  onRequestDelete,
}: {
  material: ArchiveMaterial
  /** 所属清单项 code（拖拽要有「从哪来」才能判断是排序还是移动） */
  code: string
  /** 在所属清单项内的序号（0 基） */
  index: number
  busy: string | null
  onPreview: () => void
  /** 删除走确认弹窗（React 状态驱动的 AlertDialog，不是 window.confirm） */
  onRequestDelete: () => void
}) {
  const dnd = useArchiveDnd()
  const dragging = dnd.state.dragging?.materialId === material.id
  const deleting = busy === `delete:${material.id}`
  const dropBefore = dnd.state.target?.code === code && dnd.state.target.index === index && !dragging

  return (
    <li
      {...dragPropsFor(dnd, material, code, index)}
      className={cn(
        'group relative flex items-center gap-1.5 rounded-[6px] px-1 py-[1px]',
        dragging ? 'opacity-40' : 'hover:bg-secondary/70',
      )}
    >
      {/* 插入线只画左侧 40%：横跨整行会压在材料名上（旧版就是那样，看着像划掉了一行） */}
      {dropBefore && <span className="absolute top-0 left-1 h-[2px] w-[40%] rounded-full bg-foreground" aria-hidden />}
      {/* 手柄只在 hover / 拖动时出现：常显会让每行前面多两根竖线，一整屏下来很吵 */}
      <GripVertical
        className={cn(
          'size-[11px] flex-none cursor-grab text-muted-foreground/40 transition-opacity',
          dragging ? 'opacity-100' : 'opacity-0 group-hover:opacity-100',
        )}
        aria-hidden
      />
      <FileText className="size-[11px] flex-none text-muted-foreground/70" aria-hidden />
      <button
        type="button"
        className="min-w-0 flex-1 truncate text-left text-[11px] leading-[1.5] text-secondary-foreground transition-colors hover:text-foreground hover:underline"
        title={`预览 ${material.original_filename}`}
        onClick={onPreview}
      >
        {material.original_filename}
      </button>
      <span className="flex-none text-[10px] text-muted-foreground/80">{material.source_label}</span>
      <button
        type="button"
        className="flex-none text-muted-foreground/50 transition-colors hover:text-status-red disabled:opacity-40"
        title={`删除 ${material.original_filename}`}
        disabled={deleting}
        onClick={onRequestDelete}
      >
        {deleting ? <Loader2 className="size-[11px] animate-spin" aria-hidden /> : <Trash2 className="size-[11px]" aria-hidden />}
      </button>
    </li>
  )
}
