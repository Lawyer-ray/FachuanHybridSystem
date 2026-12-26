import { rowsFromParsed, type CandidateRow } from '@/features/document-recognition'
import type { CaptureStrategy } from '@/features/quick-capture'

import { createReminder, parseReminder } from '../api'

/**
 * 首页「记一笔」的落库口径：**写日历**（Reminder）。
 *
 * 提醒域的硬约束是「日历里的条目必须有时间」——`/reminders/parse` 是规则抽取，
 * 认不出日期就是一条都建不了，所以无日期的句子**拒收**并给出写法示例，而不是
 * 悄悄写进某个没人看的地方（这是与案件日志域唯一的语义分歧，见 CaptureStrategy）。
 */
export const reminderCapture: CaptureStrategy = {
  // 320 宽输入框只有 129px（≈8 个汉字），原 placeholder 会截成「快速记一笔：2026-09-28 09」；
  // 收成 5 个字不截断，写法示例留在 emptyHint 的 toast 里（空提交时给出完整示例）。
  placeholder: '快速记一笔',
  submitLabel: '记一笔',
  emptyHint: '先写一句，比如「2026-09-28 09:30 开庭 张某诉李某 借贷纠纷」；也可以粘贴截图或点 📎 上传文书',
  parse: async (text) => rowsFromParsed(await parseReminder(text)),
  // 没有日期：日历不收（提示见 plainTextHint）
  savePlainText: () => Promise.resolve(false),
  plainTextHint: '没能识别出日期——请写具体日期，如「2026-09-28 09:30 开庭 …」',
  // retry 不影响：提醒逐条建，失败的键由组件留在列表里，成功的不再出现在下一批
  saveDatedRows: async (rows: CandidateRow[]) => {
    let created = 0
    const failedKeys: string[] = []
    for (const r of rows) {
      try {
        await createReminder({
          reminder_type: r.reminderType,
          content: r.content || r.contextText || r.label,
          due_at: r.dueLocal,
        })
        created++
      } catch {
        failedKeys.push(r.key)
      }
    }
    return { created, failedKeys }
  },
  datedSavedText: (created) => `已加入日历 ${created} 条`,
  partialSavedText: (created, failed) => `${created} 条已加入日历，${failed} 条未写入，可直接重试（不会重复创建）`,
}
