import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useQueries, useQuery } from '@tanstack/react-query'
import { toast } from 'sonner'

import { errMessage } from '@/lib/errors'

import { getContractStages, listFolderEntries, putContractStages, type FolderOwnerKind } from '../../api'
import { workbenchKeys } from '../../hooks/use-workbench-data'
import { looksLikeCaseFolder, stripOrderPrefix } from './service-items'
import { planStageDirs } from './special-phase-dirs'
import { buildDeliverables, buildPhases, phaseFromFolder, type FolderKid } from './special-phases'
import { derivePhaseStates } from './special-phase-state'
import { flattenTree, normalizeTree, type PhaseDeliverable, type PhaseNode } from './special-phase-tree'
import { usePhaseDirSync } from './use-phase-dir-sync'

/** 把同步成功的目录回写到树上（失败的保留旧 `dir`，界面继续显示真实路径） */
function withDirs(tree: PhaseNode[], ok: Map<string, string>): PhaseNode[] {
  return tree.map((n) => ({
    ...n,
    ...(ok.has(n.key) ? { dir: ok.get(n.key) } : {}),
    folders: withDirs(n.folders, ok),
  }))
}

/**
 * 把本地树的 `open` 状态搬到新树上（按 key 对齐）。
 *
 * 后端返回的树可能不带 `open`（UI 状态不入库），直接用它会丢掉律师的展开位置。
 * 以本地为准、按 key 逐节点覆盖，结构仍用服务端的最新版本。
 */
function keepOpenState(local: PhaseNode[], remote: PhaseNode[]): PhaseNode[] {
  const openOf = new Map<string, boolean>()
  const walk = (nodes: PhaseNode[]) => {
    nodes.forEach((n) => {
      openOf.set(n.key, n.open)
      walk(n.folders)
    })
  }
  walk(local)
  const apply = (nodes: PhaseNode[]): PhaseNode[] =>
    nodes.map((n) => ({
      ...n,
      open: openOf.get(n.key) ?? n.open,
      folders: apply(n.folders),
    }))
  return apply(remote)
}

/**
 * 专项阶段的数据装配：阶段树（结构化契约）+ 交付物（合同文件夹）。
 *
 * **阶段从哪来**：`GET /contracts/contracts/{id}/stages`（api/stages.ts）。端点
 * 未上线时读失败 → 空树，律师仍可设计阶段（本地 state 跑通 UI，写回失败只提示）。
 *
 * **交付物从哪来**：阶段根目录（**「办案」**，不是合同根）。阶段即文件夹
 * （`<阶段根>/<编号>-<阶段名>/`），目录里的文件就是实际交付物。这不是过渡方案
 * 而是领域事实——律师在系统外改目录后刷新即同步。
 *
 * **为什么只认办案子树**（2026-12 用户报）：原先把**合同根**的目录当阶段，于是
 * `1-律师资料` / `2-客户资料` 也上了阶段表，读数变成「3 个阶段、0 个交付物」——
 * 那张表与右栏「合同文件夹」读的是同一批目录，两处平铺同一份清单，谁也不是
 * 「这个项目走到哪一步」。收材料的那几夹属于「材料」，不属于「阶段」。
 *
 * **认不出办案目录时不猜**：不再把根层任意目录升成阶段，而是 `stageRoot = null`，
 * 由卡头下拉让律师指定（候选 = 根层目录，`looksLikeCaseFolder` 只用来预选）。
 * 「猜错」的代价是整个阶段表读错目录且失败静默（`retry: false` → 全空态）。
 *
 * **目录读取并行、失败静默**：每级阶段一个 folder-entries 请求（5 个阶段就是 5 个），
 * 取不到（律师还没建该目录 / 端点不可用）就是空态，不报错也不阻塞阶段表。
 */
