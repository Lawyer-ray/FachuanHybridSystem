/**
 * 从**合同名称**里抽约定的起止日。
 *
 * ═══ 为什么需要 ═══
 * 非诉/顾问合同有一大批只填了 `start_date`、`end_date` 空着（实测 70 份里 27 份），
 * 但律师在自己的合同名里写清楚了区间：
 *
 *   某某酒店管理公司2026-2027顾问专项（2026年4月28日至2027年4月27日）
 *   某某电器有限公司常法（2025年8月25日至2026年8月24日止）
 *
 * 对这些合同，「服务期进度」「续签窗口」两处都算不出来，整屏只剩空态。名称里那段
 * 是律师自己录入的业务事实，把它读出来是有据可依的——但**必须在界面上标成
 * 「名称推断」**，因为它不是合同要素字段，可能与正式合同有出入。
 *
 * ═══ 只认两种明确写法，宁缺毋滥 ═══
 * - 中文：`2026年4月28日至2027年4月27日`（允许 `到` / `-` / `~`，尾缀 `止` 忽略）
 * - 点分：`2025.11.20-2026.11.19`（允许 `.` 或 `-` 分隔）
 *
 * 刻意**不**去猜「2026-2027顾问」这种只有年份的写法：那是服务年度标签，不是区间，
 * 猜出来的 1 月 1 日 / 12 月 31 日会把续签窗口算错两个月。
 *
 * 与后端 admin `contracts/contract/change_form.html` 里的日期提取脚本同源（那边是
 * 编辑时回填表单），口径保持一致：都是「名称里明写了两个日期才认」。
 */

export interface NameTerm {
  /** yyyy-mm-dd */
  from: string
  /** yyyy-mm-dd */
  to: string
}

const CN = /(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日\s*(?:至|到|~|-|—|－)\s*(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日/
const DOT = /(\d{4})[.-](\d{1,2})[.-](\d{1,2})\s*(?:至|到|~|—|－|-)\s*(\d{4})[.-](\d{1,2})[.-](\d{1,2})/

const iso = (y: string, m: string, d: string) =>
  `${y}-${String(Number(m)).padStart(2, '0')}-${String(Number(d)).padStart(2, '0')}`

/** 合法日期的校验：2 月 31 日、13 月这种一律不认 */
function valid(y: string, m: string, d: string): boolean {
  const mo = Number(m)
  const day = Number(d)
  if (mo < 1 || mo > 12 || day < 1 || day > 31) return false
  const dt = new Date(Number(y), mo - 1, day)
  return dt.getFullYear() === Number(y) && dt.getMonth() === mo - 1 && dt.getDate() === day
}

/**
 * 抽合同名称里的起止日。抽不到、日期非法、或起止颠倒 → `null`（不猜）。
 */
export function parseTermFromName(name: string | null | undefined): NameTerm | null {
  if (!name) return null
  const m = CN.exec(name) ?? DOT.exec(name)
  if (!m) return null
  const [, y1, m1, d1, y2, m2, d2] = m
  if (!y1 || !m1 || !d1 || !y2 || !m2 || !d2) return null
  if (!valid(y1, m1, d1) || !valid(y2, m2, d2)) return null
  const from = iso(y1, m1, d1)
  const to = iso(y2, m2, d2)
  if (to <= from) return null
  return { from, to }
}
