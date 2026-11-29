import { QuickCapture } from '@/features/quick-capture'

import { reminderCapture } from './reminder-capture'

interface QuickAddProps {
  onAdded: () => void
}

/**
 * 首页顶部的「记一笔」：一行输入，写进日历。
 *
 * 输入面与交互（回车提交、粘截图、📎 传文书、解析确认弹窗）全在 `QuickCapture`，
 * 案件卡的「＋ 记日志」用的是同一个组件；这里只交代「写到哪里」（策略见
 * reminder-capture.ts），不再自己维护一套输入框与防重入。
 */
export function QuickAdd({ onAdded }: QuickAddProps) {
  return <QuickCapture strategy={reminderCapture} onSaved={onAdded} />
}
