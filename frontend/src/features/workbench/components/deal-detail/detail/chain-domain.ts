import type { DealCase } from '../../../types'

/**
 * 程序阶段的程序顺序。后端 CaseStage 枚举的 choices 顺序（一审/二审/执行/劳动仲裁…）不是
 * 程序顺序，合同 representation_stages 也按 choices 序存（322 号存成「一审、二审、劳动仲裁」），
 * 所以排序只能靠这张表：前置程序 → 审判 → 再审/重审分支 → 申诉抗诉 → 执行。未知标签排最后。
 */
export const STAGE_ORDER: readonly string[] = [
  '侦查',
  '审查起诉',
  '劳动仲裁',
  '行政复议',
  '自诉',
  '一审',
  '二审',
  '重审一审',
  '重审二审',
  '申请再审',
  '再审一审',
  '再审二审',
  '提审',
  '死刑复核程序',
  '申诉',
  '申请抗诉',
  '申诉抗诉',
  '执行',
  // 破产债权申报排在整条诉讼链之后：它既不是「一审→再审→执行」里的一段，也不与其中
  // 某一段互斥——被告被裁定受理破产后，原执行中止、债权改为向管理人申报。放在最右
  // 一列，读起来就是「主链之外的另一条程序」，而不是「执行之后还有一步」。
  '破产债权申报',
]

function stageRank(stage: string): number {
  const i = STAGE_ORDER.indexOf(stage)
  return i === -1 ? STAGE_ORDER.length : i
}

/** 同阶段内的案件顺序：收案日期升序、同日按 id */
export function orderChain(cases: DealCase[]): DealCase[] {
  return [...cases].sort((a, b) => (a.from || '').localeCompare(b.from || '') || a.id - b.id)
}

export type StepState = 'done' | 'cur' | 'todo'

/**
 * 一个程序阶段节点。cases 可为空（合同勾选了但还没立案 = 未启动）或多个
 * （两个一审分案、按被执行人分立的多个执行 = 分叉）。再往后要长出嵌套（保全挂在一审下、
 * 执行按被执行人再分）时在这里加 children，stepper / 主列都从这棵结构长出来。
 */
export interface StagePlan {
  stage: string
  state: StepState
  cases: DealCase[]
  /** 合同是否勾选了该阶段（未勾选但有案件 = 数据漂移，照样展示） */
  selected: boolean
}

/**
 * 程序计划 = 合同勾选的代理阶段 ∪ 案件实际所在阶段，按程序序排。
 * 合同一个阶段都没勾（库里 45 个争议合同如此）时退化为只看案件。
 */
export function buildStagePlan(selectedStages: string[], cases: DealCase[]): StagePlan[] {
  const byStage = new Map<string, DealCase[]>()
  for (const c of orderChain(cases)) {
    const list = byStage.get(c.proc)
    if (list) list.push(c)
    else byStage.set(c.proc, [c])
  }
  const stages = [...new Set([...selectedStages, ...byStage.keys()])].sort(
    (a, b) => stageRank(a) - stageRank(b) || a.localeCompare(b),
  )
  return stages.map((stage) => {
    const cs = byStage.get(stage) ?? []
    const state: StepState = cs.length === 0 ? 'todo' : cs.every((c) => c.done) ? 'done' : 'cur'
    return { stage, state, cases: cs, selected: selectedStages.includes(stage) }
  })
}

/** 主列案件顺序 = 计划顺序（stepper 就是目录），同阶段内按收案日期 */
export function planCases(plan: StagePlan[]): DealCase[] {
  return plan.flatMap((p) => p.cases)
}

export interface ChainStep {
  key: string
  /** 该阶段首个案件 id；null = 未启动（不可跳转） */
  caseId: number | null
  stage: string
  sub: string
  state: StepState
  /** 该阶段案件数（>1 即分叉，stepper 标 ×N） */
  n: number
}

