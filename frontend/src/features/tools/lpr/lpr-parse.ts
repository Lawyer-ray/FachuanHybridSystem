/**
 * LPR 利息计算器智能粘贴解析器（TS 移植版）。
 *
 * 原实现：`backend/apps/finance/static/finance/js/lpr-parse.js`（Django admin
 * 计算器页面使用）。规则逐条照搬，返回值结构保持一致：
 * - 本金：`以 100,000.00元为基数` / `本金 100000`
 * - 起始日期：`自2025年1月1日起`（兼容 `/` `-` `.`）
 * - 结束日期：优先 `暂计至...`，其次 `至...止`；`至实际清偿之日止` 取今天 + warning
 * - 利率优先级：迟延履行 → LPR（含倍数）→ 日万分之（支持中文数字）→ 年利率 N%
 * - 年天数：`365天` / `360天`
 * - 缺项统一进 warnings，不抛错
 */

export type LprParseRateMode = 'lpr' | 'custom' | 'delay' | null
export type LprParseRateType = '1y' | '5y' | null
export type LprParseRateUnit = 'percent' | 'permille' | 'permyriad' | null

export interface ParseInterestClaimResult {
  principal: string | null
  start_date: string | null
  end_date: string | null
  rate_mode: LprParseRateMode
  rate_type: LprParseRateType
  multiplier: number | null
  custom_rate_unit: LprParseRateUnit
  custom_rate_value: number | null
  year_days: number | null
  matched: {
    principal: boolean
    start_date: boolean
    end_date: boolean
    rate: boolean
  }
  warnings: string[]
}

const CN_DIGITS: Record<string, number> = {
  零: 0,
  一: 1,
  二: 2,
  三: 3,
  四: 4,
  五: 5,
  六: 6,
  七: 7,
  八: 8,
  九: 9,
}

function formatDate(year: string | number, month: string | number, day: string | number): string | null {
  const y = parseInt(String(year), 10)
  const m = parseInt(String(month), 10)
  const d = parseInt(String(day), 10)
  if (isNaN(y) || isNaN(m) || isNaN(d)) return null
  if (m < 1 || m > 12 || d < 1 || d > 31) return null
  const check = new Date(y, m - 1, d)
  if (check.getFullYear() !== y || check.getMonth() !== m - 1 || check.getDate() !== d) {
    return null
  }
  const mm = m < 10 ? '0' + m : '' + m
  const dd = d < 10 ? '0' + d : '' + d
  return y + '-' + mm + '-' + dd
}

function parseRateNumber(token: string | null | undefined): number | null {
  const raw = String(token == null ? '' : token).replace(/[,\s，]/g, '')
  if (!raw) return null
  if (/^[0-9]+(?:\.[0-9]+)?$/.test(raw)) return Number(raw)
  const tenIdx = raw.indexOf('十')
  if (tenIdx !== -1) {
    const left = raw.slice(0, tenIdx)
    const right = raw.slice(tenIdx + 1)
    const tens = left === '' ? 1 : CN_DIGITS[left]
    const ones = right === '' ? 0 : CN_DIGITS[right]
    if (tens === undefined || ones === undefined) return null
    if (tens < 1 || tens > 9 || ones < 0 || ones > 9) return null
    return tens * 10 + ones
  }
  if (raw.length === 1) return CN_DIGITS[raw] ?? null
  return null
}

