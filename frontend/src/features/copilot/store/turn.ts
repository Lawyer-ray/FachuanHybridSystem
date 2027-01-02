/**
 * store slice：一轮对话（发送、流生命周期、插话、后台任务）。
 *
 * 细节在同域模块：SSE 帧消费 streaming.ts、轮处理器 turn-handlers.ts、
 * 附件出站 outgoing.ts、发送流水线的各阶段 turn-send.ts——本文件只管编排与
 * 竞态守卫。
 */

import { HTTPError } from 'ky'
import { toast } from 'sonner'

import * as copilotApi from '../api'
import { emptyTurnStats, nextLocalId, ratableMessageId } from '../domain'
import { MAX_ANSWERS } from '../domain'
import { newIdempotencyKey } from '../idempotency'
import { consumeAgentStream } from '../streaming'
import { createTurnHandlers } from '../turn-handlers'
import type { AgentSpec, CopilotState, TurnStats } from '../types'
import { resolveCapabilities } from './backends'
import type { Slice } from './slice'
import {
  beginAnswerTurn,
  buildOutgoingText,
  ensureOutgoing,
  ensureSession,
  runAnswerStream,
} from './turn-send'

/** 轮次统计初值（形状定义在 domain/usage，store 与 turn-handlers 共用同一份） */
export const EMPTY_STATS: TurnStats = emptyTurnStats()

/**
 * 本轮实际要跑哪几个 agent（顺序 = 栏的左右顺序）。
 *
 * 输入是用户在工具栏里选的那几个（`answerAgents`），这里只做两件事：
 * 1. **按清单过滤**：不可用（缺 SDK / 没配 LLM）或声明不支持流式的后端去掉——
 *    留着只会多一个永远空着的栏；
 * 2. **截到上限**：{@link MAX_ANSWERS}（与后端同口径，超出后端直接 400）。
 *
 * 返回 `[]` = 不指定，后端单跑会话默认后端（单栏）。返回单元素 = 单跑该后端。
 *
 * 为什么前端必须在**开流前**知道有几栏：事件到了才发现没有对应气泡的话，
 * 那一栏的正文会全部落进第一栏（表现是两栏内容一模一样）。
 */
export function laneIdForBot(botId: string): string {
  return `bot:${botId.replace(/-/g, '').slice(0, 12)}`
}

export function resolveAnswerAgents(
  state: Partial<Pick<CopilotState, 'backends' | 'answerAgents' | 'roundtableBots'>>,
): string[] {
  const bots = state.roundtableBots ?? []
  if (bots.length > 0) {
    return bots.slice(0, MAX_ANSWERS).map((bot) => laneIdForBot(bot.bot_id))
  }
  const backends = state.backends ?? []
  const picked = state.answerAgents ?? []
  const usable = picked.filter((kind) => {
    const option = backends.find((b) => b.kind === kind)
    // 清单没拉到（`backends` 为空）时信任用户的选择：不是每次都能拉成功，
    // 而按「找不到就不跑」会让多答在冷启动时安静地退化成单栏。
    if (!option) return true
    return option.available && resolveCapabilities(backends, kind).streaming
  })
  return usable.slice(0, MAX_ANSWERS)
}

export function resolveAnswerSpecs(
  state: Partial<
    Pick<
      CopilotState,
      'backends' | 'answerAgents' | 'answerModels' | 'answerRoles' | 'answerScopes' | 'answerKbIds' | 'roundtableBots'
    >
  >,
): AgentSpec[] {
  const bots = state.roundtableBots ?? []
  if (bots.length > 0) {
    return bots.slice(0, MAX_ANSWERS).map((bot) => {
      const spec: AgentSpec = {
        kind: bot.agent_kind || 'pi',
        bot_id: bot.bot_id,
        lane_id: laneIdForBot(bot.bot_id),
        label: bot.name,
      }
      if (bot.model) spec.model = bot.model
      if (bot.knowledge_scope) spec.knowledge_scope = bot.knowledge_scope
      if (bot.knowledge_base_ids?.length) spec.knowledge_base_ids = bot.knowledge_base_ids
      return spec
    })
  }
  const models = state.answerModels ?? {}
  const roles = state.answerRoles ?? {}
  const scopes = state.answerScopes ?? {}
  const kbIds = state.answerKbIds ?? {}
  return resolveAnswerAgents(state).map((kind) => {
    const model = models[kind]
    const role = roles[kind]
    const scope = scopes[kind]
    const kbs = kbIds[kind]
    const spec: AgentSpec = { kind }
    if (model) spec.model = model
    if (role) spec.role = role
    if (scope) spec.knowledge_scope = scope
    if (kbs?.length) spec.knowledge_base_ids = kbs
    return spec
  })
}

