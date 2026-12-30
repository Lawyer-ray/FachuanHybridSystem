import { Maximize2, MessageSquare, PanelRightClose } from 'lucide-react'
import type { ReactNode } from 'react'
import { Link } from 'react-router'

import { bot } from '@/app/paths'

import { AGENT_COLUMN_RAIL_WIDTH, type AgentColumnMode } from './detail/agent-column-budget'

/**
 * 案件独立页右侧的 Agent 栏（三态由 `decideAgentColumn` 的容器宽预算决定）。
 *
 * - `docked`：常驻侧栏（336–480px，宽度由调用方传入），顶栏「案件 Agent」+
 *   收起按钮 + 「全屏」入口（跳 Bot 独立页），下方渲染 `children`（对话区）。
 * - `rail`：32px 竖轨，只露一个消息图标按钮；有未读时点亮红点徽标，但**不**自动展开。
 * - `hidden`：窄于 640px 预算时整列不渲染（返回 null）。
 *
 * 为什么「全屏」走 `bot()` 而不是手写 `/assistant`：`/assistant` 只是旧书签的
 * 前转路由（见 `app/paths.ts` 的 `legacyAssistant`），独立页规范地址是 `/bot`；
 * 路径常量唯一权威在 `app/paths.ts`，不在这里手拼。
 */
export function AgentRailColumn({
  mode,
  width,
  unreadCount,
  expanded,
  onToggle,
  children,
}: {
  mode: AgentColumnMode
  width: number
  unreadCount: number
  expanded: boolean
  onToggle: () => void
  children?: ReactNode
}) {
  if (mode === 'hidden') return null

  if (mode === 'rail') {
    const label = expanded
      ? '收起 Agent'
      : unreadCount > 0
        ? `展开 Agent，${unreadCount} 条未读留言`
        : '展开 Agent'
    return (
      <aside
        aria-label="案件 Agent"
        style={{ width: AGENT_COLUMN_RAIL_WIDTH }}
        className="shrink-0 border-l border-border-light bg-card flex flex-col items-center"
      >
        <button
          type="button"
          onClick={onToggle}
          aria-expanded={expanded}
          aria-label={label}
          title={label}
          className="relative flex h-11 w-8 cursor-pointer items-center justify-center rounded-ctl text-muted-foreground transition-colors outline-none hover:bg-secondary hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring pointer-coarse:w-11"
        >
          <MessageSquare className="size-4" aria-hidden />
          {unreadCount > 0 && (
            <span
              className="absolute right-0 top-1 grid min-w-[16px] place-items-center rounded-pill bg-status-red px-[3px] text-micro font-[700] text-white"
              aria-hidden
            >
              {unreadCount > 99 ? '99+' : unreadCount}
            </span>
          )}
        </button>
      </aside>
    )
  }

  return (
    <aside
      aria-label="案件 Agent"
      style={{ width }}
      className="sticky top-(--app-navbar-h) flex h-[calc(100dvh-var(--app-navbar-h,56px))] min-h-0 shrink-0 flex-col border-l border-border-light bg-card"
    >
      <div className="flex h-11 flex-none items-center gap-1 border-b border-border-light px-3">
        <span className="min-w-0 flex-1 truncate text-small font-[600] text-foreground">案件 Agent</span>
        <button
          type="button"
          onClick={onToggle}
          aria-label="收起 Agent"
          title="收起 Agent"
          className="grid size-8 flex-none cursor-pointer place-items-center rounded-ctl text-muted-foreground transition-colors outline-none hover:bg-secondary hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring pointer-coarse:size-11"
        >
          <PanelRightClose className="size-3.5" aria-hidden />
        </button>
        <Link
          to={bot()}
          title="打开 Bot 独立页"
          className="inline-flex h-8 flex-none items-center gap-1 rounded-ctl px-1.5 text-meta text-muted-foreground transition-colors outline-none hover:bg-secondary hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring pointer-coarse:min-h-11 pointer-coarse:px-2"
        >
          <Maximize2 className="size-3" aria-hidden />
          全屏
        </Link>
      </div>
      <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
        {children ?? (
          <div className="flex-1 overflow-y-auto p-3 text-small text-muted-foreground">
            在当前会话里继续提问…
          </div>
        )}
      </div>
    </aside>
  )
}
