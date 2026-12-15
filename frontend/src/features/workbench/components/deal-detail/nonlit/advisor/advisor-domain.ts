/**
 * 常年顾问 · 工作台纯逻辑（**输入全部来自真实数据**）
 *
 * 这一屏回答三个问题：**服务期走到哪了**、**每个月做了多少事**、**要不要续签**。
 * 三个口径都收在这里，组件只负责画——口径可单测，跨天刷新时数值也不会因为
 * 谁把百分比四舍五入写错而前后打架。
 *
 * ═══ 数据来源（原先是 `DEMO_NL3_*`，已全部下线） ═══
 * - 服务期：合同 `start_date` / `end_date` + 今天；
 * - 事项：合同文件夹 `2-办案/` 下的日期目录（`useServiceItems` 扫盘结果）。
 *
 * **不编数据**：合同没填到期日、文件夹里没有事项，这里一律返回 `null` / 空数组，
 * 由组件出空态。宁可显示「未设置到期日」，也不拿一个像真的一样的数字顶上。
 */

import type { ServiceItem } from '../../ServiceItemStream'

const MS_PER_DAY = 86400000

/** 解析 yyyy-mm-dd 为**本地**零点；非法/空串返回 null（不用 Date.parse，避免 UTC 偏移差一天） */
function parseYmd(s: string | null | undefined): Date | null {
  if (!s) return null
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(s)
  if (!m) return null
  const d = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]))
  return Number.isNaN(d.getTime()) ? null : d
}

const clamp = (n: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, n))

/* ═══════════════════════════════════════════════════════════
 * ① 服务期进度
 * ═══════════════════════════════════════════════════════════ */

export interface TermProgress {
  /** 合同约定的总天数 */
  contractDays: number
  /** 已走过的天数（今天早于起始日时为 0） */
  usedDays: number
  /** 剩余天数（已过期为 0） */
  remainDays: number
  /** 已用百分比，0–100 取整 */
  pct: number
  /** 是否已过期 */
  expired: boolean
  /** 是否还没开始 */
  notStarted: boolean
}

/**
 * 服务期进度。
 *
 * 返回 `null` 的唯一条件是**合同没有可用的起止日**——那是真缺数据，
 * 不是「算不出来就假装 0 天」。缺 `end_date` 在真实合同里很常见（只填了
 * 起始日的框架协议），页面必须能说「未设置到期日」。
 */
export function serviceTerm(
  from: string | null | undefined,
  to: string | null | undefined,
  today: string,
): TermProgress | null {
  const f = parseYmd(from)
  const t = parseYmd(to)
  const n = parseYmd(today)
  if (!f || !t || !n) return null
  const contractDays = Math.round((t.getTime() - f.getTime()) / MS_PER_DAY)
  if (!(contractDays > 0)) return null
  const elapsed = Math.round((n.getTime() - f.getTime()) / MS_PER_DAY)
  const usedDays = clamp(elapsed, 0, contractDays)
  return {
    contractDays,
    usedDays,
    remainDays: Math.max(0, contractDays - usedDays),
    pct: Math.round((usedDays / contractDays) * 100),
    // 到期日当天仍算服务期内：服务期含首尾两天，次日才「已届满」
    expired: elapsed > contractDays,
    notStarted: elapsed < 0,
  }
}

/* ═══════════════════════════════════════════════════════════
 * ② 逐月事项分布
 * ═══════════════════════════════════════════════════════════ */

export interface MonthBar {
  /** yyyy-mm */
  month: string
  /** 显示用（「11月」） */
  label: string
  count: number
  /** 柱高比例 0–1（按峰值归一） */
  ratio: number
}

/**
 * 服务期覆盖的月份键（yyyy-mm）。
 *
 * 首尾不足整月也算：合同 04-28 起、次年 04-27 止，律师会在这 12 个自然月里干活，
 * 少一个月就意味着月末那几天的事项无处安放。
 */
export function termMonths(from: string | null | undefined, to: string | null | undefined): string[] {
  const f = parseYmd(from)
  const t = parseYmd(to)
  if (!f || !t || t < f) return []
  const out: string[] = []
  const cur = new Date(f.getFullYear(), f.getMonth(), 1)
  const end = new Date(t.getFullYear(), t.getMonth(), 1)
  // 上限 120 个月：异常数据（1990→2099）不该把柱子画成一根针
  while (cur <= end && out.length < 120) {
    out.push(`${cur.getFullYear()}-${String(cur.getMonth() + 1).padStart(2, '0')}`)
    cur.setMonth(cur.getMonth() + 1)
  }
  return out
}

