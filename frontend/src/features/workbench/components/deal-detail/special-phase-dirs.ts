/**
 * 阶段 → 磁盘目录的**计划**（纯函数，不碰网络）。
 *
 * 「阶段即文件夹」要成立，方向必须反过来：以前只从目录**读**阶段（派生目录名去
 * folder-entries 查），现在要按阶段树**写**目录——设计完阶段、改个名、删掉中间
 * 一步，磁盘都得跟着走。
 *
 * 这个模块只回答一件事：**为了让磁盘追上这棵树，需要建哪些、改哪些**。
 * 执行（mkdir / rename / 报错汇总）在 `use-phase-dir-sync.ts`。
 *
 * 三条口径（都有实测依据，见 changelog v27.45.1 / v27.46.0）：
 *
 * 1. **目录名 = `<编号>-<阶段名>`**，编号来自树上的位置（`1` / `1.1` / `2`）。
 *    专项的办案目录下就是这套编号式（与顾问的 `日期-事项` 分开，靠 case_type 分流，
 *    见 `useServiceItems` 与 `buildPhases` 的 numberedOnly）。
 * 2. **子阶段默认平铺**：`1-尽职调查`、`1.1-职工安置文书` 同在办案下。
 *    父阶段显式开了 `nest`，子阶段才落进父目录（`1-尽职调查/1.1-职工安置文书`）。
 * 3. **`dir` 是磁盘事实**：节点上记着"它现在在哪个目录"。树变了就比对
 *    `dir` 与"期望路径"，一致则什么都不做，不一致才 rename——所以重排、删中间
 *    阶段（编号回收）都不会把已落盘的文件读丢。
 *
 * **跨父目录移动**（平铺 ↔ 嵌套切换）单独标成 `move`：后端没有 shutil.move 的路由，
 * 执行器用已提交的「复制 + 软删除」拼出来（删除是移进 `_已删除/`，可恢复）。
 */

import type { PhaseNode } from './phase-tree'

/** 目录名里不能出现的字符（后端 mkdir 会 400）→ 统一换成连字符 */
export function safeDirName(name: string): string {
  const cleaned = name
    .replace(/[/\\:*?"<>|]/g, '-')
    .replace(/\s+/g, ' ')
    .trim()
  return cleaned || '未命名阶段'
}

/** 阶段目录的末段：`<编号>-<阶段名>`（「阶段即文件夹」的唯一拼法，`folderNameOf` 也走这里） */
export function stageLeaf(no: string, name: string): string {
  return `${no}-${safeDirName(name)}`
}

/** 路径的父级（`a/b/c` → `a/b`；`a` → `''`，表示绑定根） */
export function parentDirOf(dir: string): string {
  const i = dir.lastIndexOf('/')
  return i < 0 ? '' : dir.slice(0, i)
}

/** 路径的末段（`a/b/c` → `c`） */
export function leafOf(dir: string): string {
  const i = dir.lastIndexOf('/')
  return i < 0 ? dir : dir.slice(i + 1)
}

export type DirOpKind = 'mkdir' | 'rename' | 'move'

export interface DirOp {
  kind: DirOpKind
  /** 阶段 key（执行完用来回写 `dir`） */
  key: string
  /** 阶段名（报错时律师认得出是哪个） */
  name: string
  /** 现目录（rename / manual 用） */
  from?: string
  /** 目标目录 */
  to: string
}

export interface StageDirPlan {
  ops: DirOp[]
  /** key → 这一轮之后的目录（成功的那些才可回写；失败由调用方保留旧 dir） */
  dirs: Map<string, string>
}

/**
 * 计划一次「让磁盘追上树」。
 *
 * `container` 是最外层容器（阶段根，通常 `3-办案`）。传 null 表示项目还没有阶段
 * 根目录——此时**不建任何目录**（宁可空着，也不要在合同根下撒一堆编号夹）。
 *
 * 顺序保证：**先父后子**（先序）。嵌套模式下父目录必须先建/改名，子目录才能落进去。
 */
export function planStageDirs(tree: PhaseNode[], container: string | null): StageDirPlan {
  const ops: DirOp[] = []
  const dirs = new Map<string, string>()

  /**
   * `parent` = 目标父目录；`moved` = 父节点这一轮要从 `from` 搬到 `to`。
   *
   * 子阶段的现路径一律以它自己的 `dir` 为准——**只有**父目录真的要搬时，才把
   * 前缀换掉（`rename` 搬的是整棵子树，所以子阶段本身不需要再发请求）。
   * 若反过来“按父目录拼子路径”，平铺↔嵌套切换会被误判成“已经就位”，
   * 实际文件还在老地方，界面就指向一个不存在的目录。
   */
  const walk = (
    nodes: PhaseNode[],
    parent: string | null,
    moved: { from: string; to: string } | null,
    prefixNo: string,
  ) => {
    nodes.forEach((n, i) => {
      const no = prefixNo ? `${prefixNo}.${i + 1}` : `${i + 1}`
      const leaf = stageLeaf(no, n.name)
      const to = parent ? `${parent}/${leaf}` : leaf
      const orig = n.dir
      // 现目录 = 节点上记的磁盘事实（父节点搬过则换前缀）；没有 = 还没建
      const cur = orig && moved && orig.startsWith(`${moved.from}/`) ? `${moved.to}${orig.slice(moved.from.length)}` : orig
      if (!cur) ops.push({ kind: 'mkdir', key: n.key, name: n.name, to })
      else if (cur !== to) {
        // 同层改名（含编号回收）能直接 rename；换父目录走 move（复制 + 软删除）
        const sameParent = parentDirOf(cur) === parentDirOf(to)
        ops.push({ kind: sameParent ? 'rename' : 'move', key: n.key, name: n.name, from: cur, to })
      }
      dirs.set(n.key, to)
      // 子阶段：父节点声明了 nest 才落进父目录，否则继续与父同级。
      // 传给后代的 from 必须是节点记录的原路径 orig（不是已按祖先改名换算的 cur）——
      // 后代 dir 里存的前缀还是旧路径；只要节点这一轮换了位置（含被祖先带走的中间层
      // cur===to 无 op 的情况），就要把 orig→to 映射传下去，否则孙层会拿旧路径误判跨父 move。
      walk(n.folders, n.nest ? to : container, orig && orig !== to ? { from: orig, to } : null, no)
    })
  }

  walk(tree, container, null, '')
  return { ops, dirs }
}

/** 这次计划里要建几个、改几个、搬几个（给 toast 用） */
export function countOps(plan: StageDirPlan): { mkdir: number; rename: number; move: number } {
  const out = { mkdir: 0, rename: 0, move: 0 }
  for (const op of plan.ops) out[op.kind] += 1
  return out
}