export function chainSteps(plan: StagePlan[]): ChainStep[] {
  return plan.map((p) => {
    const first = p.cases[0]
    const label = p.state === 'todo' ? '未启动' : p.state === 'done' ? '已结' : '在办'
    return {
      key: p.stage,
      caseId: first?.id ?? null,
      stage: p.stage,
      sub: p.cases.length === 1 && first?.auth ? label + ' · ' + first.auth : label,
      state: p.state,
      n: p.cases.length,
    }
  })
}

/**
 * 「下一步」= 最后一个已启动阶段之后的第一个未启动阶段（全未启动则取第一个）。
 * 夹在中间的未启动阶段（如一审→执行、跳过了勾选的二审）不算下一步，只在 stepper 里如实留空心点。
 */
export function nextStage(plan: StagePlan[]): string | null {
  let lastStarted = -1
  plan.forEach((p, i) => {
    if (p.state !== 'todo') lastStarted = i
  })
  return plan.slice(lastStarted + 1).find((p) => p.state === 'todo')?.stage ?? null
}

/** stepper 右侧摘要：「2 个案件 · 劳动仲裁 → 一审」（只列已有案件的阶段） */
export function chainSummary(plan: StagePlan[]): string {
  const started = plan.filter((p) => p.cases.length > 0)
  if (started.length === 0) return ''
  const n = started.reduce((s, p) => s + p.cases.length, 0)
  return n + ' 个案件 · ' + started.map((p) => p.stage).join(' → ')
}

/** 同阶段多案（分叉）时节标题要带案名才分得清 */
export function ambiguousStages(plan: StagePlan[]): Set<string> {
  return new Set(plan.filter((p) => p.cases.length > 1).map((p) => p.stage))
}

/* ================= 程序线分叉与形态判定（多案件适配） =================
 *
 * 一条横向进度条能表达「一条程序线走到哪」（一审 → 二审 → 执行），表达不了
 * 「一个委托底下有几条互不相干的线」。261 号（两个被告各走一审+执行）与 14 个不同案由的系列案都属于后者：`×N` 把它们压成一个数字，读起来像
 * 「还差 N-1 个」。所以顶部先判形态，再决定画什么（方案见
 * docs/02-产品与方案/合同程序链多案件适配方案.md）：
 *   single → 不画（单案的阶段/状态/法院在案件卡上已经有了，画一遍是纯重复）
 *   chain  → ChainStepper，且砍掉永远空着的节点（trimPlan）
 *   multi  → CaseTreeOverview 项目树（项目 → 程序线 → 案件），线可折叠
 */

/** 顶部该画什么：none=没案件；single=一个案件；chain=多案同一条线；multi=多条线 */
export type ChainShape = 'none' | 'single' | 'chain' | 'multi'

/**
 * 把案件分成若干条程序线。两级信号，优先级从高到低：
 *
 * ① **案组** `group_key`（后端 `Case.group_key`）：同 key = 同一桩事（一案多审级、系列案），
 *    一律算一条线。这是「人明确说过它们是一伙的」，比推断可靠；库里目前基本为空。
 * ② **`prev` 连通分量**（`Case.previous_case_id`）：没案组的才走这里。
 *
 * ② 取**无向连通分量**而不是沿 prev 走单链：`previous_case` 在库里大面积为空（261 的
 * 四个案件一个 prev 都没写），"链"只在真的串过时才存在。分量同时容得下两种现实——
 * 串过的按 `二审 → 执行` 归一组，没串过的各自成组（如实说「这几条的关系未知」，
 * 而不是替律师猜一条链）。prev 指向本委托以外或指向自己时按无线处理，案件不会被吞掉。
 */