/**
 * 把事项按月份计数，返回与 `months` 一一对应的柱。
 *
 * 空 `months`（合同没填日期）时退化成「事项里出现过的月份」，这样至少能看出
 * 工作量分布，而不是整张卡消失。
 */
export function monthCounts(items: Array<{ date: string }>, months: string[]): MonthBar[] {
  const counted = new Map<string, number>()
  for (const it of items) {
    const key = it.date.slice(0, 7)
    if (key.length !== 7) continue
    counted.set(key, (counted.get(key) ?? 0) + 1)
  }
  const keys = months.length > 0 ? months : [...counted.keys()].sort()
  if (keys.length === 0) return []
  const peak = Math.max(1, ...keys.map((k) => counted.get(k) ?? 0))
  return keys.map((month) => {
    const count = counted.get(month) ?? 0
    return {
      month,
      label: `${Number(month.slice(5))}月`,
      count,
      // 最矮给 2%：否则「这个月没记事项」和「柱子被裁掉」分不清
      ratio: count === 0 ? 0 : Math.max(0.02, count / peak),
    }
  })
}

/* ═══════════════════════════════════════════════════════════
 * ③ 事项小结
 * ═══════════════════════════════════════════════════════════ */

export interface ItemTally {
  /** 全部事项数 */
  total: number
  /** 已交付（事项目录下有文件） */
  delivered: number
  /** 进行中（有日期但还没文件） */
  doing: number
  /** 交付率 0–100，无事项时为 0 */
  deliveredPct: number
  /** 最近一条事项（按 date 倒序的第一条） */
  latest: ServiceItem | null
}

export function itemTally(items: ServiceItem[]): ItemTally {
  const delivered = items.filter((i) => i.status === 'done').length
  const doing = items.length - delivered
  return {
    total: items.length,
    delivered,
    doing,
    deliveredPct: items.length > 0 ? Math.round((delivered / items.length) * 100) : 0,
    latest: items.find((i) => i.date) ?? items[0] ?? null,
  }
}

/* ═══════════════════════════════════════════════════════════
 * ④ 续签建议
 * ═══════════════════════════════════════════════════════════ */

export type RenewVerdict = 'renew' | 'renegotiate' | 'hold'

export interface RenewSignal {
  key: string
  label: string
  /** 读数（「140 天」「67%」） */
  value: string
  tone: 'green' | 'yellow' | 'red' | 'neutral'
  /** 判断依据 */
  reason: string
}

export interface RenewSuggestion {
  verdict: RenewVerdict
  /** 一句话结论 */
  headline: string
  signals: RenewSignal[]
  /** 建议动作 */
  actions: string[]
  /** 建议报价：有合同金额时按系数算，没有则 null */
  suggestedFee: number | null
  /** 建议系数（1 = 维持原价） */
  factor: number
}

export interface RenewInput {
  term: TermProgress | null
  tally: ItemTally
  /** 合同固定收费；null = 没填，报价一栏只给系数不给金额 */
  baseFee: number | null
  /** 合同到期日（yyyy-mm-dd），用于把「剩余天数」说成人话 */
  endDate: string
}

/** 续签窗口 90 天、紧急 30 天：常法谈价 + 内部审批 + 用印一般要两个月起 */
export const RENEW_WINDOW_DAYS = 90
export const RENEW_URGENT_DAYS = 30
/** 交付率低于这个数，说明这一年服务没跑起来，续签前先复盘 */
export const LOW_DELIVERY_PCT = 60

/**
 * 续签建议。
 *
 * 三条真规则（口径与原先的演示版一致，只是输入换成了真实合同与真实事项）：
 *
 * 1. 剩余 ≤ 30 天 → 紧急；≤ 90 天 → 进入续签窗口；
 * 2. 交付率 < 60% → 服务没跑起来，建议先复盘再谈（**不涨价**）；
 * 3. 窗口内 + 交付率高 → 说明客户用得实，按 1.2 系数调价续签。
 *
 * 合同没有到期日时返回 `null`：剩余天数算不出来，「该不该续签」就是猜。
 */
