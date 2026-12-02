/**
 * 把「出站基线值 → 客户回传值」拆成可高亮的三段（公共前缀 / 差异段 / 公共后缀）。
 *
 * ## 为什么按词元夹逼，而不是按字符
 *
 * 证据核对里的这一对值几乎总是**同一句话换掉几颗数字**：
 * 「违约金 26,928.87 / 标的 374,928.87」vs「违约金 20,000.00 / 标的 368,000.00」。
 * 逐字符夹逼会把两颗金额共有的开头那个「2」当成公共前缀，红框从「6,928.87」才起头——
 * 圈出来的是半颗数字，律师看到的像一只断掉的框，会怀疑自己没看清数。
 * 数字是**不可再分的最小单位**，夹逼就得在词元边界上做：要么整颗圈，要么不圈。
 *
 * 也不用逐字符 LCS：它会把「26」「928」「87」拆成互不相邻的碎片，满屏红点，
 * 反而不如「这一截被改了」清楚。
 *
 * ## 局限
 *
 * - 没有做中文分词：连续中文/字母算一个词元，中文词里改一个字，整段连续中文都会进红框；
 * - 标点与空白逐字符各成一个词元，所以空格增删只会圈出那一个空格。
 *
 * ## 边界
 *
 * - 只有一侧为空（新增/删除）时，整段算差异；
 * - 完全相同 → `changed: ''`，调用方据此显示「一致」；
 * - 两侧词元数不等时，前缀/后缀都不越过较短一侧，字符区间不会越界；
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

/**
 * 词元划分：三条分支互斥且穷举，所以任何输入都会被切满、不留缝。
 *
 * 1. 数字（含千分位与小数点）：`26,928.87` 整颗一个词元——本模块存在的理由；
 * 2. 连续中文/字母：不做分词，一段一个词元；
 * 3. 其余字符（标点、空白、货币符号……）：逐字符各一个词元。
 */
const TOKEN_RE = /\d+(?:[.,]\d+)*|[\p{L}]+|[^\p{L}\d]/gu

function tokenize(text: string): string[] {
  // 词元首尾相接铺满原串，后面把「第几个词元」换算成「字符下标」才只需累加长度
  return text.match(TOKEN_RE) ?? []
}

/** 这些词元在原串里占的字符数（词元是连续切片，宽度即长度之和） */
function widthOf(tokens: string[]): number {
  return tokens.reduce((total, token) => total + token.length, 0)
}

function splitPair(a: string, b: string): PairDiff {
  if (a === b) {
    return { before: { prefix: a, changed: '', suffix: '' }, after: { prefix: b, changed: '', suffix: '' }, same: true }
  }
  const aTokens = tokenize(a)
  const bTokens = tokenize(b)
  const shared = Math.min(aTokens.length, bTokens.length)

  let head = 0
  while (head < shared && aTokens[head] === bTokens[head]) head += 1

  let tail = 0
  // 从尾部往前比，但不越过已经认定相同的前缀（否则两侧会被同一段吃掉）。
  // 上限取 shared - head 而不是 shared：词元数不等时，按 shared 比会把短的一侧切穿。
  while (tail < shared - head && aTokens[aTokens.length - 1 - tail] === bTokens[bTokens.length - 1 - tail]) tail += 1

  const cut = (text: string, tokens: string[]): DiffSide => {
    const prefixChars = widthOf(tokens.slice(0, head))
    const suffixChars = tail > 0 ? widthOf(tokens.slice(tokens.length - tail)) : 0
    return {
      prefix: text.slice(0, prefixChars),
      changed: text.slice(prefixChars, text.length - suffixChars),
      suffix: suffixChars > 0 ? text.slice(text.length - suffixChars) : '',
    }
  }
  return { before: cut(a, aTokens), after: cut(b, bTokens), same: false }
}

/** `expected`（出站基线）→ `actual`（客户回传） */
export function diffPair(expected: string | null | undefined, actual: string | null | undefined): PairDiff {
  return splitPair(expected ?? '', actual ?? '')
}
