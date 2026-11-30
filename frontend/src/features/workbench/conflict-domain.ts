import type { ConflictVerdict } from './api/conflict'

/**
 * 利冲结论的展示层（纯函数，不引 React、不发请求）。
 *
 * ═══ 为什么单拆一层 ═══
 * 后端只回五个枚举值，界面却要同时回答三个问题：这东西有多严重（颜色）、徽标上写
 * 什么（位置只有两三个字，但命中几条必须写出来）、律师接下来该做什么（建议）。这套
 * 映射写进组件里，就会出现「面板上橙色、列表徽标黄色」——同一个结论两副面孔。写成
 * 纯函数，五档映射只有一份，测试直接钉住（见 `conflict-domain.test.ts`）。
 *
 * ═══ 关于 unknown ═══
 * `unknown` 是**没查成**（OA 未登录 / 超时 / 后端报错），不是**没冲突**。所以它拿 muted
 * （灰）而不是 green：绿色会让律师以为「查过了，干净」，而实际上什么都没查。同理，
 * 它的兜底建议必须把「没查成不等于没有冲突」说出来。改配色/改文案时不要顺手把这两条
 * 一起改掉——这是本模块唯一的硬约束。
 */

/** 语义色标（具体 className 交给组件映射，这里只说「意思」） */
export type ConflictTone = 'red' | 'orange' | 'yellow' | 'green' | 'muted'

export interface ConflictTier {
  tone: ConflictTone
  /** 徽标上的短结论 */
  label: string
}

/**
 * 五档 → 展示档位。
 *
 * block 红（不能接）＞ approve 橙（已结案的冲突要审批）＞ review 黄（同所客户 / 同案
 * 他方，人工核）＞ none 绿（干净）＞ unknown 灰（没查成）。
 */
const TIER: Record<ConflictVerdict, ConflictTier> = {
  block: { tone: 'red', label: '冲突' },
  approve: { tone: 'orange', label: '需审批' },
  review: { tone: 'yellow', label: '要核' },
  none: { tone: 'green', label: '无冲突' },
  unknown: { tone: 'muted', label: '未查成' },
}

/** 每档的兜底建议：后端没给 advice（或给了空串）时用它，保证界面上永远有下一步 */
const FALLBACK_ADVICE: Record<ConflictVerdict, string> = {
  block: '不能立项：先走利冲审批，审批通过前不要接触对方当事人。',
  approve: '已结案的冲突仍需审批：提交利冲审批通过后再立项。',
  review: '需要人工核对：确认与本所既有客户/案件是否真的对立后再立项。',
  none: '未发现冲突，可以立项。',
  unknown: '没查成不等于没有冲突：请人工核对当事人后再立项，正式结论以 OA 立项申请的利冲审批为准。',
}

/** 结论 → 展示档位（颜色 + 短标签） */
export function conflictTier(verdict: ConflictVerdict): ConflictTier {
  return TIER[verdict]
}

/**
 * 徽标文案：有命中的三档带上条数（「冲突 2」「要核 1」），
 * `none` / `unknown` 一律不带数——「无冲突 0」读起来像「查了 0 条所以没有」，
 * 而「未查成 0」更像查过且干净，两种误解都在这个位置上最贵。
 */
export function conflictBadgeText(verdict: ConflictVerdict, total: number): string {
  const { label } = TIER[verdict]
  const counting = verdict === 'block' || verdict === 'approve' || verdict === 'review'
  // total > 0 才带数：后端若判了 block 却回 0 条（数据异常），宁可只显示「冲突」，
  // 也不能显示「冲突 0」让人以为是个可以忽略的告警。
  if (!counting || !(total > 0)) return label
  return `${label} ${total}`
}

/** 该档的兜底建议（不看后端返回，五档各一句） */
export function conflictFallbackAdvice(verdict: ConflictVerdict): string {
  return FALLBACK_ADVICE[verdict]
}

/** 后端 advice 优先，空串/空白/缺省时退回该档兜底建议 */
export function conflictAdvice(verdict: ConflictVerdict, advice?: string | null): string {
  const given = advice?.trim()
  return given ? given : FALLBACK_ADVICE[verdict]
}
