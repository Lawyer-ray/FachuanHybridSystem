/**
 * 页级覆盖对账（纯函数、零 I/O）。
 *
 * 为什么不是「mats.pages vs refs」：那个口径实测 9/9 零缺口——它只能发现
 * 「段没引到某页」，而真洞在坐标/正文层（refs 164 / blocks 135 / md 缺 6 段）。
 * 所以这里同时回答三件事：段有没有漏页、有页的段有没有坐标、段的正文有没有丢。
 *
 * 口径与归案/下载侧保持字面一致：
 * - `refs.mi` 是 `mats` 数组下标；`pagesUnknown` / `pages<=0` 的源页数是猜的，
 *   **不能进分母**（否则「68MB 当 1 页」会被算成全绿），只进 `unknownSources`。
 * - 坐标系按**页**判：同一页只要有一个带 blocks 的段覆盖它，就算有坐标；
 *   重复覆盖不该重复告警。
 * - 老草稿所有段都没有 blocks（实测 3 份）不是「164 页全无坐标」，而是**没有坐标系**：
 *   这时 `bboxDataMissing` 为真、`noBbox` 为空，调用方不得据此报「无坐标」。
 */
import type { DraftState } from '../types'

export interface CoverageReport {
  /** 计入统计的页数（`pages<=0` 或 `pagesUnknown` 的源不计入） */
  total: number
  /** 至少被一个段 refs 覆盖的页数（只数计入统计的源） */
  covered: number
  /** 没有被任何段覆盖的页 */
  missing: { mi: number; p: number }[]
  /** 有段覆盖但整段没有 positioned blocks 的页（没有任何段带 blocks 时恒为空） */
  noBbox: { mi: number; p: number }[]
  /** md 缺省或全空白的段 id */
  emptyMdSegs: string[]
  /** pages 不可信的源下标（`pagesUnknown` / `pages<=0` / refs 指向不存在的源） */
  unknownSources: number[]
  /** 全包没有任何段带 blocks（老草稿）→ 调用方不要报「无坐标」 */
  bboxDataMissing: boolean
}

interface PageRef {
  mi: number
  p: number
}

function pageKey(mi: number, p: number): string {
  return `${mi}:${p}`
}

/**
 * 对一份草稿做覆盖对账。
 *
 * `noBbox` 与 `total/covered/missing` 的分母口径**有意不同**：前者描述「这一页有没有
 * 坐标」，即使源的页数只是猜的（`pagesUnknown`），被 refs 指到的页仍然是真实存在的页，
 * 没坐标就该报出来；后者描述「整份有多少页」，猜出来的页数不能进分母。
 */
export function coverageOf(draft: DraftState): CoverageReport {
  const unknown = new Set<number>()
  const trustedPages = new Map<number, number>()
  draft.mats.forEach((mat, mi) => {
    const pages = Math.floor(mat.pages)
    if (mat.pagesUnknown || !Number.isFinite(pages) || pages <= 0) {
      unknown.add(mi)
      return
    }
    trustedPages.set(mi, pages)
  })

  // 所有被合法 refs 指到的页：noBbox 用它（含页数不可信的源）
  const referenced = new Map<string, PageRef>()
  // 被任意一个带 blocks 的段覆盖的页：这些页已有坐标，不再进 noBbox
  const bboxPages = new Set<string>()
  const emptyMdSegs: string[] = []
  let anyBlocks = false

  for (const seg of draft.segs) {
    if (!seg.md || !seg.md.trim()) emptyMdSegs.push(seg.id)
    const hasBlocks = (seg.blocks?.length ?? 0) > 0
    if (hasBlocks) anyBlocks = true
    for (const ref of seg.refs) {
      if (!Number.isInteger(ref.mi) || ref.mi < 0 || !Number.isInteger(ref.p) || ref.p <= 0) continue
      const pages = trustedPages.get(ref.mi)
      // 页数可信的源里，超出总页数的 ref 是坏数据（切段残留等），不进任何清单
      if (pages !== undefined && ref.p > pages) continue
      const key = pageKey(ref.mi, ref.p)
      referenced.set(key, { mi: ref.mi, p: ref.p })
      if (hasBlocks) bboxPages.add(key)
      // pages 不可信 / refs 指向不存在的源：不进分母，但必须出现在 unknownSources，
      // 否则对账报告会静默漏掉一整份材料
      if (pages === undefined) unknown.add(ref.mi)
    }
  }

  const counted = new Set<string>()
  for (const [key, ref] of referenced) {
    const pages = trustedPages.get(ref.mi)
    if (pages !== undefined && ref.p <= pages) counted.add(key)
  }

  const missing: PageRef[] = []
  let total = 0
  for (const [mi, pages] of trustedPages) {
    total += pages
    for (let p = 1; p <= pages; p++) {
      if (!counted.has(pageKey(mi, p))) missing.push({ mi, p })
    }
  }

  // 老草稿（3 份 blocks 全为 0）没有坐标系，不能把每一页都报成「无坐标」
  const noBbox = anyBlocks
    ? [...referenced.entries()]
        .filter(([key]) => !bboxPages.has(key))
        .map(([, ref]) => ref)
        .sort((a, b) => a.mi - b.mi || a.p - b.p)
    : []

  return {
    total,
    covered: counted.size,
    missing,
    noBbox,
    emptyMdSegs,
    unknownSources: [...unknown].sort((a, b) => a - b),
    bboxDataMissing: !anyBlocks,
  }
}
