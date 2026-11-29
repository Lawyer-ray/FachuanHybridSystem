import type { CandidateRow } from '@/features/document-recognition'
import type { CaptureStrategy } from '@/features/quick-capture'

import { createCaseLog, createReminder, parseScheduleText } from '../../api'

/**
 * 案件卡「＋ 记日志」的落库口径：**写案件时间轴**（CaseLog），顺带把认出来的日期
 * 挂成期限。
 *
 * 与首页「记一笔」共用同一个输入组件（`QuickCapture`），差别只在这里：
 *
 * 1. **没有日期也收**。「与对方电话沟通，同意分期」本身就是留痕，时间轴不要求它
 *    带时间；提醒域（首页）反过来，日历里没有时间就没有条目。
 * 2. **一次写两件东西**：日志是主体（归属这张卡代表的案件），日期是附带产物。
 *    第一条候选挂在这次日志上（后端同一张表的两面，`reminder_type` +
 *    `reminder_time` 跟着 POST /cases/logs 一起发），其余候选挂到同一案件下——
 *    一条日志只能挂一条提醒（模型约束），多出来的日期仍要在案件期限里可见。
 * 3. **绝不二次提交**：日志先写、候选逐条写，失败的行交回组件留在待提交列表里，
 *    已写的行不会因为重试被再写一遍。
 */
export function caseLogCapture(caseId: number): CaptureStrategy {
  return {
    placeholder: '记一句：收到法院传票，12 月 20 日 9:30 开庭',
    submitLabel: '记下',
    // 空提交不提示：卡片上那只是「还没写」，不值得一条 toast
    parse: (text) => parseScheduleText(text),
    savePlainText: async (text) => {
      await createCaseLog({ caseId, content: text })
      return true
    },
    saveDatedRows: async (rows: CandidateRow[], text: string, { retry }) => {
      const [first, ...rest] = rows
      let created = 0
      const failedKeys: string[] = []
      // 重试只补没写进去的期限：日志在第一次尝试时就已落库，再建一遍会在时间轴上
      // 多出一条用户没写过的记录（见 CaptureStrategy.saveDatedRows 的 retry 说明）
      if (!retry) {
        try {
          await createCaseLog({
            caseId,
            content: text,
            ...(first ? { reminderType: first.reminderType, reminderTime: `${first.dueLocal}:00` } : {}),
          })
          if (first) created++
        } catch {
          // 日志本身没写进去：整批都算失败、原地重试（只报一半会让时间轴缺一条
          // 而提示说「已记日志」）
          return { created: 0, failedKeys: rows.map((r) => r.key) }
        }
      }
      for (const r of retry ? rows : rest) {
        try {
          await createReminder({
            reminderType: r.reminderType,
            content: r.content || r.contextText || r.label,
            dueAt: r.dueLocal,
            caseId,
          })
          created++
        } catch {
          failedKeys.push(r.key)
        }
      }
      return { created, failedKeys }
    },
    datedSavedText: (created) => `已记日志，并加了 ${created} 条期限`,
    partialSavedText: (created, failed) =>
      `已记日志，${created} 条期限写入，${failed} 条未写入，可直接重试（日志不会重复）`,
  }
}
