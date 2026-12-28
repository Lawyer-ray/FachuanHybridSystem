import { useEffect, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ChevronRight, CornerLeftUp, FolderClosed, FolderOpen, Loader2 } from 'lucide-react'

import { LoadingBlock } from '@/components/shared/AsyncState'

import { errMessage } from '@/lib/errors'
import { browseCaseFolders, browseContractFolders, type FolderOwnerKind } from '../../api'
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
 *
 * **换根不空白**：首层加载完就静默预热父目录（`prefetchQuery`），再加上调用方「先取数据、
 * 再一次性换根」的写法，点「上一级」时新一层的数据已经在缓存里，换根是一次同步提交；
 * 没有「旧列表卸载 → 渲染一行读取中… → 新列表出现」的空帧，也就不会闪。
 */
export function FolderBrowseTree({
  kind = 'contract',
  rootPath,
  selectedPath,
  onSelect,
  onNavigateUp,
  navigating = false,
}: {
  /**
   * 绑的是哪一类对象 → 走哪个 `folder-browse` 端点。
   * 合同侧是管理员口径、案件侧登录即可，选错了非管理员律师会直接 403。
   */
  kind?: FolderOwnerKind
  /** 树的根（绝对路径；null = 后端默认起点 ~/Downloads） */
  rootPath: string | null
  /** 当前选中的目录（要绑定的那一层） */
  selectedPath: string
  onSelect: (path: string) => void
  /** 去父目录；父目录本身也要被选中，见文件头「交互口径」 */
  onNavigateUp: (parentPath: string) => void
  /** 父目录还没进缓存、调用方正在取：只在「上一级」那一行给忙碌态，不动列表本身 */
  navigating?: boolean
}) {
  return (
    <div role="tree" aria-label="服务器目录" className="text-body">
      {/* 换根即重挂：展开态属于某一层，换根后旧的展开位置没有意义。
          重挂安全的前提是「目标层的数据已在缓存」——否则新一层会先渲染 pending（见文件头） */}
      <BrowseLevel
        key={kind + '|' + (rootPath ?? 'default')}
        kind={kind}
        path={rootPath}
        depth={0}
        selectedPath={selectedPath}
        onSelect={onSelect}
        onNavigateUp={onNavigateUp}
        navigating={navigating}
      />
    </div>
  )
}

/** 某一层：拉这一层的子目录并渲染；子层由 BrowseNode 展开时再挂一个 BrowseLevel */
/** 按对象类型选浏览端点（合同 / 案件） */
function browseFor(kind: FolderOwnerKind) {
  return kind === 'case' ? browseCaseFolders : browseContractFolders
}

