/**
 * store slice：后台清单（「主会话空闲了，但这个会话还有东西在跑」）。
 *
 * 后端把三源汇总成一个只读视图（断线续跑的轮次 / 子任务 / 任务式会话），前端只做
 * 两件事：存下来给输入区上方那一行胶囊用，以及按宿主的节奏拉一次。
 *
 * 三条口径（都来自「这是增强信息，不能反过来伤害主流程」）：
 * - **失败静默**：404 / 网络错一律当「没有清单」——主流程（发消息、看回答）不该
 *   因为一个只读清单接口挂掉而多出一行红字；
 * - **流式中不拉**：本轮进度由 SSE 帧与气泡负责，`refreshBackground` 在流式中直接
 *   返回（宿主的 8 秒轮询本就在 `!streaming` 时才起表）；
 * - **换会话清空**：清单是**会话的**事实，切会话时由 `switchSession` 清空；迟到的
 *   结果按 sessionId 丢弃（否则 A 会话的「还有 2 个在跑」会挂到 B 会话上）。
 */

import * as copilotApi from '../api'
import type { CopilotState } from '../types'
import type { Slice } from './slice'

export type BackgroundSlice = Pick<CopilotState, 'background' | 'refreshBackground'>

export const createBackgroundSlice: Slice<BackgroundSlice> = (set, get) => ({
  background: [],

  refreshBackground: async () => {
    const sessionId = get().sessionId
    // 没有会话 = 没有可跑的；流式中 = 本轮的事归 SSE 帧，重复拉是白花请求
    if (!sessionId || get().streaming) return
    try {
      const snapshot = await copilotApi.fetchBackground(sessionId)
      // 等待期间律师可能已经切走：迟到的清单不得写进当前会话
      if (get().sessionId !== sessionId) return
      set({ background: snapshot.items ?? [] })
    } catch {
      // 静默：清单拉不到就不显示那一行，不影响对话本身
    }
  },
})
