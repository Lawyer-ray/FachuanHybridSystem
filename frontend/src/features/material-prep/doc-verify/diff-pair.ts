/**
 * 把「出站基线值 → 客户回传值」拆成可高亮的三段（公共前缀 / 差异段 / 公共后缀）。
 *
 * ## 为什么不用通用 diff 算法
 *
 * 证据核对里的这一对值几乎总是**同一句话改了中间一小截**：
 * 「违约金 26,928.87 / 标的 374,928.87」vs「违约金 20,000.00 / 标的 368,000.00」。
 * 逐字符 LCS 会把「26」「928」「87」拆成一串互不相邻的碎片，律师看到的是一片红点，
 * 反而不如直接告诉他「从头到尾巴都换掉了」清楚——前缀/后缀夹逼给出的差异段
 * 是**连续**的，正好对应律师心里的「这一处被改了」。
 *
 * ## 边界
 *
 * - 只有一侧为空（新增/删除）时，整段算差异；
 * - 完全相同 → `changed: ''`，调用方据此显示「一致」；
 * - 纯函数、无 DOM：放 `doc-verify/` 下便于单独测。
 */

export interface DiffSide {
  /** 差异段之前的部分 */
  prefix: string
  /** 差异段（就是要在界面上框出来的那一截） */
  changed: string
  /** 差异段之后的部分 */
  suffix: string
}

export interface PairDiff {
  before: DiffSide
  after: DiffSide
  /** 两侧真的一样时为 true（调用方据此显示「一致」，不要画红框） */
  same: boolean
}

function splitPair(a: string, b: string): PairDiff {
  if (a === b) {
    return { before: { prefix: a, changed: '', suffix: '' }, after: { prefix: b, changed: '', suffix: '' }, same: true }
  }
  const max = Math.min(a.length, b.length)
  let head = 0
  while (head < max && a[head] === b[head]) head += 1

  let tail = 0
  // 从尾部往前比，但不越过已经认定相同的前缀（否则两侧会被同一段吃掉）
  while (tail < max - head && a[a.length - 1 - tail] === b[b.length - 1 - tail]) tail += 1

  const cut = (text: string): DiffSide => ({
    prefix: text.slice(0, head),
    changed: text.slice(head, text.length - tail),
    suffix: tail > 0 ? text.slice(text.length - tail) : '',
  })
  return { before: cut(a), after: cut(b), same: false }
}

/** `expected`（出站基线）→ `actual`（客户回传） */
export function diffPair(expected: string | null | undefined, actual: string | null | undefined): PairDiff {
  return splitPair(expected ?? '', actual ?? '')
}
