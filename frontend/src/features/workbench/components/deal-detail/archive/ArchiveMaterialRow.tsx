import { ArrowDown, ArrowUp, Eye, FileText, GripVertical, Loader2, MoveRight, Trash2 } from 'lucide-react'

import { cn } from '@/lib/utils'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuLabel,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'

import type { ArchiveA4Miss, ArchiveMaterial } from '../../../api'
import { dragPropsFor, useArchiveDnd } from './archive-dnd'

/**
 * 一条归档材料（清单项的子项）。**可拖**：
 * 拖到同项内另一位 = 排序；拖到另一项上 = 移动过去。
 *
 * 拖拽 props 来自 `ArchiveDnd` 的 reducer（见那个文件的取舍说明）。这里只做三件事：
 * 报告「我被拖了」「我悬在第几位」，以及自己被拖时降透明度——**落点提示用一条
 * 插入线**而不是整行高亮，50 条材料里整行高亮会分不清是「替换」还是「插入」。
 *
 * ═══ 右侧三列定宽（2026-12-03 用户实指「右边都没对齐」）═══
 * 来源（`自动生成` / `合同正本` / `发票` …）做成药丸并按 admin 的口径放在名称右边，
 * 但**列宽固定 52px、右对齐**：字数不同（2 字到 4 字）不固定就会把后面的预览 / 删除
 * 图标一行一个 x。预览 18px、删除 18px 也是定宽槽，所以同一块里各行的图标左右对齐。
 *
 * ═══ 为什么这里也有预览 ═══
 * admin 的子项行就有 `👁`，而名称本身也可点（点名称 = 同一个预览）。名称在窄屏会被
 * 截断成「4-案卷材料-节选-委…」，那颗眼睛是给「只想看一眼、不想找名字」的场景。
 */