export function useSpecialPhases(kind: FolderOwnerKind, ownerId: number | null) {
  const stagesQuery = useQuery({
    queryKey: [kind, ownerId ?? 0, 'contract-stages'] as const,
    queryFn: () => getContractStages(ownerId!),
    enabled: ownerId !== null,
    staleTime: 30_000,
    retry: false,
  })

  /** 根层目录：① 找「办案」目录 ② 给卡头下拉当候选（律师手动指定阶段根） */
  const rootQuery = useQuery({
    queryKey: workbenchKeys.folderEntriesItem(kind, ownerId ?? 0, ''),
    queryFn: () => listFolderEntries(kind, ownerId!, ''),
    enabled: ownerId !== null,
    staleTime: 30_000,
    retry: false,
  })

  const rootFolders = useMemo(() => (rootQuery.data?.folders ?? []) as FolderKid[], [rootQuery.data])

  /**
   * 律师手动指定的阶段根目录（null = 自动认「办案」）。
   *
   * 与事项源目录同口径（`useServiceItems` 的 `sourceSubpath`）：不入库，刷新回到
   * 自动。存这里而不是页面 state，是因为**只有这个 hook 知道怎么用**——页面拿到
   * 的 `tree` 已经是按它算好的结果，没必要多一条上下传递。
   */
  const [manualRoot, setStageRoot] = useState<string | null>(null)

  /** 自动识别：根层第一个名字像「办案」的目录（与常法事项流共用一个判据） */
  const autoRoot = useMemo(
    () => rootFolders.find((f) => looksLikeCaseFolder(f.name))?.subpath ?? null,
    [rootFolders],
  )
  /** 实际使用的阶段根：手动优先，否则自动；都没有就是 null（页面让律师指定） */
  const stageRoot = manualRoot ?? autoRoot

  /** 阶段根的子目录 = 目录兜底的阶段骨架（只在结构化阶段为空时用） */
  const rootKidsQuery = useQuery({
    /* 带自己的尾缀：stageRoot 为 null 时不能与上面那条根层 key 撞成同一个 query */
    queryKey: [...workbenchKeys.folderEntriesItem(kind, ownerId ?? 0, stageRoot ?? ''), 'stage-kids'],
    queryFn: () => listFolderEntries(kind, ownerId!, stageRoot!),
    enabled: ownerId !== null && stageRoot !== null,
    staleTime: 30_000,
    retry: false,
  })

  /** 本地阶段树：端点未上线 / 刚设计完还没落库时，页面靠它跑通 */
  const [localTree, setLocalTree] = useState<PhaseNode[] | null>(null)
  const [saving, setSaving] = useState(false)
  // 同路由切项目时组件不重挂：本地覆盖树与手选阶段根都属于上一个 owner，
  // 不归零会把 A 的阶段树 / 目录带到 B（甚至被 saveStages 写进 B）
  useEffect(() => {
    setLocalTree(null)
    setStageRoot(null)
  }, [ownerId])

  const folderPhases = useMemo(
    () =>
      stageRoot
        ? // 只认编号目录：办案下也会躺临时事项（`2026.04.27-…`），那是顾问口径的东西
          buildPhases((rootKidsQuery.data?.folders ?? []) as FolderKid[], { numberedOnly: true })
        : [],
    [stageRoot, rootKidsQuery.data],
  )

  const remoteTree = useMemo(() => normalizeTree(stagesQuery.data ?? []), [stagesQuery.data])

  const baseTree = useMemo(() => {
    if (localTree) return localTree
    // 结构化阶段为空、且办案目录下认得出阶段目录 → 用目录兜底，页面不至于空白
    return remoteTree.length > 0 ? remoteTree : folderPhases.map(phaseFromFolder)
  }, [localTree, remoteTree, folderPhases])

  /**
   * 目录前缀：一般是阶段根（`3-办案`），**老数据可能是空**。
   *
   * 阶段目录曾经直接建在合同根下（`1-尽职调查` 与 `1-律师资料` 平级）。若合同根里
   * 认得出这些阶段名、【而阶段根下一个都认不出，就按根层口径读——否则这类合同一升级
   * 就整屏变空（文件还在盘上，只是路径少了一层）。
   *
   * 判据是**目录名里含哪个阶段名**，不是“看着像阶段”：两边都认得出时以新口径
   * （办案下）为准，两边都认不出（阶段刚设计、目录还没建）也按新口径。
   */
  const dirRoot = useMemo(() => {
    if (!stageRoot) return null
    const names = flattenTree(remoteTree).map((item) => item.node.name)
    if (names.length === 0) return stageRoot
    const hit = (folders: FolderKid[]) =>
      folders.some((f) => names.some((n) => stripOrderPrefix(f.name).includes(n)))
    const atStageRoot = hit(rootKidsQuery.data?.folders ?? [])
    const atContractRoot = hit(rootFolders.filter((f) => f.subpath !== stageRoot))
    return atContractRoot && !atStageRoot ? null : stageRoot
  }, [stageRoot, remoteTree, rootKidsQuery.data, rootFolders])

  /**
   * 阶段 → 目录的计划（纯函数）：读文件用它的 `dirs`，保存后拿同一份计划去落盘。
   * 节点上有 `dir`（已建过 / 扫描认领来的）时以它为准——那是磁盘事实。
   */
  const dirPlan = useMemo(() => planStageDirs(baseTree, dirRoot), [baseTree, dirRoot])

  const dirs = useMemo(
    () => flattenTree(baseTree).map((item) => item.node.dir ?? dirPlan.dirs.get(item.node.key) ?? ''),
    [baseTree, dirPlan],
  )

  const fileQueries = useQueries({
    queries: dirs.map((subpath) => ({
      queryKey: workbenchKeys.folderEntriesItem(kind, ownerId ?? 0, subpath),
      queryFn: () => listFolderEntries(kind, ownerId!, subpath),
      enabled: ownerId !== null,
      staleTime: 30_000,
      retry: false,
    })),
  })

  /**
   * 读不到文件的阶段目录（`retry: false` + 失败即空态 = 静默）。
   *
   * 这是「阶段在、交付物 0 个」最容易被误判成"还没交东西"的地方：目录刚被改名/
   * 搬走、权限变了、绑定根没了，界面都长得一模一样。所以把这些路径收集起来交给
   * 卡片显式提示一句，并告诉律师"保存一次会自动对齐目录名"。
   */
  const dirErrors = useMemo(() => dirs.filter((_, i) => fileQueries[i]?.isError), [dirs, fileQueries])

  const filesByDir = useMemo(() => {
    const map = new Map<string, PhaseDeliverable[]>()
    dirs.forEach((subpath, i) => {
      const files = fileQueries[i]?.data?.files
      if (!files || files.length === 0) return
      map.set(subpath, buildDeliverables(files).map(toPhaseDeliverable))
    })
    return map
  }, [dirs, fileQueries])

  const tree = useMemo(() => derivePhaseStates(mergeFiles(baseTree, dirs, filesByDir)), [baseTree, dirs, filesByDir])

  const refetch = useCallback(() => {
    void stagesQuery.refetch()
    void rootQuery.refetch()
    void rootKidsQuery.refetch()
  }, [stagesQuery, rootQuery, rootKidsQuery])

  /** 阶段目录的落盘执行器（建 / 改名 / 清孤儿，串行 + 失败汇总） */
  const { syncDirs, cleanupOrphanDirs } = usePhaseDirSync(kind, ownerId)
  /**
   * 保存前的树快照（用 ref 而不是把 `tree` 放进依赖）：删阶段后要拿它比出
   * “哪些目录不再对应任何阶段”，而那些目录只存在旧树里。
   */
  const beforeRef = useRef<PhaseNode[]>([])
  useEffect(() => {
    beforeRef.current = tree
  }, [tree])

  /**
   * 保存阶段树：先落本地（UI 立即生效，不等网络），再试后端。
   *
   * 后端失败只提示「未保存到服务器」并保留本地改动——端点未上线时若回滚，律师刚
   * 设计好的阶段会凭空消失，比不同步更坏。
   */
  const saveStages = useCallback(
    async (next: PhaseNode[]) => {
      // 先抢一份保存前的树：下面 setLocalTree 会立刻重渲染并刷掉 ref，删掉的阶段
      // 就不在树上了，孤儿目录也就无从比对
      const before = beforeRef.current
      const derived = derivePhaseStates(normalizeTree(next))
      setLocalTree(derived)
      if (ownerId === null) return
      setSaving(true)
      try {
        const saved = await putContractStages(ownerId, derived)
        // 后端返回的树不一定带 `open`（它是 UI 状态）。合并时以本地为准，
        // 否则一次保存会把所有展开行缩回去——表现为「阶段点不开」。
        let landed = saved.length > 0 ? keepOpenState(derived, saved) : derived
        /**
         * 让磁盘追上树：建缺的目录、改编号/改名的目录（`planStageDirs` 出计划，
         * `usePhaseDirSync` 串行执行）。**只在认到阶段根时做**——没有「办案」目录
         * 就不知道往哪儿建，宁可只存结构，也不要在合同根下撒一排编号夹。
         */
        if (dirRoot) {
          const plan = planStageDirs(landed, dirRoot)
          const res = await syncDirs(plan)
          if (res.ok.size > 0) {
            landed = withDirs(landed, res.ok)
            // 落点要入库：否则刷新后节点上没 `dir`，会按派生路径去重命名一个不存在的目录
            try {
              await putContractStages(ownerId, landed)
            } catch {
              /* 目录已经同步成功，落点下次保存再写（比丢掉律师刚设计的阶段好） */
            }
          }
          /**
           * 删阶段留下的目录：空的顺手删、有文件的一律保留并报出来。
           * 只算“旧树里有 `dir`、新树里不再有”的那些；编号回收改名后的旧路径
           * 已经不存在了，列目录会 404，在 cleanup 里被跳过。
           */
          const alive = new Set(flattenTree(landed).map((x) => x.node.dir))
          // 本轮被改名/搬走的旧路径也算"已处理"，不能当孤儿去删（那会白删一次/白报一次）
          const handled = new Set(plan.ops.filter((o) => o.kind !== 'mkdir').map((o) => o.from))
          const orphans = flattenTree(before)
            .map((x) => x.node.dir)
            .filter((d): d is string => !!d && !alive.has(d) && !handled.has(d))
          if (orphans.length > 0) await cleanupOrphanDirs(orphans)
        }
        setLocalTree(landed)
        toast.success(`阶段已保存（${landed.length} 个）`)
      } catch (e) {
        toast.error('阶段只保存在本页，未写入服务器', { description: errMessage(e, '合同阶段接口暂不可用') })
      } finally {
        setSaving(false)
      }
    },
    [ownerId, dirRoot, syncDirs, cleanupOrphanDirs],
  )

  /**
   * 纯 UI 改动（展开 / 折叠）：**只落本地，不发请求**。
   *
   * 之前折叠也走 saveStages——每点一下行就发一次 PUT，而且后端返回的树会把
   * `open` 洗掉（重绘后全收起，看上去就是「点不开」）。展开态是律师眼下的浏览
   * 位置，不是业务数据，没有落库的理由。
   */
  const setTreeLocal = useCallback((next: PhaseNode[]) => {
    setLocalTree(derivePhaseStates(normalizeTree(next)))
  }, [])

  return {
    tree,
    /** 阶段所在的目录（自动认「办案」或律师指定）；null = 还没找到，页面让律师指定 */
    stageRoot,
    /** 根层目录候选（卡头「换个目录」下拉） */
    rootCandidates: rootFolders,
    /** 手动指定阶段根目录（null 回到自动） */
    setStageRoot,
    /** 读不到的阶段目录（页面据此提示，不再把"读失败"画成"还没交东西"） */
    dirErrors,
    /** 阶段接口读失败的原因（页面据此提示「接口暂不可用，改动仅在本页」） */
    stagesError: stagesQuery.error ? errMessage(stagesQuery.error, '合同阶段接口暂不可用') : null,
    isLoading: stagesQuery.isLoading || rootQuery.isLoading || rootKidsQuery.isLoading,
    saving,
    saveStages,
    /** 只改本地（展开/折叠），不落库 */
    setTreeLocal,
    refetch,
  }
}

