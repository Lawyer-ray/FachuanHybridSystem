import type { DealCase } from '../../../types'
import { fmtMoney } from '../../../domain'
import { STAGE_ORDER, branchLabel, lineName, orderChain } from '../detail-domain'

/**
 * 项目总览「诉讼程序图」的派生数据（纯函数，无 React）。
 *
 * ═══ 为什么要有这一层 ═══
 * 原来那棵树是「缩进的文字列表」，读者只能顺着念；要画成图，就必须先回答
 * 两个问题：**横轴有哪些程序阶段列**、**每条泳道在每一列上挂了哪些案件**。
 * 这两个问题都要「全委托一起看」才能答（某一列存在，是因为别的线上有执行案），
 * 所以不能塞进单个案件节点里算，得先提到这里。
 *
 * ═══ 横轴是「阶段」不是「时间」 ═══
 * 库里有 39% 案件的 `start_date` 等于建案当天（AddCaseDialog 默认今天），
 * 拿它当时间尺会把「同一天立案的三个案子」排成一堆、把真实的先后顺序抹掉。
 * 阶段列天生有序（`STAGE_ORDER`），不需要伪造时间可信度。
 */

/** 未知阶段（后端脏标签、前端兜底的「未立案」）一律垫底，与 chain-domain 同口径 */
function stageRank(stage: string): number {
  const i = STAGE_ORDER.indexOf(stage)
  return i === -1 ? STAGE_ORDER.length : i
}

/**
 * 横轴的一列 = 一个程序阶段。
 *
 * **不带宽高计数**：`ChainStepper` 里的 `×N` 表示「同一阶段分叉成 N 个案子」，但在
 * 总览里两案同阶段属于**两条不同的线**，标成 `×2` 会被读成「都走到这一步了还差一个」
 * ——既有用例 `DealDetailPage.dom.test.tsx:474` 明文禁止。图上本来就画着几个节点，
 * 数字是多余的，不该为了「显得有统计」再引入一次误读。
 */
export interface StageColumn {
  stage: string
}

/** 一条泳道在某一列上的内容 */
export interface LaneCell {
  cases: DealCase[]
  /**
   * 与**紧邻的上一列**之间是否画连线。
   *
   * 只有「上一列这条线上真有案件」才画：一条一审直接跳到执行的线，中间那列是空的，
   * 画一条穿过去的线就等于宣称它走过二审——那不是数据里的事实。
   */
  linked: boolean
}

export interface Lane {
  /** 折叠键；沿用「线首案 id」口径（`DealDetailPage` 给分组卡的 key 也是它） */
  key: number
  cases: DealCase[]
  /** 泳道标签主行：单案线用案名，多案线用案组名/案由 */
  title: string
  /** 程序链摘要（`branchLabel` 原文），单案线为空——单案写「一审 · 1 个案件」只是把阶段念一遍 */
  chain: string
  /** 标的额（该线第一个非 0 值）；null = 这条线一个案子都没录 */
  amount: string | null
  cells: LaneCell[]
  done: number
  /** 是否可折叠：单案线没有子层，多套一个三角只是平白多一次点击 */
  collapsible: boolean
  /**
   * 支线：这条线的入口案件 `prev` 指向**另一条泳道**的案件。
   *
   * 「被告中途被受理破产、我方另开程序去申报债权」在数据里就是这个形状——
   * `prev` 记着它从哪来，`group_key` 又把它分到独立一桶。渲染成独立泳道是对的
   * （它和主链并列跑，不是主链的下一步），但**必须标出来**：否则读者只会看到
   * 一条孤零零的线，不知道它为什么存在。`null` = 主链。
   */
  side: { fromStage: string; fromName: string } | null
}

/** 横轴列：出现过案件的阶段，按程序序排（未知阶段垫底） */
export function stageColumns(branches: DealCase[][]): StageColumn[] {
  const seen = new Set<string>()
  for (const line of branches) for (const c of line) seen.add(c.proc)
  return [...seen]
    .sort((a, b) => stageRank(a) - stageRank(b) || a.localeCompare(b))
    .map((stage) => ({ stage }))
}

