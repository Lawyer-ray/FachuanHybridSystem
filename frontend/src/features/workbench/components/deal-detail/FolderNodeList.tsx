import { useQuery } from '@tanstack/react-query'
import { ChevronRight, FolderClosed, FolderOpen, Pencil, Plus } from 'lucide-react'

import { LoadingBlock } from '@/components/shared/AsyncState'
import { errMessage } from '@/lib/errors'
import { listFolderEntries } from '../../api'
import { workbenchKeys } from '../../hooks/use-workbench-data'
import { stripEntryParens } from './detail-domain'
import { DeleteConfirm } from './folder-tree-menu'
import { FolderFileRow } from './FolderFileRow'
import { EntryInput, FolderLayerError } from './folder-tree-ui'
import type { NodeActions, TreeCtx } from './folder-tree-types'

/**
 * 文件夹树的递归层（从 FolderTree 拆出）：FolderNodeList → FolderRow → 子层。
 *
 * 逐层懒加载：每展开一层才请求该层 entries（单层 5-20 项，不虚拟化）。
 * 两个易踩的边界留在本文件：根目录「有文件但没有子夹」不能整个判空
 * （曾导致只有文件的根目录一份文件都不显示）；创建输入框只在展开态渲染。
 *
 * 缩进口径：层间缩进只由子层容器 `ml-3 border-l pl-2`（每层 20px，4px 阶）承担，
 * 行自身只留 `pl-1.5`，不再用内联 `paddingLeft` 手算（以前是 4 + 22px/层，
 * 文件行 20 又比父目录左 2px，层级越深越歪）。
 */

/** 展开时才挂载（懒加载）：父层 query 数据已到位才渲染本组件 */
function useLayer(ctx: TreeCtx, subpath: string) {
  return useQuery({
    queryKey: workbenchKeys.folderEntriesItem(ctx.kind, ctx.ownerId, subpath),
    queryFn: () => listFolderEntries(ctx.kind, ctx.ownerId, subpath),
    staleTime: 60_000,
    retry: false,
  })
}

export function FolderNodeList({
  ctx,
  subpath,
  actions,
  treeLabel,
}: {
  ctx: TreeCtx
  subpath: string
  actions: NodeActions
  /** 根层的读屏名字（仅 subpath === '' 生效） */
  treeLabel?: string
}) {
  const q = useLayer(ctx, subpath)
  const isRoot = subpath === ''
  // 只有真的在列条目时才挂 role="tree"：加载/错误/空态渲染纯文本块，
  // 树角色下只应有 treeitem / group 子节点（见 WAI-ARIA tree 约定）
  const layer = isRoot
    ? ({ role: 'tree', 'aria-label': treeLabel ?? '文件夹' } as const)
    : ({ role: 'group' } as const)

  if (q.isPending) {
    // 加载态走 LoadingBlock（role="status" + aria-live），不手写裸 spinner
    return (
      <LoadingBlock size="sm" text="读取中…" className="justify-start py-1.5 pl-1.5 text-meta" />
    )
  }
  if (q.isError) {
    // 子层与根层同一套错误行（带重试）：一次抖动不该看着像「这层是空的」
    return (
      <FolderLayerError
        message={errMessage(q.error, '读取失败')}
        onRetry={() => void q.refetch()}
        tone="meta"
      />
    )
  }
  const d = q.data
  if (!d) {
    return <div className="py-2 pl-1.5 text-small text-muted-foreground">文件夹是空的</div>
  }
  // 「不可浏览」（硬盘路径没了 / 无权限 / 未挂载）与「空文件夹」是两件事：
  // 后端已经把原因放在 message 里，吞掉它只会让律师以为文件被清空了
  if (!d.browsable) {
    return (
      <div className="py-2 pl-1.5 text-small text-status-yellow-fg">
        {d.message || '这个文件夹现在打不开'}
      </div>
    )
  }
  if (d.folders.length === 0) {
    if (isRoot) {
      // 根目录没有子文件夹：只在真的什么都没有时提示「文件夹是空的」。
      // 有文件时必须继续往下渲染（此处曾直接 return，导致只有文件的根目录
      // 一个文件都不显示）
      if (d.files.length === 0 && ctx.creatingIn !== subpath) {
        return <div className="py-2 pl-1.5 text-small text-muted-foreground">文件夹是空的</div>
      }
    } else if (d.files.length === 0 && ctx.creatingIn !== subpath) {
      return <div className="py-1.5 pl-1.5 text-meta text-muted-foreground">（空）</div>
    }
  }

  return (
    <div {...layer} className="flex flex-col">
      {ctx.creatingIn === subpath && (
        <div role="none" className="py-1 pl-1.5">
          <EntryInput
            placeholder="新文件夹名"
            onConfirm={(name) => actions.mkdir({ subpath, name })}
            onCancel={() => ctx.setCreatingIn(null)}
          />
        </div>
      )}
      {d?.folders.map((f) => (
        <FolderRow key={f.subpath} ctx={ctx} folder={f} actions={actions} />
      ))}
      {d?.files.map((f) => (
        <FolderFileRow key={f.subpath} ctx={ctx} file={f} actions={actions} />
      ))}
    </div>
  )
}

