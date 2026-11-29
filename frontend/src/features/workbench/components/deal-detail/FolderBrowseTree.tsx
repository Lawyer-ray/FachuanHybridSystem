import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { ChevronRight, CornerLeftUp, FolderClosed, Loader2 } from 'lucide-react'

import { errMessage } from '@/lib/errors'
import { browseContractFolders } from '../../api'
import { workbenchKeys } from '../../hooks/use-workbench-data'

/**
 * 「绑定 / 改绑合同文件夹」的 Finder 式目录选择器。
 *
 * ═══ 为什么要有它 ═══
 * 原来改绑定只有**一个绝对路径输入框**：律师得记住
 * `/Users/xxx/新工作/200-诉讼/2026.11.25-[民商事]…` 这种路径，抄错一个字就是
 * 「绑定失败，请检查路径是否存在」；而最常见的诉求——「改绑到隔壁那个案子的
 * 文件夹」——除了手抄没有任何出路。现在是可逐层展开的目录列表，点两下就换过去。
 *
 * ═══ 与 FolderTree 的分工（别合并） ═══
 * `FolderTree` 走 `folder-entries`，列的是**已绑定项目**的相对树（subpath 相对
 * 绑定根）。本组件走 `folder-browse`，列的是**任意一层绝对路径**——绑定还没建立、
 * 或者绑错目录时，只有它能找到正确的那一层。两者的错误语义、缓存键、权限校验
 * 都不同，混在一棵树里必然「要么绑不了、要么看不到已绑目录」。
 *
 * ═══ 交互口径（对齐 Finder 列表视图） ═══
 * - 点一行 = 选中它（要绑的就是它），同时展开看下一层；
 * - 点行首三角 = 只展开/收起，不改选中（想「先看一眼再决定」时不必反复改选中）；
 * - 首层多一行「上一级」= 去父目录并选中父目录（否则「上一级」之后当前层没法再被选中）。
 * 子层懒加载：每展开一层才请求该层，不预先递归整棵盘。
 */
export function FolderBrowseTree({
  rootPath,
  selectedPath,
  onSelect,
  onNavigateUp,
}: {
  /** 树的根（绝对路径；null = 后端默认起点 ~/Downloads） */
  rootPath: string | null
  /** 当前选中的目录（要绑定的那一层） */
  selectedPath: string
  onSelect: (path: string) => void
  /** 去父目录；父目录本身也要被选中，见文件头「交互口径」 */
  onNavigateUp: (parentPath: string) => void
}) {
  return (
    <div role="tree" aria-label="服务器目录" className="text-[13px]">
      {/* 换根即重挂：展开态属于某一层，换根后旧的展开位置没有意义 */}
      <BrowseLevel
        key={rootPath ?? 'default'}
        path={rootPath}
        depth={0}
        selectedPath={selectedPath}
        onSelect={onSelect}
        onNavigateUp={onNavigateUp}
      />
    </div>
  )
}

