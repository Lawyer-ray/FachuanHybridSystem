import { useMemo, type ReactNode } from 'react'
import { FolderPlus } from 'lucide-react'

import { LoadingBlock } from '@/components/shared/AsyncState'
import { errMessage } from '@/lib/errors'
import type { FolderOwnerKind } from '../../api'
import type { FolderEntryMutation, TreeCtx } from './folder-tree-types'
import { FolderLayerError } from './folder-tree-ui'
import { HeaderAction, SectionHead } from './ui'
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
  newFolderAriaLabel,
  treeLabel,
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
  /**
   * 「新建」按钮的无障碍名。文案被缩写成「新建」时，读屏要能听到「新建文件夹」；
   * 不传则退回可见文案（不带 `aria-label`，避免与文案重复播报）。
   */
  newFolderAriaLabel?: string
  /** 树的读屏名字（不传则退回 `title` / 「文件夹」） */
  treeLabel?: string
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
  // 标题/动作用 ui.tsx 的 SectionHead + HeaderAction（与右栏及案件卡同一套）。
  const newFolderAction = (
    <HeaderAction onClick={() => state.setCreatingIn('')}>
      <FolderPlus aria-hidden className="size-3.5 flex-none" />
      {newFolderAriaLabel ? (
        <>
          {/* 文案缩写成「新建」时，读屏名仍须是完整的「新建文件夹」 */}
          <span aria-hidden>{newFolderLabel}</span>
          <span className="sr-only">{newFolderAriaLabel}</span>
        </>
      ) : (
        newFolderLabel
      )}
    </HeaderAction>
  )
  const header = title ? (
    <SectionHead
      title={title}
      action={
        <>
          {newFolderAction}
          {headerActions}
        </>
      }
      className="mb-1 flex-wrap gap-x-2 gap-y-1"
    />
  ) : (
    <div className="mb-1 flex flex-wrap items-center gap-x-2 gap-y-1">
      <span className="ml-auto flex flex-wrap items-center gap-1">
        {newFolderAction}
        {headerActions}
      </span>
    </div>
  )

  let body: ReactNode
  if (root.isPending) {
    // 加载态走 LoadingBlock（role="status" + aria-live），不手写裸 spinner
    body = <LoadingBlock size="sm" text="正在读取文件夹…" className="justify-start py-2 text-meta" />
  } else if (root.isError) {
    // 根层与子层共用同一行（带重试）：一次临时失败不该看着像「文件夹没了」
    body = (
      <FolderLayerError
        message={errMessage(root.error, '文件夹读取失败')}
        onRetry={() => void root.refetch()}
      />
    )
  } else {
    body = (
      <FolderNodeList
        ctx={ctx}
        subpath=""
        actions={actions}
        treeLabel={treeLabel ?? title ?? '文件夹'}
      />
    )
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