function BrowseLevel({
  kind,
  path,
  depth,
  selectedPath,
  onSelect,
  onNavigateUp,
  navigating,
}: {
  kind: FolderOwnerKind
  path: string | null
  depth: number
  selectedPath: string
  onSelect: (path: string) => void
  onNavigateUp: (parentPath: string) => void
  navigating: boolean
}) {
  const qc = useQueryClient()
  const q = useQuery({
    queryKey: workbenchKeys.folderBrowse(path),
    queryFn: () => browseFor(kind)(path),
    staleTime: 60_000,
    retry: false,
  })

  // 「上一级」只在首层给：子层的父目录就是上一行，再给一个只是噪音
  const parentPath = depth === 0 ? (q.data?.parent_path ?? null) : null

  /**
   * 预热父目录：点「上一级」时那一层的数据已经在缓存里，换根是一次同步提交。
   * 不预热也能不闪（调用方会等数据回来再换根），但那样会「点了先没反应」一阵；
   * 本机目录列表很便宜，一个请求换「跟手」值得。
   */
  useEffect(() => {
    if (!parentPath) return
    void qc.prefetchQuery({
      queryKey: workbenchKeys.folderBrowse(parentPath),
      queryFn: () => browseFor(kind)(parentPath),
      staleTime: 60_000,
    })
  }, [qc, parentPath, kind])

  if (q.isPending) {
    // 加载态走 LoadingBlock（role="status" + aria-live），不手写裸 spinner
    return <LoadingBlock size="sm" text="读取中…" className="justify-start px-2 py-1.5 text-meta" />
  }
  if (q.isError) {
    return (
      <div className="flex flex-wrap items-center gap-2 px-2 py-1.5 text-meta text-muted-foreground">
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
    return <div className="px-2 py-1.5 text-meta text-status-yellow-fg">{d.message || '这个目录现在打不开'}</div>
  }

  return (
    <div>
      {parentPath && (
        <button
          type="button"
          title={parentPath}
          disabled={navigating}
          aria-busy={navigating || undefined}
          onClick={() => onNavigateUp(parentPath)}
          className={
            'flex w-full items-center gap-1.5 rounded-ctl py-1.5 pr-1 pl-1.5 text-left text-muted-foreground outline-none transition-colors focus-visible:ring-2 focus-visible:ring-ring pointer-coarse:min-h-11 ' +
            (navigating ? 'cursor-default opacity-70' : 'cursor-pointer hover:bg-secondary hover:text-foreground')
          }
        >
          {navigating ? (
            <Loader2 aria-hidden className="size-3.5 flex-none animate-spin motion-reduce:animate-none" />
          ) : (
            <CornerLeftUp className="size-3.5 flex-none" />
          )}
          <span className="min-w-0 flex-1 truncate text-small">上一级</span>
          <span className="max-w-[55%] min-w-0 truncate text-meta text-muted-foreground">{parentPath}</span>
        </button>
      )}
      {d.entries.length === 0 ? (
        <div className="px-2 py-1.5 text-meta text-muted-foreground">（没有子文件夹）</div>
      ) : (
        d.entries.map((e) => (
          <BrowseNode
            key={e.path}
            kind={kind}
            entry={e}
            depth={depth}
            selectedPath={selectedPath}
            onSelect={onSelect}
            onNavigateUp={onNavigateUp}
            navigating={navigating}
          />
        ))
      )}
    </div>
  )
}

function BrowseNode({
  kind,
  entry,
  depth,
  selectedPath,
  onSelect,
  onNavigateUp,
  navigating,
}: {
  kind: FolderOwnerKind
  entry: { name: string; path: string }
  depth: number
  selectedPath: string
  onSelect: (path: string) => void
  onNavigateUp: (parentPath: string) => void
  navigating: boolean
}) {
  const [open, setOpen] = useState(false)
  const selected = selectedPath === entry.path
  const pick = () => {
    onSelect(entry.path)
    // 选中即展开：要绑的往往就是它的某个子目录，少点一次
    if (!open) setOpen(true)
  }

  return (
    <div role="none">
      {/* aria-label：行内的三角按钮自带「展开 X」的名字，不覆盖的话读屏会把名字念两遍 */}
      <div
        role="treeitem"
        aria-label={entry.name}
        aria-selected={selected}
        aria-expanded={open}
        tabIndex={0}
        title={entry.path}
        className={
          'flex cursor-pointer items-center gap-1.5 rounded-ctl py-1.5 pr-1 pl-1.5 transition-colors outline-none hover:bg-secondary focus-visible:ring-2 focus-visible:ring-ring pointer-coarse:min-h-11 ' +
          (selected ? 'bg-secondary' : '')
        }
        onClick={pick}
        onKeyDown={(e) => {
          // 与 FolderRow 同口径：role=treeitem 要自己响应 Enter / Space，
          // Space 必须 preventDefault，否则展开的同时页面滚一屏；行内按钮的按键不冒泡成选中
          if (e.target !== e.currentTarget) return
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
          className="grid size-4 flex-none cursor-pointer place-items-center rounded-ctl text-muted-foreground outline-none transition-colors hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring"
          onClick={(e) => {
            e.stopPropagation()
            setOpen((v) => !v)
          }}
          onKeyDown={(e) => e.stopPropagation()}
        >
          <ChevronRight aria-hidden className={'size-3.5 transition-transform motion-reduce:transition-none ' + (open ? 'rotate-90' : '')} />
        </button>
        {open ? (
          <FolderOpen aria-hidden className="size-3.5 flex-none text-muted-foreground" />
        ) : (
          <FolderClosed aria-hidden className="size-3.5 flex-none text-muted-foreground" />
        )}
        <span className="min-w-0 flex-1 truncate text-body">{entry.name}</span>
      </div>
      {open && (
        // 层间缩进由容器承担（ml-3 + pl-2 = 20px/层），行本身不再用内联 paddingLeft 手算
        <div role="group" className="ml-3 border-l border-border-light pl-2">
          <BrowseLevel
            kind={kind}
            path={entry.path}
            depth={depth + 1}
            selectedPath={selectedPath}
            onSelect={onSelect}
            onNavigateUp={onNavigateUp}
            navigating={navigating}
          />
        </div>
      )}
    </div>
  )
}
