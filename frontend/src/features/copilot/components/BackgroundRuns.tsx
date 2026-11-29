/**
 * 输入区上方的「后台还有 N 个在跑」胶囊。
 *
 * 律师看到的界面是「主会话已经空闲」——模型不出字、停止钮变回发送钮——而后台可能
 * 还跑着断线续跑的轮次、子任务或任务式会话。这些活在对话区**零呈现**，最常见的
 * 误判就是「刚才那条丢了」并重发一遍。本组件只做一件事：把服务端的只读清单
 * （api/background.ts + store/background.ts）变成一行可展开的胶囊。
 *
 * 三条硬口径：
 * - **空则什么都不渲染**（`items.length === 0` 直接返回 null）：没有正在跑的东西时
 *   这一行是纯噪音，连占位都不留；
 * - 展开区**常挂在 DOM 里、用 `hidden` 收起**：`aria-controls` 必须始终指向一个真实
 *   存在的元素，否则读屏软件拿到的是悬空引用；
 * - 动效只有左侧呼吸圆点，且 `prefers-reduced-motion` 下关闭（见 copilot.css）。
 */

import { useEffect, useId, useState } from 'react'
import { ChevronDown, RefreshCw } from 'lucide-react'

import { formatElapsed } from '../domain'
import { useCopilot } from '../store'

/** 状态词：后端透传 `running` / `queued`；不认识的桥态原样显示（不替它编一句） */
const STATUS_TEXT: Record<string, string> = { running: '运行中', queued: '排队中' }

/**
 * `started_at`（ISO 8601）→ ms。
 *
 * 解析不出来就返回 `undefined`：{@link formatElapsed} 对未知开始时刻返回空串，
 * 界面因此空着而不是显示一个凭空的 `0.0s`（"已跑多久"是律师判断是否卡死的依据，
 * 编出来的数比没有更有害）。
 */
function startedAtMs(iso: string): number | undefined {
  const ms = Date.parse(iso)
  return Number.isFinite(ms) ? ms : undefined
}

export function BackgroundRuns() {
  const items = useCopilot((s) => s.background)
  const refresh = useCopilot((s) => s.refreshBackground)
  const [open, setOpen] = useState(false)
  const panelId = useId()
  // 「已跑时长」要往前走：展开时每秒一次本地 tick；收起不起表（不白重渲染）
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    if (!open) return
    setNow(Date.now())
    const timer = window.setInterval(() => setNow(Date.now()), 1_000)
    return () => window.clearInterval(timer)
  }, [open])

  if (items.length === 0) return null

  return (
    <div className="mb-1.5">
      <button
        type="button"
        className="flex max-w-full items-center gap-1.5 rounded-full border border-border bg-card px-2.5 py-[3px] text-[11.5px] text-secondary-foreground transition-colors hover:border-foreground/40 hover:text-foreground"
        aria-expanded={open}
        aria-controls={panelId}
        onClick={() => setOpen((v) => !v)}
      >
        <span className="copilot-bg-dot h-1.5 w-1.5 flex-none rounded-full bg-muted-foreground" aria-hidden="true" />
        <span>后台还有 {items.length} 个在跑</span>
        <ChevronDown className={`h-3 w-3 flex-none ${open ? 'rotate-180' : ''}`} aria-hidden="true" />
      </button>
      <div
        id={panelId}
        role="region"
        aria-label="后台运行清单"
        hidden={!open}
        className="mt-1.5 rounded-[10px] border border-border bg-secondary/40 px-2.5 py-1.5"
      >
        <ul className="space-y-1">
          {items.map((item) => (
            <li
              key={`${item.kind}:${item.id}`}
              className="flex items-center gap-2 text-[11.5px] text-muted-foreground"
            >
              <span className="min-w-0 flex-1 truncate" title={item.label || item.id}>
                {item.label || item.id}
              </span>
              <span className="flex-none">{STATUS_TEXT[item.status] ?? item.status}</span>
              <span className="flex-none tabular-nums opacity-70">
                {formatElapsed(startedAtMs(item.started_at), undefined, now)}
              </span>
            </li>
          ))}
        </ul>
        <button
          type="button"
          className="mt-1 flex h-6 items-center gap-1 rounded-[6px] px-1.5 text-[11px] transition-colors hover:bg-secondary hover:text-foreground"
          onClick={() => void refresh()}
        >
          <RefreshCw className="h-3 w-3" aria-hidden="true" />
          刷新
        </button>
      </div>
    </div>
  )
}