export function caseBranches(cases: DealCase[]): DealCase[][] {
  const byStage = (a: DealCase, b: DealCase) => stageRank(a.proc) - stageRank(b.proc) || a.id - b.id
  /** 线的先后由「线内最早收案的那个案件」决定（与 orderChain 同一个口径） */
  const rankOf = new Map(orderChain(cases).map((c, i) => [c.id, i]))
  const lineRank = (line: DealCase[]) => Math.min(...line.map((c) => rankOf.get(c.id) ?? 0))

  // ① 案组优先：`group_key` 相同的案件属于同一桩事（一案多审级 / 系列案），算一条线。
  //    实测 2026-11-28：库里基本为空（只有归档/复制路径会拷），所以这一支通常不生效。
  const keyed = new Map<string, DealCase[]>()
  const loose: DealCase[] = []
  for (const c of cases) {
    const key = c.groupKey.trim()
    if (key) keyed.set(key, [...(keyed.get(key) ?? []), c])
    else loose.push(c)
  }
  const lines: DealCase[][] = [...keyed.keys()].sort().map((k) => (keyed.get(k) ?? []).sort(byStage))

  // ② 没有案组的，按 prev 连通分量分线（现状口径）
  const byId = new Map(loose.map((c) => [c.id, c]))
  const adj = new Map<number, number[]>()
  const link = (a: number, b: number) => adj.set(a, [...(adj.get(a) ?? []), b])
  for (const c of loose) {
    if (c.prev == null || c.prev === c.id || !byId.has(c.prev)) continue
    link(c.id, c.prev)
    link(c.prev, c.id)
  }
  const seen = new Set<number>()
  for (const start of orderChain(loose)) {
    if (seen.has(start.id)) continue
    const group: DealCase[] = []
    seen.add(start.id)
    const stack = [start.id]
    while (stack.length > 0) {
      const c = byId.get(stack.pop() as number)
      if (!c) continue
      group.push(c)
      for (const nb of adj.get(c.id) ?? []) {
        if (seen.has(nb)) continue
        seen.add(nb)
        stack.push(nb)
      }
    }
    lines.push(group.sort(byStage))
  }

  return lines.sort((a, b) => lineRank(a) - lineRank(b) || (a[0]?.id ?? 0) - (b[0]?.id ?? 0))
}

export function chainShape(branches: DealCase[][]): ChainShape {
  const n = branches.reduce((sum, b) => sum + b.length, 0)
  if (n === 0) return 'none'
  if (n === 1) return 'single'
  return branches.length === 1 ? 'chain' : 'multi'
}

/**
 * 砍掉「永远空着」的节点。
 *
 * 合同勾选的阶段是**代理范围**，不等于**走得到的程序**：勾了一审/二审/执行，一审调解
 * 结案直接进执行，那个二审就该消失——它每开一次页面都提醒「还有一步没做」，而它永远
 * 不会发生。规则：最后一个已启动阶段**之前**的未启动阶段一律不画（已被跳过），之后只留
 * **紧邻的一个**（真正的下一步，与 NextStageRow 是同一个程序）。一个都还没启动时原样
 * 返回——此时空节点就是合同约定的代理范围，是有用信息，不是噪音。
 */
export function trimPlan(plan: StagePlan[]): StagePlan[] {
  let lastStarted = -1
  plan.forEach((p, i) => {
    if (p.state !== 'todo') lastStarted = i
  })
  if (lastStarted === -1) return plan
  const shown = plan.slice(0, lastStarted + 1).filter((p) => p.state !== 'todo')
  const nextTodo = plan.slice(lastStarted + 1).find((p) => p.state === 'todo')
  return nextTodo ? [...shown, nextTodo] : shown
}

/**
 * 新建下一程序案件时，这条新案件**接在谁后面**。
 *
 * 口径（用户定）：**只在来源唯一时接**。
 * - 最后一个已启动阶段正好一个案件 → 就是它（一审 → 二审、二审 → 执行 的主路径）；
 * - 那个阶段有多个案件（两个被告各走一审+执行）→ 推到哪一个都得猜，**留空**，
 *   建好后用案件卡上的「关联前序案件」补；
 * - 一个案件都还没立 → 无前序，null。
 *
 * `count` 交给界面解释「为什么不自动接」：0（还没立过案）/ 1 / >1（分叉）。
 */