export function ArchiveMaterialRow({
  material,
  code,
  index,
  busy,
  onPreview,
  onRequestDelete,
  onMoveUp,
  onMoveDown,
  canMoveUp = false,
  canMoveDown = false,
  onMoveToItem,
  moveTargets,
  a4,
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
  /** 触屏无拖拽：上移 / 下移是排序的替代入口（仅 pointer-coarse 显示） */
  onMoveUp?: () => void
  onMoveDown?: () => void
  canMoveUp?: boolean
  canMoveDown?: boolean
  /** 触屏无拖拽：跨项「移动到…」菜单（仅 pointer-coarse 显示；传给外层调 a.move） */
  onMoveToItem?: (targetCode: string) => void
  /** 可移动到的其他清单项（当前项已排除） */
  moveTargets?: ReadonlyArray<{ code: string; name: string }>
  /**
   * 这份材料「不是 A4」（A4 体检结果，只读）。挂一枚小签让人**在生成之前**就看见——
   * 生成卷宗时会自动缩进 A4 画布，但那是事后；这里管的是事前。
   */
  a4?: ArchiveA4Miss
}) {
  const dnd = useArchiveDnd()
  const dragging = dnd.state.dragging?.materialId === material.id
  const deleting = busy === `delete:${material.id}`
  const dropBefore = dnd.state.target?.code === code && dnd.state.target.index === index && !dragging

  return (
    <li
      {...dragPropsFor(dnd, material, code, index)}
      className={cn(
        'group relative flex items-center gap-1.5 rounded-tag px-1 py-[2px]',
        dragging ? 'opacity-40' : 'hover:bg-secondary/60',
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
        className="min-w-0 flex-1 truncate text-left text-meta leading-[1.5] text-secondary-foreground transition-colors hover:text-foreground hover:underline"
        title={`预览 ${material.original_filename}`}
        onClick={onPreview}
      >
        {material.original_filename}
      </button>
      {a4 && (
        <span
          className="flex-none rounded-tag border border-status-yellow/30 bg-status-yellow-bg px-1 text-micro leading-[1.6] whitespace-nowrap text-status-yellow-fg"
          title={
            a4.kind === 'docx'
              ? `这份 Word 的页面设置不是 A4（${a4.sizes.join('、')}）；生成卷宗时会自动缩成 A4`
              : `这份材料有 ${a4.non_a4_pages}/${a4.pages} 页不是 A4（${a4.sizes.join('、')}）；生成卷宗时会自动缩成 A4`
          }
        >
          非 A4
        </span>
      )}
      {/* 触屏排序：HTML5 拖拽在触屏不可用（手指无法触发 dragstart），
          给 pointer-coarse 两组上/下移按钮作等价入口；鼠澳端仍靠拖拽，不增冗余。 */}
      {onMoveUp && onMoveDown && (
        <span className="hidden flex-none items-center gap-0.5 pointer-coarse:flex">
          <button
            type="button"
            aria-label={`上移 ${material.original_filename}`}
            title="上移"
            disabled={!canMoveUp || deleting}
            onClick={onMoveUp}
            className="grid size-[26px] place-items-center rounded-tag text-muted-foreground/70 transition-colors hover:bg-secondary hover:text-foreground disabled:opacity-30"
          >
            <ArrowUp className="size-[13px]" aria-hidden />
          </button>
          <button
            type="button"
            aria-label={`下移 ${material.original_filename}`}
            title="下移"
            disabled={!canMoveDown || deleting}
            onClick={onMoveDown}
            className="grid size-[26px] place-items-center rounded-tag text-muted-foreground/70 transition-colors hover:bg-secondary hover:text-foreground disabled:opacity-30"
          >
            <ArrowDown className="size-[13px]" aria-hidden />
          </button>
        </span>
      )}
      {/* 跨项移动：拖拽到另一项在触屏不可用；「移动到…」子菜单列其他清单项。
          只给 pointer-coarse 显示（桌面端用拖拽），且无候选项时不渲染。 */}
      {onMoveToItem && moveTargets && moveTargets.length > 0 && (
        <span className="hidden flex-none items-center pointer-coarse:flex">
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <button
                type="button"
                aria-label={`移动到其他清单项 ${material.original_filename}`}
                title="移动到其他清单项"
                className="grid size-[26px] place-items-center rounded-tag text-muted-foreground/70 transition-colors hover:bg-secondary hover:text-foreground"
              >
                <MoveRight className="size-[13px]" aria-hidden />
              </button>
            </DropdownMenuTrigger>
            {/* z-[140]：菜单 portal 默认 z-[120] 低于弹窗基线 z-[130]，在归档工作台
                （Dialog）里会被 dialog-overlay 拦住点不到；抬到弹窗之上、toast 之下。 */}
            <DropdownMenuContent align="end" className="z-[140] max-h-[calc(var(--app-vh)*55)] w-[220px] overflow-y-auto">
              <DropdownMenuLabel className="text-meta text-muted-foreground">移动到…</DropdownMenuLabel>
              {moveTargets.map((t) => (
                <DropdownMenuItem
                  key={t.code}
                  aria-label={`移动到「${t.name}」`}
                  onClick={() => onMoveToItem(t.code)}
                >
                  <span className="min-w-0 truncate">{t.name}</span>
                </DropdownMenuItem>
              ))}
            </DropdownMenuContent>
          </DropdownMenu>
        </span>
      )}
      <span className="flex w-[52px] flex-none justify-end">
        <span className="rounded-tag border border-border-light bg-secondary px-1 text-micro leading-[1.6] whitespace-nowrap text-muted-foreground">
          {material.source_label}
        </span>
      </span>
      <span className="grid size-[18px] flex-none place-items-center">
        <button
          type="button"
          aria-label={`预览 ${material.original_filename}`}
          title={`预览 ${material.original_filename}`}
          className="grid size-[18px] place-items-center rounded-tag text-muted-foreground/60 transition-colors hover:bg-secondary hover:text-foreground"
          onClick={onPreview}
        >
          <Eye className="size-[12px]" aria-hidden />
        </button>
      </span>
      <span className="grid size-[18px] flex-none place-items-center">
        <button
          type="button"
          aria-label={`删除 ${material.original_filename}`}
          title={`删除 ${material.original_filename}`}
          className="grid size-[18px] place-items-center rounded-tag text-muted-foreground/50 transition-colors hover:bg-secondary hover:text-status-red-fg disabled:opacity-40"
          disabled={deleting}
          onClick={onRequestDelete}
        >
          {deleting ? <Loader2 className="size-[11px] animate-spin" aria-hidden /> : <Trash2 className="size-[11px]" aria-hidden />}
        </button>
      </span>
    </li>
  )
}
