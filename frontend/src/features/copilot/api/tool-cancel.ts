/**
 * 单点取消：`POST agent/sessions/{session_id}/tools/{tool_call_id}/cancel`。
 *
 * 「停止这一行工具」不是杀整轮：后端把取消请求写进 MCP 侧的旗标（协作式检查点），
 * 模型随后收到一条 `is_error=True` 的结果「已按用户要求取消」并**继续跑**（口径见
 * `backend/apps/agent/schemas/session_schemas.py::ToolCancelOut` 与 MCP 侧
 * `cancellation.py` 的模块 docstring）。
 *
 * 能停在哪必须按后端原话交代，界面不许承诺更多：async 工具的 await 点毫秒级生效；
 * sync 工具停在**两次上游请求之间**；已经发出去的那一次 HTTP（legal_research /
 * enterprise_data 单次 timeout 180s、fetch_url 有节流）**收不回**，最多等它自己返回。
 * 所以 `ok=true` 只表示「取消请求已受理」，不表示「那一行立刻停了」。
 *
 * 从 `api.ts` 拆出（它已到 450 行硬红线），那边只在末尾 re-export。
 */

import { api } from '@/lib/api'

/** 取消回执（字段对齐后端 `ToolCancelOut`）。 */
export interface ToolCancelReceipt {
  /**
   * 取消请求是否真的写进去了。`false` 不是网络故障，是一句人话的原因：
   * 会话没有在飞的工具 / 取消通道不可用（Redis 挂掉）/ 那个 `tool_call_id` 已经结束。
   */
  ok: boolean
  /** 给律师看的一句话；`ok=true` 时通常是空串。必须原样显示，不要改写成别的措辞。 */
  reason: string
  tool_call_id: string
}

/**
 * 客户端硬超时（= 按钮最长“转”多久，见 `components/ToolStopButton.tsx`）。
 *
 * 3 秒：这条请求在后端只是写一个 Redis 键 + 发一帧总线消息，正常是毫秒级；超过 3 秒
 * 基本是链路出了问题，再让按钮禁着只会让律师以为「点了没反应」。
 */
export const TOOL_CANCEL_TIMEOUT_MS = 3_000

/**
 * 请求取消某一行的工具调用。
 *
 * `sessionId` / `toolCallId` 为空时**不发请求**，直接回 `ok:false` + 原因：后端路由里
 * 这两个都是必填段，拼出 `.../sessions//tools//cancel` 只会换回一个 404，调用方拿到
 * 的是一句读不懂的报错，而不是「为什么没取消」。
 */
export async function cancelTool(sessionId: string, toolCallId: string): Promise<ToolCancelReceipt> {
  if (!sessionId || !toolCallId) {
    return { ok: false, reason: '缺少会话或工具标识，无法取消', tool_call_id: toolCallId }
  }
  const raw = await api
    .post(`agent/sessions/${sessionId}/tools/${toolCallId}/cancel`, { timeout: TOOL_CANCEL_TIMEOUT_MS })
    .json<Partial<ToolCancelReceipt>>()
  // 逐字段收窄：旧后端 / 网关异常页都可能少字段，`ok` 不是响应里的真值就当没成功
  // （宁可让律师再点一次，也不要把「没取消」显示成「已取消」）。
  return {
    ok: raw.ok === true,
    reason: typeof raw.reason === 'string' ? raw.reason : '',
    tool_call_id: typeof raw.tool_call_id === 'string' && raw.tool_call_id ? raw.tool_call_id : toolCallId,
  }
}