export interface NextCaseSource {
  /** 前序案件 id；null = 推不出唯一来源 */
  caseId: number | null
  /** 最后一个已启动阶段的案件数 */
  count: number
  /** 最后一个已启动的阶段名（无则 null） */
  stage: string | null
}

export function nextCaseSource(plan: StagePlan[]): NextCaseSource {
  let lastStarted = -1
  plan.forEach((p, i) => {
    if (p.state !== 'todo') lastStarted = i
  })
  if (lastStarted === -1) return { caseId: null, count: 0, stage: null }
  const prev = plan[lastStarted]
  if (!prev) return { caseId: null, count: 0, stage: null }
  const only = prev.cases.length === 1 ? prev.cases[0] : undefined
  return { caseId: only?.id ?? null, count: prev.cases.length, stage: prev.stage }
}

/**
 * 把「caseId 的前序」指向 upstreamId 会不会成环：从 upstream 沿 prev 往上走，撞见 caseId 就是环。
 *
 * 与后端 `CaseCommandService._would_cycle` 同一口径，两道都要有：
 * 下拉框先把它筛掉（让律师根本选不到），后端 400 兜底（别的客户端也可能发脏请求）。
 * 上限 64 跳同样是防御——库里可能已经躺着环。
 */
export function wouldCycle(cases: DealCase[], caseId: number, upstreamId: number | null): boolean {
  if (upstreamId == null) return false
  const byId = new Map(cases.map((c) => [c.id, c]))
  let cursor: number | null = upstreamId
  const seen = new Set<number>()
  for (let hop = 0; hop < 64 && cursor != null; hop += 1) {
    if (cursor === caseId) return true
    if (seen.has(cursor)) return false
    seen.add(cursor)
    cursor = byId.get(cursor)?.prev ?? null
  }
  return false
}

/**
 * 主列分组标题：一条程序线 = 「一审 → 执行 · 2 个案件」。
 *
 * 只有在一条线里**多于一个案件**时才用（单个案件的线自己就是一张卡，再加个标题
 * 只是噪音）。用它代替「一条塞满 ×N 的横条」——同一个事实，一案一行地说。
 */
export function branchLabel(line: DealCase[]): string {
  return line.map((c) => c.proc).join(' → ') + ' · ' + line.length + ' 个案件'
}

/**
 * 一条程序线的名字（案组名）。
 *
 * 只有整条线的案件**共用同一个**案组名时才当「线的名字」返回——那就是「这一桩事」的短名；
 * 不一致（或为空）返回空串：那只是某个案件的名字，挂成线名会指错。
 *
 * 由此线名渲染在**线标题**上，不再写进每张案件卡：同一句话连说 N 遍（实测 3 案 3 遍）。
 */
export function lineName(line: DealCase[]): string {
  const first = (line[0]?.groupName ?? '').trim()
  return first && line.every((c) => (c.groupName ?? '').trim() === first) ? first : ''
}

/**
 * 一句话案件摘要（列表抽屉 DealSheet 用）。
 *
 * 抽屉原来写的是 `3 个案件 · 一审 → 二审`——那是**一条线性链**的句式，可只要委托下
 * 有多条互不相干的线（261：两个被告各走一审+执行），这句话就把两条线说成了一条。
 * 所以：一条线才报程序链，多条线只报「几条线」。
 *
 * `lines` 是**已知分组数**：没录 `previous_case` 的案件各自成组，所以它只会 ≥ 真实线数，
 * 不会少报。宁可说「4 条」也不把两条说成一条。
 */
export function caseLinesLabel(cases: DealCase[]): string {
  const branches = caseBranches(cases)
  if (branches.length === 0) return '0 个案件'
  const head = cases.length + ' 个案件'
  if (branches.length === 1) {
    const only = branches[0] ?? []
    return head + ' · ' + only.map((c) => c.proc).join(' → ')
  }
  return head + ' · ' + branches.length + ' 条程序线'
}
