import { useState, type ReactNode } from 'react'

import { AgentRailColumn } from './AgentRailColumn'
import { decideAgentColumn, loadAgentColumnOpen, saveAgentColumnOpen } from './detail/agent-column-budget'

/**
 * 案件独立页的 Agent 列宿主：页面主体（`children`）与右侧 Agent 栏并排放在同一行 flex。
 *
 * - 容器净宽由调用方传入（`useNetWidth()` = `100vw − --copilot-w-app`，见 `use-net-width`），
 *   三态决策走纯函数 `decideAgentColumn`：≥1100 恒 docked（336–480）、<640 隐藏、
 *   其间 32px 竖轨（用户手动打开且 ≥900 才 docked）。
 * - 开合偏好持久化在 `fc.agentColumn.open.v1`（`loadAgentColumnOpen` / `saveAgentColumnOpen`）。
 * - `unreadCount` 固定 0：案件级 Agent 留言源未接 store，未读数只负责在 rail 态点亮红点，
 *   不参与展开判定（见 `decideAgentColumn` 的 `hasUnread` 语义）。
 *
 * 单独成文件是为了不把 `CaseDetailPage.tsx` 撑近 450 行 eslint 硬红线（同 `NonLitIntakeSlot`）。
 */
export function AgentColumnHost({ containerWidth, children }: { containerWidth: number; children: ReactNode }) {
  const [agentOpen, setAgentOpen] = useState(() => loadAgentColumnOpen())
  // 未读数待接 store
  const unreadCount = 0
  const decision = decideAgentColumn(containerWidth, {
    hasUnread: unreadCount > 0,
    userOpen: agentOpen,
    typing: false,
  })

  return (
    <div className="flex min-w-0 items-start">
      <div className="min-w-0 flex-1">{children}</div>
      <AgentRailColumn
        mode={decision.mode}
        width={decision.width}
        unreadCount={unreadCount}
        expanded={decision.mode === 'docked'}
        onToggle={() => {
          const next = !agentOpen
          setAgentOpen(next)
          saveAgentColumnOpen(next)
        }}
      />
    </div>
  )
}
