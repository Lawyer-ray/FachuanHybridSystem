/**
 * 页内切点的类型（「本页中缝处另起一份材料」）。
 *
 * 从 types.ts 拆出：types.ts 已经贴着 450 行硬红线，而这一组只有三个形状、
 * 服务一条链路（收窄 → 落草稿 → 页卡画线）；与 `quality-types.ts` 之于
 * `draft/quality.ts` 是同一种拆法。消费方仍从 `../types` 引（那里 re-export），
 * 不必知道拆到了哪。
 */

/**
 * 页内切点：机器认为「本页中缝处另起一份材料」（后端 `pages[i].layout_signals.mid_page_cuts`，
 * 段级 `segments[i].cut_candidates` 是**同一种元素形状**）。
 *
 * 为什么只是「候选」：后端还没有按 y 真实切开的能力（`SegmentDraft.cut_candidates` 只透出、
 * 不动 `page_start/page_end`，见 `backend/apps/pdf_splitting/DISPATCH.md` 第八节）。所以前端
 * 也只做可视化 + 说明框，**不提供「一键切开」**——那按钮点了一定是假动作。
 *
 * 字段全按可选读：后端报的是 `title: ""` / `reason: ""`（缺了就是空串），旧任务连整个
 * 键都没有。收窄入口只有 `draft/mid-page-cuts.ts` 的 `readMidPageCuts`。
 */
export interface MidPageCut {
  /**
   * 切点纵坐标，**千分比** 0–1000（1000 = 页底）。与 `PositionedBlock.rect` 的 0–1 归一化
   * **不是**同一口径，画之前必须除 1000。越界值在 `readMidPageCuts` 里直接丢弃：
   * 夹回边界会画出一条「第 0% 处」的假切点，那比不画更糟。
   */
  y: number
  /** 切点上方那个标题块的原话（机器据此判「新材料从这行开始」）；缺 = 没判出标题 */
  title?: string
  /** 机器凭什么判的（人话，直接可展示）；缺 = 后端没给依据 */
  reason?: string
  /**
   * 这一条属于哪一页（1 起，该份文档内的绝对页号）。
   *
   * 只有段级 `cut_candidates` 带这个键（后端 `PdfSplitCutCandidateOut` 补了 `page_no`）；
   * 页级 `mid_page_cuts` 的页号由所在 `pages[i].page_no` 给出。收窄后两者写成同一形状，
   * 渲染层不必分支。
   */
  page_no?: number
}

/** 一份 PDF 的页内切点：键是页号字符串（与 `PageQuality` 的 `details` / `doc_hints` 同口径） */
export type MidPageCuts = Record<string, MidPageCut[]>

/**
 * 按**源**（`mi`）存的页内切点，与 `PageQualityByMi` 同形同理。
 *
 * 为什么必须按源：一个材料包可以有多份 PDF，页号各自从 1 重新开始。存成单值的话，
 * 「第二份的 P3 有切点」会画到第一份的 P3 上——给错页比不画更糟。
 */
export type MidPageCutsByMi = Record<string, MidPageCuts>