/** 某一层：拉这一层的子目录并渲染；子层由 BrowseNode 展开时再挂一个 BrowseLevel */
function BrowseLevel({
  path,
  depth,
  selectedPath,
  onSelect,
  onNavigateUp,
}: {
  path: string | null
  depth: number
  selectedPath: string
  onSelect: (path: string) => void
  onNavigateUp: (parentPath: string) => void
}) {
  const q = useQuery({
    queryKey: workbenchKeys.folderBrowse(path),
    queryFn: () => browseContractFolders(path),
    staleTime: 60_000,
    retry: false,
  })

  if (q.isPending) {
    return (
      <div className="flex items-center gap-1.5 px-2 py-1.5 text-[11.5px] text-muted-foreground">
        <Loader2 className="size-3 animate-spin" /> 读取中…
      </div>
    )
  }
  if (q.isError) {
    return (
      <div className="flex flex-wrap items-center gap-2 px-2 py-1.5 text-[11.5px] text-muted-foreground/70">
        <span>{errMessage(q.error, '目录读取失败')}</span>
        {/* 不重试的话唯一出路是关掉弹窗重开——一次临时失败看着像「这台机器上没有目录」 */}
        <button
          type="button"
          className="cursor-pointer underline underline-offset-2 hover:text-foreground"
          onClick={() => void q.refetch()}
        >
          重试
        </button>
      </div>
    )
  }

  const d = q.data
  if (!d.browsable) {
    return <div className="px-2 py-1.5 text-[11.5px] text-status-yellow">{d.message || '这个目录现在打不开'}</div>
  }

  // 「上一级」只在首层给：子层的父目录就是上一行，再给一个只是噪音
  const parentPath = depth === 0 ? d.parent_path : null

  return (
    <div>
      {parentPath && (
        <button
          type="button"
          title={parentPath}
          onClick={() => onNavigateUp(parentPath)}
          className="flex w-full cursor-pointer items-center gap-1.5 rounded-[7px] py-[5px] pr-1 pl-1 text-left text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground"
        >
          <CornerLeftUp className="size-3.5 flex-none" />
          <span className="min-w-0 flex-1 truncate text-[12.5px]">上一级</span>
          <span className="max-w-[55%] min-w-0 truncate text-[11px] text-muted-foreground/70">{parentPath}</span>
        </button>
      )}
      {d.entries.length === 0 ? (
        <div className="px-2 py-1.5 text-[11.5px] text-muted-foreground/70">（没有子文件夹）</div>
      ) : (
        d.entries.map((e) => (
          <BrowseNode
            key={e.path}
            entry={e}
            depth={depth}
            selectedPath={selectedPath}
            onSelect={onSelect}
            onNavigateUp={onNavigateUp}
          />
        ))
      )}
    </div>
  )
}

function BrowseNode({
  entry,
  depth,
  selectedPath,
  onSelect,
  onNavigateUp,
}: {
  entry: { name: string; path: string }
  depth: number
  selectedPath: string
  onSelect: (path: string) => void
  onNavigateUp: (parentPath: string) => void
}) {
  const [open, setOpen] = useState(false)
  const selected = selectedPath === entry.path
  const pick = () => {
    onSelect(entry.path)
    // 选中即展开：要绑的往往就是它的某个子目录，少点一次
    if (!open) setOpen(true)
  }

  return (
    <div>
      {/* aria-label：行内的三角按钮自带「展开 X」的名字，不覆盖的话读屏会把名字念两遍 */}
      <div
        role="treeitem"
        aria-label={entry.name}
        aria-selected={selected}
        aria-expanded={open}
        tabIndex={0}
        title={entry.path}
        className={
          'flex cursor-pointer items-center gap-1.5 rounded-[7px] py-[5px] pr-1 transition-colors hover:bg-secondary ' +
          (selected ? 'bg-secondary' : '')
        }
        style={{ paddingLeft: 4 + depth * 14 }}
        onClick={pick}
        onKeyDown={(e) => {
          // 与 FolderRow 同口径：role=treeitem 要自己响应 Enter / Space，
          // Space 必须 preventDefault，否则展开的同时页面滚一屏
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault()
            pick()
          }
        }}
      >
        <button
          type="button"
          aria-label={(open ? '收起 ' : '展开 ') + entry.name}
          title={open ? '收起' : '展开'}
          className="grid size-4 flex-none cursor-pointer place-items-center rounded text-muted-foreground/60 transition-colors hover:text-foreground"
          onClick={(e) => {
            e.stopPropagation()
            setOpen((v) => !v)
          }}
        >
          <ChevronRight className={'size-3.5 transition-transform ' + (open ? 'rotate-90' : '')} />
        </button>
        <FolderClosed className="size-[15px] flex-none text-muted-foreground/70" />
        <span className="min-w-0 flex-1 truncate text-[13px]">{entry.name}</span>
      </div>
      {open && (
        <div className="ml-[10px] border-l border-border-light pl-1.5">
          <BrowseLevel
            path={entry.path}
            depth={depth + 1}
            selectedPath={selectedPath}
            onSelect={onSelect}
            onNavigateUp={onNavigateUp}
          />
        </div>
      )}
    </div>
  )
}
