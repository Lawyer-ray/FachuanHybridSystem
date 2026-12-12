/**
 * 页内切点：把后端两条通路收窄成「这一份 PDF 的 页号 → 切点列表」。
 *
 * 后端（L5 版面通道）判出「一份材料结束、下一份在同一页中缝另起」，但**只透出候选、
 * 不自动切**（见 `backend/apps/pdf_splitting/DISPATCH.md` 第八节：真按 y 切成两页是下一步，
 * 混进分段会让既有分段整体漂移）。所以本文件的产物只有一个用途——在页卡上标出
 * 「机器认为这里另起一份」，让律师自己决定切不切。
 *
 * 两条通路、同一种元素形状 `{y, title, reason}`：
 *   ① `pages[i].layout_signals.mid_page_cuts` —— 页级，页号由所在的 `pages[i]` 给出；
 *   ② `segments[i].cut_candidates` —— 段级，只挂在**该段首页**上，元素里带 `page_no`。
 * 两条都在并行开发中：整个键可能不存在、可能是 null、元素可能缺字段。读不到就返回
 * null（调用方不写草稿），页卡与引入前逐位一致。
 */
import type { MidPageCut, MidPageCuts, MidPageCutsByMi } from '../types'

/** 后端 y 的口径上界：千分比，1000 = 页底 */
const Y_SCALE = 1000

function asObject(value: unknown): Record<string, unknown> | null {
  return value && typeof value === 'object' ? (value as Record<string, unknown>) : null
}

/** 页号收窄：只认 1 起的正整数；0 / 负数 / 小数 / 非数一律当「没说」 */
function pageNoOf(value: unknown): number | null {
  if (typeof value !== 'number' || !Number.isInteger(value) || value < 1) return null
  return value
}

/**
 * 单条切点收窄。
 *
 * `y` 越界（<0 或 >1000）**丢弃整条**而不是夹回边界：夹取会画出一条「第 0% 处」的
 * 假切点，律师按它去核对原页只会扑空；缺字段（title/reason）则保留这条线——
 * 位置本身就是机器给的事实，说不清依据不该连位置一起吞掉。
 */
function cutOf(raw: unknown): MidPageCut | null {
  const item = asObject(raw)
  if (!item) return null
  const y = item.y
  if (typeof y !== 'number' || !Number.isFinite(y) || y < 0 || y > Y_SCALE) return null
  const cut: MidPageCut = { y }
  const title = typeof item.title === 'string' ? item.title.trim() : ''
  const reason = typeof item.reason === 'string' ? item.reason.trim() : ''
  if (title) cut.title = title
  if (reason) cut.reason = reason
  // 段级候选自带页号（页级那边由 pages[i] 给），这里统一收一次：两条通路写出的元素同形
  const pageNo = pageNoOf(item.page_no)
  if (pageNo != null) cut.page_no = pageNo
  return cut
}

/**
 * 往某一页上追加一条。
 *
 * 同页同 `y` 视为同一切点：两条通路给的常常就是同一条（段级那条由页级那条派生），
 * 不去重会在同一位置画两条重叠的虚线，标签也叠成一片。
 */
function pushCut(out: MidPageCuts, pageNo: number, cut: MidPageCut): void {
  const key = String(pageNo)
  const list = out[key] ?? (out[key] = [])
  if (list.some((existing) => existing.y === cut.y)) return
  list.push(cut)
}

/**
 * 读一整份拆分任务的页内切点（`PdfSplitJobOut`）。
 *
 * 参数刻意写成「只要 `pages` / `segments` 两个键」而不是直接吃生成物：`pages` 还没进
 * `types/api-schema.d.ts`（后端正在加），`segments[].cut_candidates` 也不在 `SegmentOut` 里。
 * 等生成物跟上后仍然走这里——收窄逻辑本身与 schema 无关，缺字段一律不崩。
 *
 * 返回 null 表示「这份任务一条切点都没有」：可能是旧任务、可能是没开版面通道、
 * 也可能后端还没接上。调用方据此**清掉该源那一槽**，而不是留着上一次的线。
 */
export function readMidPageCuts(job: { pages?: unknown; segments?: unknown }): MidPageCuts | null {
  const out: MidPageCuts = {}

  // ① 页级：pages[i].layout_signals.mid_page_cuts。页号缺失时按数组下标推（1 起）。
  const pages = Array.isArray(job.pages) ? job.pages : []
  pages.forEach((raw, index) => {
    const page = asObject(raw)
    if (!page) return
    const signals = asObject(page.layout_signals)
    if (!signals || !Array.isArray(signals.mid_page_cuts)) return
    const pageNo = pageNoOf(page.page_no) ?? index + 1
    for (const item of signals.mid_page_cuts) {
      const cut = cutOf(item)
      if (cut) pushCut(out, pageNo, cut)
    }
  })

  // ② 段级：segments[i].cut_candidates。元素自带 page_no（后端补的），缺了退回该段首页。
  const segments = Array.isArray(job.segments) ? job.segments : []
  for (const raw of segments) {
    const seg = asObject(raw)
    if (!seg || !Array.isArray(seg.cut_candidates)) continue
    for (const item of seg.cut_candidates) {
      const cut = cutOf(item)
      if (!cut) continue
      const pageNo = cut.page_no ?? pageNoOf(seg.page_start)
      // 连页号都没有的候选无处可画：宁可不动，也不能猜一页贴上去
      if (pageNo == null) continue
      pushCut(out, pageNo, cut)
    }
  }

  const pageKeys = Object.keys(out)
  if (pageKeys.length === 0) return null
  // 按 y 升序：同一页上多条时，标签的上下顺序与页面上看到的一致
  for (const key of pageKeys) out[key]!.sort((a, b) => a.y - b.y)
  return out
}

/**
 * 取某一份素材某一页的切点。
 *
 * 返回 `undefined`（而不是空数组）＝渲染层整块不画：让 `PageCell` 的调用方少一层
 * 「有没有内容」的判断，也让 memo 的依赖保持稳定（同一份草稿反复渲染拿到同一引用）。
 */
export function midPageCutsOf(
  byMi: MidPageCutsByMi | null | undefined,
  mi: number,
  page: number,
): MidPageCut[] | undefined {
  const cuts = byMi?.[String(mi)]?.[String(page)]
  return cuts && cuts.length > 0 ? cuts : undefined
}
