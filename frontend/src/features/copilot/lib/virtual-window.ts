/**
 * 长会话虚拟窗口的纯函数：**动态高度的行清单** → 该渲染哪几行 + 上下留白 +
 * 像素 ↔ 行的换算。
 *
 * 为什么需要：`MessageList` 现在 `groups.map(...)` 全量渲染，1000 条时 DOM 节点
 * 31,159（复核 R3/R7），冷加载 LCP 3.38s、longtask 最长 2,512ms、滚动 40.8 FPS、
 * 流式 31.2 FPS；200 条时只有 6,686 节点且两个指标都是 60 FPS、无 longtask。
 * 窗口化把「渲染行数」从转录长度上摘下来——这是长会话唯一能同时改善首屏与
 * 滚动的手段（原生端 Apple `LazyVStack` / Android `LazyColumn` 已是这个形态）。
 *
 * 为什么自写而不引 `@tanstack/react-virtual`：本仓前端依赖表里没有它（
 * `@tanstack` 下只有 react-query），新引入一个虚拟化库要连带 `pnpm-lock.yaml`、
 * 构建分块与 precompress 产物一起复核；而这里需要的只是「前缀和 + 定窗口 +
 * 留白」，不到 100 行。库真正值钱的是测量与滚动同步的边角处理，那部分本模块
 * 不做——留给接线层（ResizeObserver + scroll 监听），取舍见设计文档 §2。
 *
 * ## 三条口径（改之前先读）
 * - **行高动态**：每行高度来自实测（接线层用 `ResizeObserver` 回填
 *   `heights[i]`），未测到的行由调用方传 {@link VIRTUAL_ESTIMATE_HEIGHT} 占位。
 *   占位只影响留白高度，不影响渲染顺序与行身份。
 * - **锚点身份是消息 id，不是下标**：翻页前插 200 条会让下标整体后移，所以
 *   「同一行还在原处」必须经由 id 还原（`hooks/use-scroll-anchor.ts` 已经是这个
 *   口径：存 `anchorKey` + `anchorTop`）。本模块只做下标 ↔ 像素的换算，不认 id。
 * - **滚动容器原生锚定保持关闭**：`use-scroll-anchor` 全程设 `overflowAnchor:
 *   'none'`。窗口化后留白高度会随测量变化，两套锚定同时开必然互相打架。
 */

/** 未测量行的占位高度（px）：接近「一条普通 assistant 气泡 + 列表间距」的常见值 */
export const VIRTUAL_ESTIMATE_HEIGHT = 120

/**
 * 视口上下各多渲染的行数。
 *
 * 必须 ≥1：滚动事件与 rAF 之间有一帧延迟，不留缓冲就会在快速滚动时看到白条。
 * 上限也没必要给——这个值由接线层按行高复杂度调，不是本模块的判据。
 */
export const VIRTUAL_OVERSCAN = 2

/**
 * 前缀和：`prefix[i]` = 前 i 行的累计高度，`prefix[n]` = 总高。
 *
 * 长度恒为 `行数 + 1`（空清单是 `[0]`）。这张表就是「像素 ↔ 下标」的唯一索引，
 * 每帧滚动只读它，不再遍历 DOM。
 */
export type VirtualPrefix = readonly number[]

/** 一个窗口：`[start, end)` 是要渲染的行区间，两个留白把其余行撑成空高 */
export interface VirtualWindow {
  /** 第一个要渲染的行下标（含） */
  readonly start: number
  /** 最后一个要渲染行的**后一位**（不含）——与 `Array.prototype.slice` 同口径 */
  readonly end: number
  /** 窗口上方的留白高度（px）= `prefix[start]` */
  readonly topSpacer: number
  /** 窗口下方的留白高度（px）= 总高 − `prefix[end]` */
  readonly bottomSpacer: number
}

/** 某个滚动位置上的阅读锚点：哪一行 + 该行顶部被切掉多少 */
export interface VirtualAnchor {
  readonly index: number
  /** 像素偏移：正值 = 该行顶部在容器顶之上（上半截被切在视口外） */
  readonly offset: number
}

/** 由行高效率表算前缀和；负值与缺位按 0 处理（测量失败的兜底） */
export function buildPrefix(heights: readonly number[]): VirtualPrefix {
  const prefix = new Array<number>(heights.length + 1)
  let sum = 0
  prefix[0] = 0
  for (let i = 0; i < heights.length; i += 1) {
    sum += Math.max(0, heights[i] ?? 0)
    prefix[i + 1] = sum
  }
  return prefix
}

