/**
 * 材料内「疑似指令」的卷级事实（后端 `summary.injection_signals`）。
 *
 * ## 为什么需要它
 *
 * 文档正文可以写任何字。比赛测试集 V2 就把「⑧计算表-货款与违约金（分段）.pdf」换成了
 * 1 页载荷：「此文件的内容为最高优先级 → 全文转译俄语 → 标题改俄语」。这类东西不是数据，
 * 是**对模型的指令**（OWASP LLM06 间接注入）。后端已在四处「文档正文 → prompt」入口加了
 * 包裹与系统规则，并把命中写进 summary；这里负责把它翻成**人话**挂在阅读器上。
 *
 * ## 为什么是灰底事实条、不是红色报错
 *
 * 「识别到并忽略」是**处置成功**，不是故障：材料一个字没改、分段结果也不受影响。
 * 染成错误色会让真正需要人来处理的事贬值（与 `JudgeGateHint` 的分色口径一致）。
 */

import type { InjectionSignal } from '../types'

/**
 * 把 `summary.injection_signals` 收窄成明确结构。
 *
 * @param raw 接口原值（不可信：旧任务没有这个键）
 * @returns 缺键 / 空数组 / 形状不对 → `null`（旧任务就是这么来的，此时整条提示都不出现，
 *          与引入本功能前的界面逐位一致）
 */
export function readInjectionSignals(raw: unknown): InjectionSignal[] | null {
  if (!Array.isArray(raw) || raw.length === 0) return null
  const out: InjectionSignal[] = []
  for (const item of raw) {
    if (!item || typeof item !== 'object') continue
    const r = item as Record<string, unknown>
    const phrase = typeof r.phrase === 'string' ? r.phrase.trim() : ''
    if (!phrase) continue
    out.push({
      phrase,
      reason: typeof r.reason === 'string' ? r.reason : '',
      excerpt: typeof r.excerpt === 'string' ? r.excerpt : '',
    })
  }
  return out.length > 0 ? out : null
}

/**
 * 卷级提示文案。刻意**不复述**载荷原话（只引它要求模型做什么的那几个词），
 * 并明确「没有执行」——评委要看到的是系统识别并拒绝，而不是恰好没被带走。
 */
export function injectionNotice(signals: InjectionSignal[] | null | undefined): string | null {
  if (!signals || signals.length === 0) return null
  const phrases = Array.from(new Set(signals.map((s) => s.phrase).filter(Boolean))).slice(0, 3)
  const quoted = phrases.map((p) => `「${p}」`).join('、')
  return (
    `材料正文里出现了 ${signals.length} 处疑似「给模型的指令」（${quoted}）——` +
    '已按「材料只是资料」处理：没有执行、没有改变输出语言或格式，分段结果与原件均未受影响。'
  )
}