/** 泳道 = 一条程序线在整张图上的横排 */
export function buildLanes(branches: DealCase[][], columns: StageColumn[]): Lane[] {
  // 案件 → 它所属泳道的键；判断「prev 指向别的泳道」要靠它
  const laneOf = new Map<number, number>()
  for (const line of branches) for (const c of line) laneOf.set(c.id, line[0]?.id ?? 0)
  const byId = new Map<number, DealCase>()
  for (const line of branches) for (const c of line) byId.set(c.id, c)

  return branches.map((line) => {
    const first = line[0]
    const laneKey = first?.id ?? 0
    const target = line.map((c) => c.target).find((v) => v != null && v !== 0) ?? null
    const anchor = line.find((c) => c.prev != null && byId.has(c.prev) && laneOf.get(c.prev) !== laneKey)
    const source = anchor?.prev != null ? byId.get(anchor.prev) : undefined
    let prevHadCase = false
    const cells: LaneCell[] = columns.map((col) => {
      const cases = orderChain(line.filter((c) => c.proc === col.stage))
      const linked = prevHadCase && cases.length > 0
      prevHadCase = cases.length > 0
      return { cases, linked }
    })
    return {
      key: laneKey,
      cases: line,
      // 单案线不再借 lineName：那只是它自己的名字，而案名已经在这一层了。
      // 但案组名仍然优先——支线泳道只有一个案件时，案名往往又长又重复（把当事人念两遍），
      // 案组名才是「这条线是什么」的那句话。
      title: line.length === 1 ? first?.groupName || first?.name || '' : lineName(line) || first?.cause || '未命名程序线',
      chain: line.length === 1 ? '' : branchLabel(line),
      amount: target == null ? null : fmtMoney(target),
      cells,
      done: line.filter((c) => c.done).length,
      collapsible: line.length > 1,
      side: source ? { fromStage: source.proc, fromName: source.name } : null,
    }
  })
}

/**
 * 案号的「短形态」：剥掉（年份）与省级法院代码，只留 `民初28741号` 这一截。
 *
 * 为什么需要：程序图一格只有 120px 出头，`（20XX）粤0606民初12345号` 这种完整案号要
 * 130px＋，截断后同一条线上**五个案号会截成一模一样的 `（20XX）粤0606民…`** —— 而案号是这张图
 * 唯一的身份依据，全被截成同一个前缀等于全没显示。剥掉年份和法院代码之后剩 8-9 个字，
 * 恰恰是区分「民初 / 民终 / 执 / 破申」的那一截。
 *
 * 认不出格式就原样返回，不硬切（后端脏数据不许被截成看着像案号的半截字）。
 */
export function shortCaseNumber(number: string): string {
  const full = /^(?:（\d{4}）)?(?:[\u4e00-\u9fa5]{1,2}\d{1,4})?([\u4e00-\u9fa5]{1,4}\d+号)$/.exec(number)
  if (full?.[1]) return full[1]
  // 仲裁案号这类没有统一格式的，只取最后一段「文字+数字+号」
  const tail = /([\u4e00-\u9fa5]{0,2}\d+号)$/.exec(number)
  return tail?.[1] ?? number
}

/**
 * 程序序待核：以生效裁判为前提的阶段，其直接前序案件却还没结案。
 *
 * ═══ 为什么必须查这一条 ═══
 * 程序图的横轴按程序序排，一张图看上去天然「有先后」；但它只会照着数据画，
 * 数据错了它也照样画得漂漂亮亮。实测本地库里就有两处「二审还在办、执行已立案」
 * （`cases_case` 499→500、305→361）—— **执行依据必须是生效法律文书，二审在办
 * 意味着判决还没生效**，这种串行关系不成立。图上不标出来，等于替错误数据背书。
 *
 * ═══ 为什么叫「待核」而不是「错误」 ═══
 * 只看这两个字段判断不了全部情形：共同诉讼里未上诉被告的部分可能已生效、
 * 先予执行、执行异议之诉各是另一张案卡。系统不替律师下结论，
 * 只把「这两件事按常规不该同时出现」摆到台面上，由律师确认。
 *
 * ═══ 为什么只用直接前序、不用列的先后 ═══
 * 用列的先后会把「二审 → 执行 → 申请再审」这种真实存在的顺序判成倒置
 * （`STAGE_ORDER` 把申请再审排在执行之前）。`previous_case` 才是当事人自己
 * 记下来的血脉，按它查不会冤枉人；没记血脉的案件一律不猜。
 */