/** 利率识别：迟延履行 → LPR → 日万分之 → 年利率（与 admin 版同优先级） */
function parseRate(source: string, result: ParseInterestClaimResult): void {
  if (/迟延履行/.test(source) && /(?:加倍|债务利息)/.test(source)) {
    result.rate_mode = 'delay'
    result.matched.rate = true
    return
  }
  const lprMatch = source.match(/(一年期|五年期(?:以上)?|1年期)?\s*(?:贷款市场报价利率|LPR)/i)
  if (lprMatch) {
    result.rate_mode = 'lpr'
    result.rate_type = lprMatch[1] && lprMatch[1].startsWith('五年期') ? '5y' : '1y'
    result.multiplier = 1
    let multMatch = source.match(/(?:LPR|贷款市场报价利率)[^0-9]{0,10}(\d+(?:\.\d+)?)\s*倍/i)
    if (!multMatch) multMatch = source.match(/的\s*(\d+(?:\.\d+)?)\s*倍/)
    if (multMatch) {
      const multNum = Number(multMatch[1] ?? '')
      if (isFinite(multNum) && multNum > 0) result.multiplier = multNum
    }
    result.matched.rate = true
    return
  }
  const permyriadMatch = source.match(/(?:按日|每日|按)\s*万分之\s*([零一二三四五六七八九十\d.]+)/)
  if (permyriadMatch) {
    const permyriadValue = parseRateNumber(permyriadMatch[1])
    if (permyriadValue !== null) {
      result.rate_mode = 'custom'
      result.custom_rate_unit = 'permyriad'
      result.custom_rate_value = permyriadValue
      result.matched.rate = true
      return
    }
  }
  let annualMatch = source.match(/(?:按)?年利率\s*([\d.]+)\s*%/)
  if (!annualMatch) annualMatch = source.match(/百分之([\d.]+)/)
  if (annualMatch) {
    const annualValue = Number(annualMatch[1] ?? '')
    if (isFinite(annualValue)) {
      result.rate_mode = 'custom'
      result.custom_rate_unit = 'percent'
      result.custom_rate_value = annualValue
      result.matched.rate = true
    }
  }
}

export function parseInterestClaimText(text: string): ParseInterestClaimResult {
  const warnings: string[] = []
  const result: ParseInterestClaimResult = {
    principal: null,
    start_date: null,
    end_date: null,
    rate_mode: null,
    rate_type: null,
    multiplier: null,
    custom_rate_unit: null,
    custom_rate_value: null,
    year_days: null,
    matched: { principal: false, start_date: false, end_date: false, rate: false },
    warnings,
  }

  try {
    const source = typeof text === 'string' ? text : text == null ? '' : String(text)

    // 1. 本金
    let principalMatch = source.match(/以\s*(?:人民币)?\s*([0-9][0-9,，]*(?:\.[0-9]+)?)\s*元\s*为基数/)
    if (!principalMatch) {
      principalMatch = source.match(/本金\s*(?:人民币)?\s*([0-9][0-9,，]*(?:\.[0-9]+)?)/)
    }
    if (principalMatch) {
      const principalNum = Number((principalMatch[1] ?? '').replace(/[,，]/g, ''))
      if (isFinite(principalNum)) {
        result.principal = principalNum.toFixed(2)
        result.matched.principal = true
      }
    }
    if (!result.matched.principal) warnings.push('未识别到本金金额，请手动填写')

    // 2. 起始日期
    const startMatch = source.match(
      /自\s*(\d{4})\s*[年/\-.]\s*(\d{1,2})\s*[月/\-.]\s*(\d{1,2})\s*日?\s*起/,
    )
    if (startMatch) {
      result.start_date = formatDate(startMatch[1] ?? '', startMatch[2] ?? '', startMatch[3] ?? '')
      if (result.start_date) result.matched.start_date = true
    }
    if (!result.matched.start_date) warnings.push('未识别到起始日期，请手动填写')

    // 3. 结束日期：暂计至 优先，其次 至...止
    const endMatch =
      source.match(/暂计至\s*(\d{4})\s*[年/\-.]\s*(\d{1,2})\s*[月/\-.]\s*(\d{1,2})\s*日?\s*止?/) ??
      source.match(/(?:暂计)?至\s*(\d{4})\s*[年/\-.]\s*(\d{1,2})\s*[月/\-.]\s*(\d{1,2})\s*日?\s*止?/)
    if (endMatch) {
      result.end_date = formatDate(endMatch[1] ?? '', endMatch[2] ?? '', endMatch[3] ?? '')
      if (result.end_date) result.matched.end_date = true
    }
    if (!result.matched.end_date && /至\s*(?:实际清偿之日|还清之日|实际给付之日)/.test(source)) {
      const today = new Date()
      result.end_date = formatDate(today.getFullYear(), today.getMonth() + 1, today.getDate())
      if (result.end_date) {
        result.matched.end_date = true
        warnings.push('未写暂计截止日，已按今天作为结束日期')
      }
    }
    if (!result.matched.end_date) warnings.push('未识别到结束日期，请手动填写')

    // 4. 利率
    parseRate(source, result)
    if (!result.matched.rate) warnings.push('未识别利率，请手动选择')

    // 5. 年天数（可选）
    if (/365\s*天/.test(source)) result.year_days = 365
    else if (/360\s*天/.test(source)) result.year_days = 360
  } catch {
    warnings.push('文本解析失败，请手动填写')
  }

  return result
}
