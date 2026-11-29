import type { CandidateRow } from '@/features/document-recognition'

/**
 * 「快速捕获」的落库结果。
 *
 * `failedKeys` 不是错误信息，而是**还要留在待提交列表里的行**：串行写入中途失败时，
 * 已成功的行必须从列表里移除，否则用户再点一次会把它们重复创建一遍（H-P1-2 / D-P2-3）。
 */
export interface CaptureResult {
  created: number
  failedKeys: string[]
}

/**
 * 捕获策略：同一行输入，不同域的落库口径。
 *
 * 为什么是策略而不是一堆 if：首页「记一笔」与案件卡「记日志」**输入面完全相同**
 * （一句话、回车提交、可粘链接、可传文书），差别只在写完落在哪张表——
 * 前者落 Reminder（日历），后者落 CaseLog（案件时间轴，可顺带挂期限）。
 *
 * 两条口径的关键分歧是**没有日期的句子**：
 * - 提醒域（首页）：日历不认没有时间的条目 → 拒收，并提示怎么写才解析得出日期；
 * - 日志域（案件卡）：一句话本身就是留痕（「与对方电话沟通，同意分期」）→ 直接落库。
 *
 * 所以 `savePlainText` 用返回值表达「这条要不要收」，而不是让组件去猜域的语义。
 */
export interface CaptureStrategy {
  /** 输入框占位（说清这个域期待什么写法） */
  placeholder: string
  /** 提交按钮文案 */
  submitLabel: string
  /** 空着就提交时的用法提示；不给则静默（案件卡上那是「还没写」，不值得一条 toast） */
  emptyHint?: string
  /** 文字 → 日期候选（各域自己调 /reminders/parse，再映射成候选行） */
  parse(text: string): Promise<CandidateRow[]>
  /** 解析不出日期时的兜底；返回 false = 这条不收（随后由 plainTextHint 提示） */
  savePlainText(text: string): Promise<boolean>
  /** 拒收无日期文本时的提示（提醒域给写法示例；日志域不需要） */
  plainTextHint?: string
  /**
   * 确认弹窗里勾选的候选行落库（逐条写，失败的留在列表里供原地重试）。
   *
   * `retry` = 同一批候选的上一次尝试**已经写进去至少一条**：日志域据此不再重复
   * 建日志（否则每次重试都在时间轴上多一条，用户只写了这一件事）。整批全失败时
   * `retry` 为 false——那次什么都没落库，重试要从头做（含建日志）。
   */
  saveDatedRows(rows: CandidateRow[], text: string, opts: { retry: boolean }): Promise<CaptureResult>
  /** 有日期写入成功后的提示（日历域与日志域的说法不一样） */
  datedSavedText(created: number): string
  /** 部分成功时的提示：已写入几条、还有几条待重试 */
  partialSavedText(created: number, failed: number): string
}