/**
 * 能不能再多选一个 agent（工具栏据此置灰未选项）。
 *
 * 只判**数量**：具体某个后端可用与否由清单项自己的 `available` 决定，
 * 两件事分开判，UI 才能说清「已选满」还是「这个后端不可用」。
 */
export function canAddAnswerAgent(picked: readonly string[]): boolean {
  return picked.length < MAX_ANSWERS
}

/**
 * 在途流的中止句柄（模块级单例，随 store 生命周期）。
 *
 * 归属本 slice：send / regenerate 创建它、stop 消费它；send 的清除由 turn-send 的
 * runAnswerStream 在收尾时通过 releaseController 回调完成。decide() 等动作
 * **不碰**它——曾因某路径在流未结束时把它置空，导致 stop() 成 no-op、
 * streaming 永远为 true（2026-10 审查 F1）。
 */
let controller: AbortController | null = null

export type TurnSlice = Pick<
  CopilotState,
  'send' | 'regenerate' | 'stop' | 'steer' | 'followUp' | 'revokeQueuedSteers' | 'submitTask'
>

export const createTurnSlice: Slice<TurnSlice> = (set, get) => ({
  send: async (text, onQueued) => {
    const trimmed = text.trim()
    if (!trimmed || get().streaming || get().uploadingAttachments || get().sending) {
      onQueued?.(false)
      return
    }
    // 锁贯穿全程：建会话/上传附件的每个 await 期间，Composer 的发送、回形针、
    // 后台模式三个按钮都靠它置忙——漏清一处就是永久锁。本函数只在入列前持锁，
    // 各早退分支的清锁与 `onQueued(false)` 都在 turn-send 对应阶段里。
    set({ lastError: null, sending: true })

    const pre = get()
    const outgoingText = buildOutgoingText(pre, trimmed, set)
    // 本轮要几栏：选中的 agent 清单（过滤不可用 / 截到上限后才是真实栏数）。
    // 单栏路径必须与多答前**完全一致**（agentKind 留空、渲染不加标签）。
    const turnAgents = resolveAnswerAgents(pre)
    const turnSpecs = resolveAnswerSpecs(pre)
    // 新会话归属 = 本轮第一个参与方的真实后端 kind（多 Bot 圆桌时不能拿 `bot:<id>` 当会话后端）；
    // 未勾 / 全不可用退回 selectedAgentKind（部署默认）。
    const ownerKind = turnSpecs[0]?.kind || pre.selectedAgentKind
    const sessionId = await ensureSession(ownerKind, pre.context, get, set, onQueued)
    if (!sessionId) return
    const composed = await ensureOutgoing(sessionId, outgoingText, pre.pendingQuote, get, set, onQueued)
    if (composed === null) return
    const turn = beginAnswerTurn({
      composed,
      turnAgents,
      turnSpecs,
      initialStats: EMPTY_STATS,
      set,
      onQueued,
    })
    controller = new AbortController()
    await runAnswerStream({
      ctrl: controller,
      sessionId,
      composed,
      // 幂等键：**这次用户操作**一个键，由 runAnswerStream 原样带到请求体里。
      // 同一个键再到达时后端不会重跑（回 `duplicate_message`），所以它必须在
      // 律师真的又发了一句时才换新——生成点只能在这里，不能在重试/重连处。
      idempotencyKey: newIdempotencyKey(),
      turnAgents,
      turnSpecs,
      turn,
      // 流收尾时释放模块级句柄（顺序：先释放、再解除 streaming，见 runAnswerStream）
      releaseController: () => {
        controller = null
      },
      get,
      set,
    })
  },
  regenerate: async (fromMessageId, mode, reviewFeedback = '') => {
    const sessionId = get().sessionId
    if (!sessionId || get().streaming) return
    const target = get().messages.find((message) => ratableMessageId(message) === fromMessageId)
    if (!target) {
      set({ lastError: '这条回答还没落库，暂时不能重生成' })
      return
    }
    const lane = target.agentKind ?? ''
    // 新气泡承接这次重放的输出；旧气泡原样留着——服务端已把它标成 superseded，
    // 流结束后拉一次历史就看不见了（连点重生成时同栏会同时出现两条，是预期的）。
    const assistantId = nextLocalId()
    controller = new AbortController()
    set((s) => ({
      streaming: true,
      lastError: null,
      messages: [
        ...s.messages,
        {
          id: assistantId,
          role: 'assistant' as const,
          content: '',
          createdAt: Date.now(),
          streaming: true,
          ...(lane ? { agentKind: lane } : {}),
          ...(target.model ? { model: target.model } : {}),
        },
      ],
    }))
    const { handlers, finishAssistant } = createTurnHandlers(assistantId, set, get, () => assistantId, 1)
    try {
      const resp = await copilotApi.openRegenerateStream(
        sessionId,
        {
          from_message_id: fromMessageId,
          mode,
          ...(lane ? { agents: [lane] } : {}),
          // 评审卡「打回重写」：只有非空才带这个字段，普通重生成请求体逐字不变
          ...(reviewFeedback.trim() ? { review_feedback: reviewFeedback.trim() } : {}),
        },
        controller.signal,
      )
      if (!resp.ok || !resp.body) throw new Error(`HTTP ${resp.status}`)
      await consumeAgentStream(resp, handlers)
      finishAssistant()
    } catch {
      finishAssistant()
      if (!controller?.signal.aborted) set({ lastError: '重生成中断，请稍后重试' })
    } finally {
      controller = null
      set({ streaming: false })
      // 服务端是真相：superseded 标记、新回答的主键、来源锚点都在那边。
      // 必须直接重拉历史：switchSession(同 id) 会因「同会话且视图已就绪」早退，
      // 整段 fetchHistory 被跳过，旧 superseded 气泡与 local-* 气泡就都留在转录里。
      // refreshHistory 自己复检 sessionId，这里再判一次是为了用户已切走时不白拉别的会话。
      if (get().sessionId === sessionId) await get().refreshHistory()
    }
  },
  stop: () => {
    controller?.abort()
  },
  steer: async (text) => {
    const trimmed = text.trim()
    const sessionId = get().sessionId
    if (!trimmed || !sessionId || !get().streaming || get().steering) return
    set({ steering: true })
    try {
      await copilotApi.steerSession(sessionId, trimmed)
      set((s) => ({ queuedSteers: [...s.queuedSteers, trimmed] }))
    } catch (err) {
      // 409：本轮刚结束（settle），插话没有对象；其余按网络失败提示
      const status = err instanceof HTTPError ? err.response.status : 0
      set({ lastError: status === 409 ? '本轮对话已结束，插话未送达' : '插话发送失败，请重试' })
    } finally {
      set({ steering: false })
    }
  },
  followUp: async (text) => {
    const trimmed = text.trim()
    const sessionId = get().sessionId
    if (!trimmed || !sessionId || !get().streaming || get().steering) return
    set({ steering: true })
    try {
      await copilotApi.followUpSession(sessionId, trimmed)
      set((s) => ({ queuedSteers: [...s.queuedSteers, trimmed] }))
      toast.success('已加入追问队列，本轮结束后自动发送')
    } catch (err) {
      // 409：本轮刚结束（settle），追问没有对象；其余按网络失败提示
      const status = err instanceof HTTPError ? err.response.status : 0
      set({ lastError: status === 409 ? '本轮对话已结束，追问未送达' : '追问发送失败，请重试' })
    } finally {
      set({ steering: false })
    }
  },
  revokeQueuedSteers: async () => {
    const sessionId = get().sessionId
    if (!sessionId || get().queuedSteers.length === 0) return
    try {
      await copilotApi.clearSessionQueue(sessionId)
      set({ queuedSteers: [] })
    } catch {
      set({ lastError: '撤回插话失败，请重试' })
    }
  },
  submitTask: async (text) => {
    const trimmed = text.trim()
    if (!trimmed || get().streaming) return
    set({ lastError: null })
    try {
      const { selectedBotId, context } = get()
      const receipt = selectedBotId
        ? await copilotApi.submitAgentTask(trimmed, '', context ?? undefined, selectedBotId)
        : await copilotApi.submitAgentTask(trimmed, '', context ?? undefined)
      // 受理即切任务会话：徽标 + 轮询由此展开；完成通知进会话历史
      await get().switchSession(receipt.session_id)
    } catch {
      set({ lastError: '提交后台任务失败，请稍后重试' })
    }
  },
})
