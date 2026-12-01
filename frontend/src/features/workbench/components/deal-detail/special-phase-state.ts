// 引具体模块而不是 `special-phase-tree` 出口：出口要 re-export 本文件的
// `folderNameOf`，从出口引回来会绕成环。
import { cloneTree, type PhaseDeliverable, type PhaseNode, type PhaseState, type DeliverableState } from './phase-tree'
import { flattenTree, walk, type FlatPhase } from './phase-tree-query'
import { stageLeaf } from './special-phase-dirs'

/**
 * 阶段状态：有**实际文件**的叶子 = 已完成（docx 撰写中按实际文件也算推进过）；
 * 第一个没有实际文件的**叶子** = 进行中；其余 = 未开始。
 *
 * 父节点的完成度只由子节点聚合——否则「父阶段已完成、子阶段还没开始」这种
 * 自相矛盾的展示必然出现（原型实测）。
 *
 * 「第一个未完成叶子」必须排除有子节点的父节点：先序里父节点排在子节点之前，
 * 不排除就会把 curKey 抢走，真正的当前叶子被判成未开始。
 */
export function derivePhaseStates(tree: PhaseNode[]): PhaseNode[] {
  const t = cloneTree(tree)
  const filled = new Map<string, boolean>()
  walk(t, (n) => {
    filled.set(n.key, n.deliverables.some((d) => !d.planned))
  })
  const leaves = flattenTree(t).filter((x) => x.node.folders.length === 0)
  const currentKey = leaves.find((x) => !filled.get(x.node.key))?.node.key ?? null

  const compute = (n: PhaseNode): PhaseState => {
    if (n.folders.length > 0) {
      const childStates = n.folders.map(compute)
      n.state = childStates.every((s) => s === 'done') ? 'done' : 'doing'
    } else {
      n.state = filled.get(n.key) ? 'done' : n.key === currentKey ? 'doing' : 'todo'
    }
    return n.state
  }
  t.forEach(compute)
  return t
}

export interface TreeStats {
  total: number
  done: number
  docs: number
}

export function treeStats(tree: PhaseNode[]): TreeStats {
  const all = flattenTree(tree)
  return {
    total: all.length,
    done: all.filter((x) => x.node.state === 'done').length,
    docs: all.reduce((s, x) => s + x.node.deliverables.filter((d) => !d.planned).length, 0),
  }
}


/* ---------------- 状态文案 ---------------- */

const PHASE_STATE_LABEL: Record<PhaseState, string> = { done: '已完成', doing: '进行中', todo: '未开始' }
const DELIVERABLE_STATE_LABEL: Record<DeliverableState, string> = { ok: '定稿', doing: '撰写中', todo: '待开始' }

export function phaseStateLabel(s: PhaseState | undefined): string {
  return s ? PHASE_STATE_LABEL[s] : '未开始'
}

export function deliverableStateLabel(d: PhaseDeliverable): string {
  return d.planned ? '待起草' : DELIVERABLE_STATE_LABEL[d.state]
}

/**
 * 阶段行右侧元信息。三种情况严格分开，避免「2 个子阶段 · 」这种尾巴挂分隔符
 * （拼接时没判空留下的，截图里一眼能看到）。
 */
export function phaseMetaText(childCount: number, fileCount: number): string {
  if (childCount && fileCount) return `${childCount} 个子阶段 · ${fileCount} 个文件`
  if (childCount) return `${childCount} 个子阶段`
  if (fileCount) return `${fileCount} 个文件`
  return '空'
}

/* ---------------- 阶段 = 文件夹（目录名派生） ---------------- */

/**
 * 目录名 = `<阶段根>/<编号>-<阶段名>`（如 `3-办案/3.1-职工安置文书`）。
 *
 * 阶段即文件夹：律师在系统里看到的树与磁盘上交付给客户的结构逐字一致。
 * 右栏「合同文件夹」必须**由阶段树派生**，不能另存一份——原型里独立写死的
 * 目录名在阶段改名后立刻与左栏对不上。
 *
 * **为什么阶段根是「办案」目录而不是合同根**：合同根下住的是收材料的那几夹
 * （`1-律师资料` / `2-客户资料`），把它们当成阶段，这张表就成了「合同文件夹」
 * 的平铺镜像——两处读同一批目录，谁也不是"这个项目走到哪一步"。阶段只认
 * 律师真正干活的那棵子树，根目录由 `useSpecialPhases` 自动认（`looksLikeCaseFolder`）
 * 或律师在卡头下拉里指定。
 *
 * `root` 省略时退回「合同根」老口径：结构化阶段可能先于办案目录存在，律师已在
 * 根层建了 `1-尽职调查` 并放了文件——那时硬加前缀会把它们全部读空。
 */
export function folderNameOf(item: FlatPhase, root?: string | null): string {
  // 末段拼法只有一处（`stageLeaf`）：读写两边用同一份，否则改名字时会出现
  // “读的路径”与“建的路径”差一个字符，表现为阶段永远 0 个文件
  const name = stageLeaf(item.no, item.node.name)
  return root ? `${root.replace(/\/+$/, '')}/${name}` : name
}
