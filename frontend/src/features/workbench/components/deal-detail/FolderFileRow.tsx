import { FileSearch, Pencil } from 'lucide-react'

import { withDownloadTicket } from '@/lib/download-ticket'
import { formatBytes } from '@/lib/format'
import { folderFileUrl } from '../../api'
import { stripEntryParens } from './detail-domain'
import { DeleteConfirm } from './folder-tree-menu'
import { EntryInput } from './folder-tree-ui'
import type { NodeActions, TreeCtx } from './folder-tree-types'
import { FileKindBadge } from './FileKindBadge'

/**
 * 文件夹树里的单个文件行（从 FolderTree 拆出）。
 *
 * 一行承载四种交互：点行 = 预览（无预览通道则下载）、拖出去 = AI 文件引用、
 * 右键 = 复制/重命名/删除、hover 浮层 = AI 审查 / 重命名。重命名与删除确认
 * 在同一位置就地替换整行（不叠弹窗）。
 *
 * 对齐口径：与 FolderRow 共用同一行壳（`py-1.5 pl-1.5 pr-1`），文件类型徽标
 * 前面补一个 `w-3.5` 占位（= 目录行的 chevron 列），所以「目录的图标列」与
 * 「文件的徽标列」落在同一条竖线上。以前文件行是 `border-l-2` +
 * `paddingLeft: 20`，比父目录左移 2px，层级越深越歪。
 */
export function FolderFileRow({
  ctx,
  file,
  actions,
}: {
  ctx: TreeCtx
  file: { name: string; subpath: string; size: number; modified_at: string }
  actions: NodeActions
}) {
  const renamingThis = ctx.renaming?.subpath === file.subpath
  const deletingThis = ctx.deleting?.subpath === file.subpath
  const selected = ctx.selectedSubpath === file.subpath

  const preview = async () => {
    // 有预览通道就交给调用方（OnlyOffice 渲染）；否则退回下载。
    // 浏览器没 docx 渲染器，`window.open` 对 .docx 必然变成下载。
    if (ctx.onOpenFile) {
      ctx.onOpenFile({ subpath: file.subpath, name: file.name, size: file.size, modified_at: file.modified_at })
      return
    }
    window.open(await withDownloadTicket(folderFileUrl(ctx.kind, ctx.ownerId, file.subpath)), '_blank', 'noopener')
  }

  if (renamingThis) {
    return (
      <div role="none" className="py-1 pl-1.5">
        <EntryInput
          initial={file.name}
          placeholder="新名称"
          onConfirm={(name) => actions.rename({ subpath: file.subpath, name })}
          onCancel={() => ctx.setRenaming(null)}
        />
      </div>
    )
  }
  if (deletingThis) {
    return (
      <div role="none" className="py-1 pl-1.5">
        <DeleteConfirm
          name={stripEntryParens(file.name)}
          onConfirm={() => actions.deleteEntry(file.subpath)}
          onCancel={() => ctx.setDeleting(null)}
        />
      </div>
    )
  }
  return (
    <div role="none">
      <div
        role="treeitem"
        aria-selected={selected}
        aria-label={file.name}
        aria-current={selected ? 'true' : undefined}
        tabIndex={0}
        className={
          'group relative flex cursor-pointer items-center gap-1.5 rounded-ctl py-1.5 pr-1 pl-1.5 transition-colors outline-none hover:bg-secondary focus-visible:ring-2 focus-visible:ring-ring pointer-coarse:min-h-11 ' +
          // 选中态与 hover 分开：律师常要「看着预览、在列表里点下一份」，
          // 光靠 hover 无法表达「当前正在看的就是这份」。用内阴影而不是 border-l-2，
          // 免得 2px 描边把整行文字顶右 2px、与目录行错位
          (selected ? 'bg-foreground/[0.07]' : '')
        }
        title={'预览 ' + file.name}
        onClick={() => void preview()}
        // 绑定文件拖为 AI 引用（自定义 MIME，与系统外文件的 Files 通道区分）；
        // 合同/案件绑定各走各的后端通道（kind 决定）
        {...ctx.fileDragProps({ subpath: file.subpath, name: file.name })}
        onKeyDown={(e) => {
          // role="treeitem" 需同时响应 Enter 与 Space（Space 要 preventDefault 防滚动）；
          // 行内按钮的按键不冒泡成「预览」
          if (e.target !== e.currentTarget) return
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault()
            void preview()
          }
        }}
        onContextMenu={(e) => {
          e.preventDefault()
          e.stopPropagation()
          ctx.openMenu(e, { subpath: file.subpath, name: file.name, isFolder: false })
        }}
      >
        {/* 选中标识用独立细条（绝对定位），不用 border-l-2——否则整行文字被顶右 2px、与目录行错位 */}
        {selected && (<span aria-hidden className="absolute inset-y-1 left-0 w-0.5 rounded-pill bg-foreground" />)}
        {/* 占位：与目录行的 chevron 同宽，让徽标列/图标列对齐 */}
        <span aria-hidden className="size-3.5 flex-none" />
        <FileKindBadge name={file.name} />
        <span className="min-w-0 flex-1 truncate text-small" title={file.name}>
          {stripEntryParens(file.name)}
        </span>
        {/* 日期/大小 hover 时让位给浮层按钮（绝对定位，不参与布局）；窄屏省掉文件大小，把宽度让给文件名。
            触屏无 hover（pointer-coarse:）：日期让位、动作常显，否则手机上重命名/审查入口永远不出现 */}
        <span className="flex-none text-meta whitespace-nowrap text-muted-foreground tabular-nums group-hover:opacity-0 group-focus-within:opacity-0 pointer-coarse:opacity-0">
          {file.modified_at.slice(0, 10)}
          {file.size > 0 && <span className="max-[480px]:hidden">{' · ' + formatBytes(file.size)}</span>}
        </span>
        <span className="absolute top-1/2 right-1 hidden -translate-y-1/2 items-center rounded-ctl bg-secondary px-0.5 group-hover:flex group-focus-within:flex pointer-coarse:flex">
          {ctx.onReviewFile && (
            <button
              type="button"
              aria-label="AI 审查此文件"
              title="AI 审查此文件"
              className="cursor-pointer rounded-ctl p-0.5 text-muted-foreground outline-none transition-colors hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring pointer-coarse:grid pointer-coarse:size-11 pointer-coarse:place-items-center"
              onClick={(e) => {
                e.stopPropagation()
                ctx.onReviewFile?.({ subpath: file.subpath, name: file.name })
              }}
              onKeyDown={(e) => e.stopPropagation()}
            >
              <FileSearch aria-hidden className="size-3.5" />
            </button>
          )}
          <button
            type="button"
            aria-label="重命名"
            title="重命名"
            className="cursor-pointer rounded-ctl p-0.5 text-muted-foreground outline-none transition-colors hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring pointer-coarse:grid pointer-coarse:size-11 pointer-coarse:place-items-center"
            onClick={(e) => {
              e.stopPropagation()
              ctx.setRenaming({ subpath: file.subpath, name: file.name })
            }}
            onKeyDown={(e) => e.stopPropagation()}
          >
            <Pencil aria-hidden className="size-3.5" />
          </button>
        </span>
      </div>
    </div>
  )
}
