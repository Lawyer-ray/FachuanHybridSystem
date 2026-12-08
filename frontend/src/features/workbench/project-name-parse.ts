/**
 * 项目名的**结构化解析**：把一句「甲诉乙买卖合同纠纷一案」切成可用的标签。
 *
 * ═══ 为什么要解析 ═══
 * 律师写项目名是有固定句式的：`[原告]诉[被告][案由]`。这三段**都是系统里已有的数据**
 * （当事人来自 Client 库、案由来自 causes 词库），所以输入时不该让人裸敲——
 * 应该边打边给候选，并把已经认出来的部分显示成标签，让人一眼看到「系统怎么理解这个名字」。
 *
 * ═══ 解析规则（刻意保守）═══
 * 1. 去掉尾缀：`一案` / `案件` / `案`；
 * 2. 以第一个**独立成词**的 `诉` 切分：左边 = 原告方，右边 = 被告方 + 案由；
 * 3. 当事人之间用 `、` `，` `和` `及` 分隔；
 * 4. 案由**只认词库里有的**（传 `knownCauses`）：从右侧尾部做最长匹配。
 *    认不出来就整段留在被告里，**不猜**——猜错比不切更糟（会把公司名截断成案由）。
 */

export interface ParsedProjectName {
  /** 原告/申请人（`诉` 左侧，可能多人） */
  claimants: string[]
  /** 被告/被申请人（`诉` 右侧去掉案由后的部分） */
  defendants: string[]
  /** 认出来的案由（词库匹配）；空串 = 没认出来 */
  cause: string
}

const TAIL_SUFFIXES = ['一案', '案件', '案']
const PARTY_SEPARATORS = /[、，,和及]/

/**
 * `诉` 不一定都是分隔符。
 *
 * 诉讼 / 起诉 / 反诉 / 撤诉 / 自诉 / 胜诉 / 败诉 / 公诉 / 控诉 / 申诉 里的「诉」是词的一部分，
 * 拿它当分隔符会凭空造出当事人：合同识别的草稿名「某某贸易有限公司_买卖合同纠纷一审、
 * 二审诉讼代理」会被切成原告「某某贸易有限公司_买卖合同纠纷一审」「二审」+ 被告「讼代理」——
 * 三个都是假的，还都会被拿去查利冲。所以只认**前后都不成词**的那个「诉」。
 */
const NOT_BEFORE_SEPARATOR = new Set(['起', '反', '撤', '胜', '败', '自', '公', '控', '申'])

/** 第一个可作分隔符的「诉」的下标；找不到返回 -1（整句不拆，见文件头「刻意保守」） */
export function findPartySeparator(text: string): number {
  for (let i = 0; i < text.length; i += 1) {
    if (text[i] !== '诉') continue
    if (text[i + 1] === '讼') continue
    const before = text[i - 1]
    if (before != null && NOT_BEFORE_SEPARATOR.has(before)) continue
    return i
  }
  return -1
}

/** 去掉「一案 / 案件 / 案」这类句尾 */
export function stripTail(text: string): string {
  let out = text.trim()
  for (const suffix of TAIL_SUFFIXES) {
    if (out.endsWith(suffix) && out.length > suffix.length) {
      out = out.slice(0, -suffix.length).trim()
      break
    }
  }
  return out
}

function splitParties(text: string): string[] {
  return text
    .split(PARTY_SEPARATORS)
    .map((s) => s.trim())
    .filter(Boolean)
}

/**
 * 从右侧尾部找最长匹配的案由。
 *
 * 只做**后缀匹配**：案由一定在句尾（`…买卖合同纠纷`），而当事人名在公司全称里也可能
 * 含「纠纷」二字（如「XX纠纷调解中心」），所以不能全文找。
 */
export function matchCauseFromTail(text: string, knownCauses: string[]): { cause: string; head: string } {
  let best = ''
  for (const cause of knownCauses) {
    if (!cause) continue
    if (text.endsWith(cause) && cause.length > best.length) best = cause
  }
  if (!best) return { cause: '', head: text }
  return { cause: best, head: text.slice(0, text.length - best.length).trim() }
}

export function parseProjectName(raw: string, knownCauses: string[] = []): ParsedProjectName {
  const text = stripTail(raw)
  if (!text) return { claimants: [], defendants: [], cause: '' }

  const idx = findPartySeparator(text)
  if (idx < 0) {
    // 没有可作分隔符的「诉」：整句可能是「非诉专项」「顾问」「诉讼代理」之类，不强拆
    return { claimants: [], defendants: [], cause: '' }
  }

  const claimants = splitParties(text.slice(0, idx))
  const right = text.slice(idx + 1).trim()
  const { cause, head } = matchCauseFromTail(right, knownCauses)
  const defendants = splitParties(head)
  return { claimants, defendants, cause }
}

/** 光标所在的「正在输入的片段」：往回找到最近的 `诉`/分隔符/空格 */
export function activeFragment(text: string, caret: number): { start: number; end: number; value: string } {
  const before = text.slice(0, caret)
  let start = 0
  for (let i = before.length - 1; i >= 0; i -= 1) {
    const ch = before[i]!
    if (ch === '诉' || ch === ' ' || ch === '、' || ch === '，' || ch === ',') {
      start = i + 1
      break
    }
  }
  return { start, end: caret, value: before.slice(start) }
}

/**
 * 把光标处的片段换成选中值。
 *
 * ═══ 选案由时为什么要「只吃掉已输入的那半截」═══
 * 片段是按分隔符切的（`诉`/`、`/空格），所以打「甲诉乙买卖」时光标片段是 `乙买卖`——
 * 整段替换会把被告「乙」一起删掉。规则改成：**片段末尾那截已经是案由前缀的部分**才替换，
 * 前面的部分保留（`乙` + `买卖合同纠纷`）。候选高亮时用户看到的就是「补全」的效果。
 */
export function replaceFragment(
  text: string,
  fragment: { start: number; end: number },
  value: string,
  causeNames: string[] = [],
): { text: string; caret: number } {
  const frag = text.slice(fragment.start, fragment.end)

  if (causeNames.includes(value)) {
    let cut = 0
    for (let n = Math.min(frag.length, value.length); n > 0; n -= 1) {
      if (value.startsWith(frag.slice(frag.length - n))) {
        cut = n
        break
      }
    }
    const keep = frag.slice(0, frag.length - cut)
    const merged = text.slice(0, fragment.start) + keep + value + text.slice(fragment.end)
    return { text: merged, caret: fragment.start + keep.length + value.length }
  }

  const merged = text.slice(0, fragment.start) + value + text.slice(fragment.end)
  // 选的是**当事人**：后面还没写「诉」就自动补一个，省得手动打
  if (!merged.includes('诉')) {
    const withSu = `${merged}诉`
    return { text: withSu, caret: withSu.length }
  }
  return { text: merged, caret: fragment.start + value.length }
}
