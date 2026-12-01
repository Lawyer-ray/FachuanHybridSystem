import { useCallback } from 'react'
import { toast } from 'sonner'

import type { PickedFile } from './DealDocLayout'
import { addDeliverable } from './special-phase-crud'
import { flattenTree, patchPhase, type PhaseNode } from './special-phase-tree'

/**
 * 非诉专项页的「阶段树 → 文件」两个动作：阶段目录已交付文件计数、起草落点。
 *
 * 为什么抽成 hook：两件事都同时依赖**阶段树**与**预览画布**，且都带 toast 反馈；
 * 留在页面里会把「文件从哪来、落到哪」的细节与布局 JSX 混在一起。画布状态仍由
 * `useDocPreview` 持有，阶段树仍由 `useSpecialPhases` 持有——这里只做串联。
 *
 * 原来还有第三个「点右栏派生目录打开第一份文件」：右栏那棵**派生**清单已被真实
 * 合同文件夹（ContractFolderSection）替掉，点目录直接就是读真实目录树，
 * 这条绕道没了用处。
 */
export function usePhaseFileActions({
  tree,
  saveStages,
  openPreview,
}: {
  tree: PhaseNode[]
  /** 阶段整树落库（use-special-phases 的 saveStages） */
  saveStages: (next: PhaseNode[]) => Promise<void>
  /** 打开预览（useDocPreview 的 openPreview；走未保存改动拦截） */
  openPreview: (f: PickedFile) => void
}) {
  /** 阶段目录里已有的文件数（元信息「N 个文件」）：展开行时按实际交付物计数 */
  const fileCountOf = useCallback(
    (node: PhaseNode) => flattenTree([node]).reduce((s, x) => s + x.node.deliverables.filter((d) => !d.planned).length, 0),
    [],
  )

  /**
   * 「从 0 起草」/「＋ 起草」的落点：把计划项写进目标阶段、展开它，并**直接打开
   * 编辑器**——律师此刻要的是「马上改」，不是回到列表自己去找文件。
   */
  const draftIntoPhase = useCallback(
    (phaseKey: string, name: string) => {
      const next = patchPhase(addDeliverable(tree, phaseKey, name), phaseKey, { open: true })
      void saveStages(next)
      const hit = flattenTree(next).find((x) => x.node.key === phaseKey)
      const created = hit?.node.deliverables.at(-1)
      toast.success(`已起草《${name.replace(/^《|》$/g, '')}》`, {
        description: `落到「${hit?.node.name ?? ''}」，保存后即进入编辑器`,
      })
      if (created?.subpath) openPreview({ subpath: created.subpath, name: created.name })
    },
    [tree, saveStages, openPreview],
  )

  return { fileCountOf, draftIntoPhase }
}
