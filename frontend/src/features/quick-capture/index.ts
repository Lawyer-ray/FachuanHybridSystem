/**
 * 「快速捕获」出口：一行输入 + 可选的文书上传，落库口径由各域的策略决定。
 *
 * 消费者：首页「记一笔」（提醒域）、案件卡「＋ 记日志」（案件日志域）。
 * 新增落库目标时加一份 CaptureStrategy 即可，不要再复制一份输入框。
 */
export { QuickCapture } from './QuickCapture'
export type { CaptureResult, CaptureStrategy } from './types'
