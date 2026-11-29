/**
 * 工具行上的「停止这个工具」按钮（单点取消，见 `api/tool-cancel.ts`）。
 *
 * 律师的真实诉求不是「杀掉这一轮」而是「这一个工具别再跑了」：`legal_research` 单次
 * 上游请求 180 秒、`fetch_url` 有节流，等它自己返回时律师已经在等下一句回答。所以按钮
 * 只取消**这一行**，本轮其它工具与正文照跑，模型随后会收到一条「已按用户要求取消」并
 * 继续。
 *
 * 三条硬口径：
 * 1. **只在 `running` 出现**：`paused`（等外部资源）根本没在我们的进程里跑，给它一个
 *    停止按钮是假承诺——调用方负责判状态，本组件不猜。
 * 2. **`ok=false` 就地显示后端那句原因**（`no in-flight tool` 之类），不弹全局错误：
 *    全局错误会盖住正文，而这里只是一行工具没停成，律师需要的是「为什么」。
 * 3. **接口异常不炸消息列表**：`cancelTool` 抛错（超时 / 网络 / 500）只落成一行小字。
 *    工具行是流式期间每帧都在重算的路径，一个未捕获的 rejection 会把整段转录打白。
 *
 * 何时恢复可点：请求本身带 3 秒硬超时（`TOOL_CANCEL_TIMEOUT_MS`），`finally` 里无条件
 * 复位 `busy`，所以按钮最多转 3 秒——不会出现「点了一次就永久灰掉」。
 *
 * 会话 id 从 store 取而不是走 props：两个宿主（`ToolRow` 的整行与 `ToolChips` 的 chip）
 * 都在渲染的深层，逐层透传一个 sessionId 会污染它们之上所有组件的签名（那些文件不属于
 * 这次改动）。
 */

import { memo, useState } from 'react'
import { Loader2, Square } from 'lucide-react'

import { cancelTool } from '../api/tool-cancel'
import { useCopilot } from '../store'

/** 图标尺寸：12px（与工具行/ chip 的状态图标同一档，见 ToolStateIcon 的默认 className） */
const ICON_SIZE = 'h-3 w-3'

export interface ToolStopButtonProps {
  /** 要取消的那次调用（`tool_call_id`）；空 = 不知道停哪个，不渲染 */
  toolCallId?: string
  /** 图标尺寸类名（chip 里用 10px 那档） */
  iconClassName?: string
}

/**
 * 「停止这个工具」按钮 + 它自己的那行结果说明。
 *
 * 返回一个 inline-flex 容器而不是裸 `<button>`：`ok=false` 的原因必须画在按钮旁边
 * （就地），否则调用方还得再给一个位置，两处排版迟早漂开。
 */
export const ToolStopButton = memo(function ToolStopButton({
  toolCallId,
  iconClassName = ICON_SIZE,
}: ToolStopButtonProps) {
  const sessionId = useCopilot((s) => s.sessionId)
  const [busy, setBusy] = useState(false)
  const [reason, setReason] = useState('')
  // 没有会话 / 没有 tool_call_id：后端那两个路径段都是必填，点了也只会换回 404，
  // 于是干脆不渲染（一个永远点不出结果的按钮比没有更糟）。
  if (!sessionId || !toolCallId) return null

  const stop = async (event: React.MouseEvent<HTMLButtonElement>) => {
    // 这两行不是装饰：工具行/ chip 都把本组件放在 `<summary>` 里，不拦这一下，
    // 点「停止」会顺带把那一行展开/收起（summary 的默认动作是 toggle）。
    event.preventDefault()
    event.stopPropagation()
    if (busy) return
    setBusy(true)
    setReason('')
    try {
      const receipt = await cancelTool(sessionId, toolCallId)
      if (!receipt.ok) setReason(receipt.reason || '取消请求未生效')
    } catch {
      // 超时 / 网络 / 5xx 一律就地一句：工具行照常渲染，列表不受影响
      setReason('取消请求失败，可再试一次')
    } finally {
      setBusy(false)
    }
  }

  return (
    <span className="inline-flex min-w-0 items-center gap-1">
      <button
        type="button"
        aria-label="停止这个工具"
        title="停止这个工具（只停这一个，本轮其它工具与正文照常继续）"
        disabled={busy}
        onClick={(event) => void stop(event)}
        className="flex-none rounded-[4px] p-0.5 text-muted-foreground transition-colors hover:bg-secondary hover:text-destructive disabled:cursor-progress"
      >
        {busy ? (
          // 转圈在「减弱动态效果」下不转（与 Skeleton 同一写法）
          <Loader2 className={`${iconClassName} animate-spin motion-reduce:animate-none`} aria-hidden="true" />
        ) : (
          <Square className={iconClassName} aria-hidden="true" />
        )}
      </button>
      {reason && (
        <span className="min-w-0 truncate text-[10.5px] text-destructive/90" title={reason}>
          {reason}
        </span>
      )}
    </span>
  )
})