export function buildRenewSuggestion(input: RenewInput): RenewSuggestion | null {
  const { term, tally, baseFee, endDate } = input
  if (!term) return null

  const { remainDays, expired } = term
  const inWindow = !expired && remainDays <= RENEW_WINDOW_DAYS
  const urgent = !expired && remainDays <= RENEW_URGENT_DAYS
  const weak = tally.total === 0 || tally.deliveredPct < LOW_DELIVERY_PCT

  // weak 优先于 expired：规则 2「交付率 < 60% 先复盘不涨价」对已过期合同同样成立
  const verdict: RenewVerdict = weak ? 'hold' : expired ? 'renegotiate' : inWindow && tally.deliveredPct >= 80 ? 'renegotiate' : 'renew'
  const factor = verdict === 'hold' ? 1 : verdict === 'renegotiate' ? 1.2 : 1.1
  const suggestedFee = baseFee != null ? Math.round((baseFee * factor) / 100) * 100 : null

  const signals: RenewSignal[] = [
    {
      key: 'term',
      label: '合同剩余天数',
      value: expired ? '已到期' : `${remainDays} 天`,
      tone: expired ? 'red' : urgent ? 'red' : inWindow ? 'yellow' : 'green',
      reason: expired
        ? `合同已于 ${endDate} 到期，须立刻确认是否续签`
        : urgent
          ? `已进入到期前 ${RENEW_URGENT_DAYS} 天，须本周发起续签`
          : inWindow
            ? `已进入到期前 ${RENEW_WINDOW_DAYS} 天续签窗口（到期 ${endDate}）`
            : `尚未进入续签窗口（到期 ${endDate}）`,
    },
    {
      key: 'delivery',
      label: '事项交付率',
      value: `${tally.deliveredPct}%`,
      tone: tally.total === 0 ? 'neutral' : weak ? 'yellow' : 'green',
      reason:
        tally.total === 0
          ? '本合同文件夹里还没有事项目录，无法判断服务量'
          : `${tally.total} 项事项中 ${tally.delivered} 项已有交付物，${tally.doing} 项待交付`,
    },
    {
      key: 'volume',
      label: '累计事项',
      value: `${tally.total} 项`,
      tone: tally.total === 0 ? 'neutral' : tally.total >= 8 ? 'green' : 'neutral',
      reason:
        tally.total === 0
          ? '尚未从合同文件夹读到事项'
          : tally.latest
            ? `最近一条：${tally.latest.date} ${tally.latest.title}`
            : '已读到事项，但都没有日期',
    },
  ]

  const actions: string[] =
    verdict === 'hold'
      ? [
          '先与客户复盘这一年实际用到的服务，把「为什么用量低」说清楚',
          '续签窗口打开后再发续签函，避免过早暴露续签意图',
          '考虑降配或改为按小时计费，把报价和服务量对齐',
        ]
      : verdict === 'renegotiate'
        ? [
            `按 ${factor.toFixed(1)} 系数起草续签报价${suggestedFee != null ? `（约 ${suggestedFee.toLocaleString('zh-CN')} 元）` : ''}`,
            '把本年度事项清单与服务报告作为续签依据一并发出',
            `在 ${endDate} 前 60 天发出续签函，留出谈价与用印时间`,
          ]
        : [
            '按原价起草续签函，服务范围与上年一致',
            '附本年度服务事项清单作为续签依据',
            `在 ${endDate} 前 45 天发出续签函`,
          ]

  const headline =
    verdict === 'hold'
      ? `服务量偏低（${tally.total} 项、交付率 ${tally.deliveredPct}%），建议先复盘再谈续签`
      : verdict === 'renegotiate'
        ? expired
          ? `合同已到期，建议按 ${factor.toFixed(1)} 系数调价续签`
          : `交付率 ${tally.deliveredPct}% 且进入续签窗口，建议按 ${factor.toFixed(1)} 系数调价续签`
        : `${expired ? '已到期' : `还剩 ${remainDays} 天`}，服务量与交付率均正常，按原价续签即可`

  return { verdict, headline, signals, actions, suggestedFee, factor }
}
