import { useMemo, type ReactNode } from 'react'
import { FolderPlus, Loader2 } from 'lucide-react'

import { errMessage } from '@/lib/errors'
import type { FolderOwnerKind } from '../../api'
import type { FolderEntryMutation, TreeCtx } from './folder-tree-types'
import { FolderNodeList } from './FolderNodeList'
import { TreeContextMenu } from './folder-tree-menu'
import { buildFolderMenuItems } from './folder-tree-menu-items'
import { useFolderTreeState } from './use-folder-tree'
import { useFolderDrop } from './use-folder-drop'

/**
 * 绑定文件夹树（案件卡「文件夹视图」与右栏「合同文件夹」共用）。
 * 树形就地展开（非面包屑）、逐层懒加载；管理动作长在对象上：
 * 文件夹行 hover 显「＋ 新建子夹 / ✎ 重命名」，文件拖到文件夹行即上传；
 * 右键菜单：复制 / 粘贴到此 / 重命名 / 移入 _已删除。
 * 成功静默只刷新，失败才弹窗（用户口味）。
 *
 * 本组件只做组装：状态与 mutation 编排在 use-folder-tree，拖放接线在
 * use-folder-drop，递归渲染在 FolderNodeList（行组件 FolderRow / FolderFileRow）。
 */
export function FolderTree({
  kind,
  ownerId,
  maxH = '',
  title,
  headerActions,
  newFolderLabel = '新建文件夹',
  onReviewFile,
  onOpenFile,
  selectedSubpath,
  onEntryMutated,
}: {
  kind: FolderOwnerKind
  ownerId: number
  maxH?: string
  /** 传入时渲染节标题行（右栏用，让「新建」与标题同行） */
  title?: string
  /**
   * 标题行右侧的额外动作（右栏放「改绑定」）。
   * 与「新建」共用同一行是硬要求：两个都是节级动作，分成两行时「新建」会
   * 看起来像树里的一项，且白占一行高度。
   */
  headerActions?: ReactNode
  /** 「新建子文件夹」按钮的文案；右栏窄，用「新建」而不是「新建文件夹」 */
  newFolderLabel?: string
  /** 传入时文件行 hover 显「AI 审查」按钮（非诉详情页的合同回审入口） */
  onReviewFile?: (f: { subpath: string; name: string }) => void
  /**
   * 传入时点文件行 = 打开预览（而不是下载）。
   *
   * 以前 onClick 直接 `window.open(下载地址)`——浏览器没有 docx 渲染器，
   * 点开必然变成下载，律师想「看一眼」得先存盘再开 Word。传了本回调就
   * 交给调用方渲染 OnlyOffice 预览；不传则保留旧行为（兼容案件页）。
   */
  onOpenFile?: (f: { subpath: string; name: string }) => void
  /** 当前预览中的 subpath（行高亮用） */
  selectedSubpath?: string | null
  /**
   * 改名/删除成功后回调。
   *
   * 页面要拿它把「正在预览的那份文件」关掉：否则画布还指着旧路径，
   * 标题还是旧名字，⌘S 打到一个不存在的文件上（看起来一切正常）。
   */
  onEntryMutated?: (e: FolderEntryMutation) => void
}) {
  // selectedSubpath 只用于首次挂载时把当前文件所在的目录链展开（见 useFolderTreeState
  // 注释：详情页开文档会让这棵树重挂一次，不这样的话刚点的那份就沉进折叠目录里）
  const state = useFolderTreeState(kind, ownerId, selectedSubpath, onEntryMutated)
  const actions = state.mutation
  // 拖入文件夹行时展开目标（未展开才展开；toggle 会收起已展开的）
  const drop = useFolderDrop(kind, ownerId, actions.upload, (subpath) => {
    if (!state.open.has(subpath)) state.toggle(subpath)
  })
  const { setMenu, root } = state

  const ctx: TreeCtx = useMemo(
    () => ({
      kind,
      ownerId,
      open: state.open,
      toggle: state.toggle,
      creatingIn: state.creatingIn,
      setCreatingIn: state.setCreatingIn,
      renaming: state.renaming,
      setRenaming: state.setRenaming,
      deleting: state.deleting,
      setDeleting: state.setDeleting,
      dropOn: drop.dropOn,
      folderDropProps: drop.folderDropProps,
      folderDragProps: drop.folderDragProps,
      fileDragProps: drop.fileDragProps,
      openMenu: (e, entry) => setMenu({ x: e.clientX, y: e.clientY, ...entry }),
      onReviewFile,
      onOpenFile,
      selectedSubpath,
    }),
    // state 的字段是逐项列出的 setState/展开态，作为依赖列出即为 hook 的原有语义
    [kind, ownerId, state, drop, setMenu, onReviewFile, onOpenFile, selectedSubpath],
  )

  const menuItems = useMemo(() => buildFolderMenuItems(state), [state])

  // 标题行不跟着树一起滚、也不跟着加载态消失：
  // 一是「改绑定」在目录读不出来时恰恰最需要（路径绑错了就靠它救），
  // 二是加载瞬间少一行会让右栏跳一下。
  const header = (
    <div className="mb-1 flex flex-wrap items-center gap-x-2 gap-y-1">
      {title && (
        <h4 className="text-meta font-[650] tracking-[0.07em] text-muted-foreground/80">{title}</h4>
      )}
      <div className="ml-auto flex flex-wrap items-center gap-2">
        <button
          type="button"
          className="flex cursor-pointer items-center gap-1 rounded px-1.5 py-0.5 text-meta whitespace-nowrap text-muted-foreground transition-colors hover:text-foreground pointer-coarse:min-h-11 pointer-coarse:px-2"
          onClick={() => state.setCreatingIn('')}
        >
          <FolderPlus className="size-3.5" /> {newFolderLabel}
        </button>
        {headerActions}
      </div>
    </div>
  )

  let body: ReactNode
  if (root.isPending) {
    body = (
      <div className="flex items-center gap-2 py-3 text-small text-muted-foreground">
        <Loader2 className="size-3.5 animate-spin" />
        正在读取文件夹…
      </div>
    )
  } else if (root.isError) {
    body = (
      <div className="flex flex-wrap items-center gap-2 py-2 text-small text-muted-foreground/70">
        <span>{errMessage(root.error, '文件夹读取失败')}</span>
        {/* 没有重试的话，唯一出路是刷新整页——一次临时失败看着像「文件夹没了」 */}
        <button
          type="button"
          className="cursor-pointer underline underline-offset-2 hover:text-foreground pointer-coarse:min-h-11 pointer-coarse:px-2"
          onClick={() => void root.refetch()}
        >
          重试
        </button>
      </div>
    )
  } else {
    body = <FolderNodeList ctx={ctx} subpath="" actions={actions} />
  }

  return (
    <div
      className={
        'text-secondary-foreground ' + (drop.dropOn === '' ? 'rounded-card ring-1 ring-foreground/25 ' : '')
      }
      {...drop.rootDropProps}
    >
      {header}
      {/* 只有内容区滚动：标题行与「新建 / 改绑定」始终在视野里。
          拖放仍挂在整节上（含标题行），与改动前一致：往右栏这块空白丢文件
          就是上传到绑定根目录。 */}
      <div className={maxH ? maxH + ' overflow-y-auto ' : ''}>{body}</div>

      {state.menu && (
        <TreeContextMenu
          x={state.menu.x}
          y={state.menu.y}
          items={menuItems}
          onClose={() => state.setMenu(null)}
        />
      )}
    </div>
  )
}