/** 清单总高（px）；空清单为 0 */
export function totalHeight(prefix: VirtualPrefix): number {
  return prefix[prefix.length - 1] ?? 0
}

/**
 * 像素 `y` 落在第几行（`y` 是相对清单顶部的偏移，不是 `scrollTop` 才有的特例）。
 *
 * 线性扫描并在命中处即返回——长会话窗口化后这里一帧只调两次（视口顶、视口底），
 * 千行量级是一次几百纳秒的加法循环；换二分只省一半，却多一份出错机会。
 * 越界（`y < 0` 或超过总高）一律钳到首行/末行：滚动回弹时 `scrollTop` 可能是负值。
 */
export function rowIndexAt(prefix: VirtualPrefix, y: number): number {
  const count = prefix.length - 1
  if (count <= 0) return 0
  const target = Math.max(0, y)
  for (let i = 0; i < count; i += 1) {
    // `prefix[i + 1]` 是第 i 行的底边：严格小于它才算落在这一行里，
    // 恰好贴在第 i+1 行顶边时（零高度行也如此）算下一行
    if (target < (prefix[i + 1] ?? 0)) return i
  }
  return count - 1
}

/**
 * 视口 `[scrollTop, scrollTop + viewportHeight)` 要渲染的窗口（含上下 overscan）。
 *
 * 留白口径：`topSpacer + 已渲染行高之和 + bottomSpacer === 总高`。等式成立是
 * 滚动条长度稳定的前提——不成立时滚动条会在滚动中抖动。
 */
export function windowOf(
  prefix: VirtualPrefix,
  scrollTop: number,
  viewportHeight: number,
  overscan: number = VIRTUAL_OVERSCAN,
): VirtualWindow {
  const count = prefix.length - 1
  if (count <= 0) return { start: 0, end: 0, topSpacer: 0, bottomSpacer: 0 }
  const top = Math.max(0, scrollTop)
  const height = Math.max(0, viewportHeight)
  const guard = Math.max(0, Math.floor(overscan))
  const first = rowIndexAt(prefix, top)
  // 底边减 1px：视口底边恰好贴在某行顶边时，那一行一像素都没露出来，不该为它
  // 付渲染成本（否则「刚好滚到行边界」会多渲染一行，滚动中反复横跳）
  const last = rowIndexAt(prefix, top + Math.max(0, height - 1))
  const start = Math.max(0, first - guard)
  const end = Math.min(count, last + 1 + guard)
  return {
    start,
    end,
    topSpacer: prefix[start] ?? 0,
    bottomSpacer: totalHeight(prefix) - (prefix[end] ?? 0),
  }
}

/**
 * 当前滚动位置上的锚点：第一条露出来的行 + 它被切掉多少像素。
 *
 * 与 `hooks/use-scroll-anchor.ts` 的 `firstVisibleRow` 同口径（上半截被切在视口
 * 外的行也算），区别只是这里读前缀和、不查 DOM——虚拟窗口下那行可能还没渲染。
 */
export function anchorAt(prefix: VirtualPrefix, scrollTop: number): VirtualAnchor {
  const count = prefix.length - 1
  if (count <= 0) return { index: 0, offset: 0 }
  const top = Math.max(0, scrollTop)
  const index = rowIndexAt(prefix, top)
  return { index, offset: top - (prefix[index] ?? 0) }
}

/**
 * 锚点该落在哪个 `scrollTop`：`anchorAt` 的逆运算。
 *
 * 三处用它（都不是「记住 scrollTop」）：
 * - **前插历史**（`loadOlderHistory` 把 200 条插到顶上）：先在同一条消息 id 上
 *   记下 `anchorAt`，前插后重新 `buildPrefix`，用新下标算出新的 `scrollTop`，
 *   屏幕上那一行就不动；
 * - **动态测量**（某行实测高度从占位值变成真值）：同一行下标不变、`offset`
 *   不变，重算后它下面所有行的位移被一次补平；
 * - **窗口切换**：从「全部渲染」切成「只渲染窗口」时，用同一口径把当前视口
 *   顶行钉住，切换瞬间不跳。
 *
 * 不做视口上限钳制：`scrollTop` 超界由浏览器自己夹回合法区间，这里钳了反而
 * 会与「总高还没稳定」的中途状态打架（测量未完成时总高偏小）。
 */
export function scrollTopOfAnchor(prefix: VirtualPrefix, index: number, offset: number): number {
  const count = prefix.length - 1
  if (count <= 0) return 0
  const clamped = Math.min(Math.max(0, index), count - 1)
  return Math.max(0, (prefix[clamped] ?? 0) + offset)
}