export interface SequenceWarning {
  /** 出问题的案件（目前只查执行） */
  caseId: number
  caseName: string
  stage: string
  /** 卡住它的前序案件 */
  blockerId: number
  blockerStage: string
  blockerName: string
}

/** 以生效裁判为前提的阶段。破产债权申报不在此列——它本来就是并行的另一条程序 */
const NEEDS_FINAL_JUDGMENT: readonly string[] = ['执行']

export function sequenceWarnings(branches: DealCase[][]): SequenceWarning[] {
  const byId = new Map<number, DealCase>()
  for (const line of branches) for (const c of line) byId.set(c.id, c)
  const out: SequenceWarning[] = []
  for (const line of branches) {
    for (const c of line) {
      if (!NEEDS_FINAL_JUDGMENT.includes(c.proc)) continue
      const blocker = c.prev == null ? undefined : byId.get(c.prev)
      if (!blocker || blocker.done) continue
      out.push({
        caseId: c.id,
        caseName: c.name,
        stage: c.proc,
        blockerId: blocker.id,
        blockerStage: blocker.proc,
        blockerName: blocker.name,
      })
    }
  }
  return out
}

/* ================= 几何常量（一个数只有一个出处） ================= */

/** 泳道标签列宽。图轴表头与每条泳道共用，对不齐就整张图歪 */
export const LANE_COL_PX = 216

/** 阶段列的内边距（左右各一份） */
export const CELL_PAD_PX = 16

/** 连线长度 = 左格右内边距 + 1px 列分隔线 + 右格左内边距；多算少算 1px 就会戳进相邻节点的边框 */
export const CONNECTOR_PX = CELL_PAD_PX * 2 + 1

/**
 * 图表的网格模板。
 *
 * 返回样式字符串而不是 Tailwind 类：`grid-cols-${n}` 这类拼出来的类名
 * Tailwind 扫不到（它按源码字面量收集），跑起来会静默没有样式。
 */
export function gridTemplate(stageCount: number): string {
  return LANE_COL_PX + 'px repeat(' + Math.max(stageCount, 1) + ', minmax(' + stageMinPx(stageCount) + 'px, 1fr))'
}

/**
 * 阶段列宽下限：紧凑形态 134px，卡片形态 190px。
 *
 * 134 = `民初28741号`（最长的短案号，9 字 × 11px ≈ 99） + 状态点 6 + 间距 4
 * + 左右内边距 12 + 边框 2 + 余量 11。定成 116 时实测窄屏会把案号截成 `民初287…`，
 * 而同一条线上五个案号又截成同一个前缀——那正是紧凑形态要解决的问题本身。
 */
function stageMinPx(stageCount: number): number {
  return isCompact(stageCount) ? 134 : 190
}

/**
 * 超过这么多阶段列时，节点从「两行卡」降为「窄卡」。
 *
 * 6 这个数是**量出来的，不是拍的**：卡片形态一格要放下一行 `案号 + 状态`，
 * 案号 12 字约 138px、状态 40px、左右内边距 32px、列分隔 1px ⇒ 单列需 190px；
 * 卡片区可用宽 = 卡片宽 − 216（泳道标签列）。1084 / 190 = **5.7** ⇒ 6 列起放不下。
 *
 * 这条判据的来历是参考仓库新诉讼可视化 `timeline-master/scripts/render_dated_v2.py:268-277`
 * ——「刻度格数一多，轴就从刻度变成栅栏」。它给日期型的上限是 8 格（因为一张 A4 纸宽 1070），
 * 我们在网页上更宽，但节点里有更长的案号，所以上限反而更低。**别照抄它的 8，按自己的格子量。**
 */
export const COMPACT_FROM = 6

export function isCompact(stageCount: number): boolean {
  return stageCount >= COMPACT_FROM
}