/**
 * 把读到的实际交付物合进对应阶段。
 *
 * 实际文件优先于计划项：同名计划项被真实文件顶替，避免「计划了 3 份、实际交了
 * 1 份」在表里出现两行同名。
 */
function mergeFiles(tree: PhaseNode[], dirs: string[], filesByDir: Map<string, PhaseDeliverable[]>): PhaseNode[] {
  const dirOf = new Map(flattenTree(tree).map((item, i) => [item.node.key, dirs[i]]))
  const patch = (n: PhaseNode): PhaseNode => {
    const dir = dirOf.get(n.key)
    const real = dir ? (filesByDir.get(dir) ?? []) : []
    const folders = n.folders.map(patch)
    if (real.length === 0) return { ...n, folders }
    const realNames = new Set(real.map((d) => d.name))
    return { ...n, folders, deliverables: [...real, ...n.deliverables.filter((d) => !realNames.has(d.name))] }
  }
  return tree.map(patch)
}

/** 文件夹文件 → 阶段交付物行（docx 视为可编辑=撰写中，其余落盘即定稿） */
function toPhaseDeliverable(f: {
  name: string
  subpath: string
  version?: string
  date: string
  state: 'ok' | 'doing' | 'todo'
}): PhaseDeliverable {
  return {
    id: `file:${f.subpath}`,
    date: f.date,
    name: f.name,
    version: f.version ?? '',
    state: f.state,
    subpath: f.subpath,
    planned: false,
  }
}