/**
 * 文件夹行的子项数。合同与案件两个端点都带 `file_count`（该目录下一层文件数），
 * 直接用；若旧缓存里没有该字段（升级前返回的数据），只读订阅子层缓存
 * （`enabled: false`，不会为折叠目录额外发请求）——展开过一次后即显示。
 * 拿不到就不显示，不编 0。
 */
function useChildCount(ctx: TreeCtx, folder: { subpath: string; file_count?: number }) {
  const cached = useQuery({
    queryKey: workbenchKeys.folderEntriesItem(ctx.kind, ctx.ownerId, folder.subpath),
    queryFn: () => listFolderEntries(ctx.kind, ctx.ownerId, folder.subpath),
    enabled: false,
    staleTime: 60_000,
  })
  if (typeof folder.file_count === 'number') return folder.file_count
  const d = cached.data
  if (!d || !d.browsable) return undefined
  return d.folders.length + d.files.length
}

function FolderRow({
  ctx,
  folder,
  actions,
}: {
  ctx: TreeCtx
  folder: { name: string; subpath: string; file_count?: number }
  actions: NodeActions
}) {
  const isOpen = ctx.open.has(folder.subpath)
  const renamingThis = ctx.renaming?.subpath === folder.subpath
  const deletingThis = ctx.deleting?.subpath === folder.subpath
  const dropping = ctx.dropOn === folder.subpath
  const displayName = stripEntryParens(folder.name)
  const count = useChildCount(ctx, folder)

  return (
    <div role="none">
      {renamingThis ? (
        <div className="py-1 pl-1.5">
          <EntryInput
            initial={folder.name}
            placeholder="新名称"
            onConfirm={(name) => actions.rename({ subpath: folder.subpath, name })}
            onCancel={() => ctx.setRenaming(null)}
          />
        </div>
      ) : deletingThis ? (
        <div className="py-1 pl-1.5">
          <DeleteConfirm
            name={displayName}
            onConfirm={() => actions.deleteEntry(folder.subpath)}
            onCancel={() => ctx.setDeleting(null)}
          />
        </div>
      ) : (
        <div
          role="treeitem"
          aria-expanded={isOpen}
          aria-label={count === undefined ? displayName : `${displayName}，${count} 项`}
          tabIndex={0}
          className={
            'group relative flex cursor-pointer items-center gap-1.5 rounded-ctl py-1.5 pr-1 pl-1.5 outline-none transition-colors hover:bg-secondary focus-visible:ring-2 focus-visible:ring-ring pointer-coarse:min-h-11 ' +
            (dropping ? 'bg-secondary ring-1 ring-foreground/30 ' : '')
          }
          onClick={() => ctx.toggle(folder.subpath)}
          onKeyDown={(e) => {
            // 行内按钮的 Enter/Space 不能冒泡成「切换展开」——只处理焦点在行本身时。
            // Space 必须 preventDefault，否则展开/收起的同时页面滚一屏，焦点被带出可视区。
            if (e.target !== e.currentTarget) return
            if (e.key === 'Enter' || e.key === ' ') {
              e.preventDefault()
              ctx.toggle(folder.subpath)
            }
          }}
          onContextMenu={(e) => {
            e.preventDefault()
            e.stopPropagation()
            ctx.openMenu(e, { subpath: folder.subpath, name: folder.name, isFolder: true })
          }}
          // 目录拖出去 = AI 的「目录引用」；拖入 = 上传到该目录
          {...ctx.folderDragProps({ subpath: folder.subpath, name: folder.name })}
          {...ctx.folderDropProps(folder.subpath, isOpen)}
        >
          <ChevronRight
            aria-hidden
            className={
              'size-3.5 flex-none text-muted-foreground transition-transform motion-reduce:transition-none ' +
              (isOpen ? 'rotate-90' : '')
            }
          />
          {/* 展开换 FolderOpen：整列都写 FolderClosed 时看不出哪一层开着 */}
          <span aria-hidden className="grid w-[27px] flex-none place-items-center">
            {isOpen ? (
              <FolderOpen className="size-3.5 text-muted-foreground" />
            ) : (
              <FolderClosed className="size-3.5 text-muted-foreground" />
            )}
          </span>
          <span className="min-w-0 flex-1 truncate text-body" title={folder.name}>
            {displayName}
          </span>
          {count !== undefined && (
            <span className="flex-none text-micro tabular-nums text-muted-foreground">
              {count} 项
            </span>
          )}
          {/* 上下文动作 hover 显形：浮层绝对定位，不挤占行布局（否则名字会被压短/跳动）；
              触屏无 hover（pointer-coarse:）常显，否则手机上无法新建子文件夹/重命名 */}
          <span className="absolute top-1/2 right-1 hidden -translate-y-1/2 items-center gap-0.5 rounded-ctl bg-secondary px-0.5 group-hover:flex group-focus-within:flex pointer-coarse:flex">
            <button
              type="button"
              aria-label="新建子文件夹"
              title="新建子文件夹"
              className="cursor-pointer rounded-ctl p-0.5 text-muted-foreground outline-none transition-colors hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring pointer-coarse:grid pointer-coarse:size-11 pointer-coarse:place-items-center"
              onClick={(e) => {
                e.stopPropagation()
                // 创建输入框只在 isOpen 时渲染：对已展开的文件夹 toggle 等于收起，
                // 输入框会落在收起子树里完全看不见。所以只在未展开时展开。
                if (!ctx.open.has(folder.subpath)) ctx.toggle(folder.subpath)
                ctx.setCreatingIn(folder.subpath)
              }}
              onKeyDown={(e) => e.stopPropagation()}
            >
              <Plus aria-hidden className="size-3.5" />
            </button>
            <button
              type="button"
              aria-label="重命名"
              title="重命名"
              className="cursor-pointer rounded-ctl p-0.5 text-muted-foreground outline-none transition-colors hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring pointer-coarse:grid pointer-coarse:size-11 pointer-coarse:place-items-center"
              onClick={(e) => {
                e.stopPropagation()
                ctx.setRenaming({ subpath: folder.subpath, name: folder.name })
              }}
              onKeyDown={(e) => e.stopPropagation()}
            >
              <Pencil aria-hidden className="size-3.5" />
            </button>
          </span>
        </div>
      )}
      {isOpen && (
        // 每层缩进 20px（ml-3 + pl-2），细线跟着层级走；行本身不再做手算 padding
        <div className="ml-3 border-l border-border-light pl-2">
          <FolderNodeList ctx={ctx} subpath={folder.subpath} actions={actions} />
        </div>
      )}
    </div>
  )
}
