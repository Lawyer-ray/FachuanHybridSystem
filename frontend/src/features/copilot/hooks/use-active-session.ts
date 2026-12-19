/**
 * 当前会话的装配与派生信息：抽屉面板（CopilotPanel）与独立页（AssistantPage）共用。
 *
 * 为什么抽出来：Bot有两个宿主——壳层里的抽屉，和 /assistant 的全宽页面。两者
 * 共用同一个 store，**挂载期的装配只能有一份**：恢复上次会话、拉后端清单、消费
 * 业务页的启动上下文（案件/合同页的「Bot」按钮）、拉待审列表、按业务范围拉
 * 会话列表取标题/模型/后端能力、流结束失效列表缓存、后台任务跑完重拉转录。
 * 页面若照抄一遍，加一条装配（比如新的清单接口）就得改两处，漏掉的那处表现为
 * 「同一个会话在两个宿主里表现不一样」。
 *
 * 这里只放与布局无关的部分：面板宽度、会话栏开关、并排模式仍归各宿主自己。
 */

import { useEffect, useRef } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'

import { COPILOT_LAUNCH_EVENT, takePendingLaunchContext, type CopilotLaunchContext } from '../launch'
import { SESSIONS_QUERY_PREFIX, sessionsQueryOptions } from '../session-queries'
import { useCopilot } from '../store'
import type { BackendCapabilities } from '../backend-types'
import { resolveCapabilities } from '../store/backends'
import { resolveAnswerAgents } from '../store/turn'

/**
 * 待审列表的补拉间隔（毫秒）。
 *
 * 为什么 8 秒：服务端审批闸门最多等 150 秒就 fail-closed 按拒绝处理（见
 * `mcp_server/tool_approval_gate.py` 的 `MAX_WAIT_SECONDS`）。律师没在跟这个会话时
 * 新卡只能靠补拉浮出来，所以间隔必须小到「一张卡在 150 秒窗口里一定能被看见」——
 * 8 秒相对 150 秒有一个数量级的余量，最坏也只损失 5% 的窗口。再快没有收益：这个
 * 端点的价值是「看到卡」，秒级延迟不会让律师更早做决定，只会给 `/approvals/pending`
 * 多叠几倍请求。
 */
export const APPROVAL_POLL_INTERVAL_MS = 8_000

/** 宿主头部要显示的派生信息（全部来自会话列表缓存 / 后端清单） */
export interface ActiveSessionInfo {
  /** 当前会话标题；空串 = 列表还没回来，宿主自行回落默认标题 */
  currentTitle: string
  /** 最近一轮实际使用的模型（空串不显示标签） */
  currentModel: string
  /** 当前会话的后端 kind；null = 还没有会话（后端可自由选） */
  currentAgentKind: string | null
  /** 当前会话（或将要新建的会话）所用后端的能力声明 */
  currentCapabilities: BackendCapabilities
}

export function useActiveSession(): ActiveSessionInfo {
  const sessionId = useCopilot((s) => s.sessionId)
  const streaming = useCopilot((s) => s.streaming)
  const context = useCopilot((s) => s.context)
  const switchSession = useCopilot((s) => s.switchSession)
  const enterContext = useCopilot((s) => s.enterContext)
  const loadPendingApprovals = useCopilot((s) => s.loadPendingApprovals)
  const loadPendingQuestions = useCopilot((s) => s.loadPendingQuestions)
  const refreshBackground = useCopilot((s) => s.refreshBackground)
  const refreshHistory = useCopilot((s) => s.refreshHistory)
  const background = useCopilot((s) => s.background)
  const loadBackends = useCopilot((s) => s.loadBackends)
  const backends = useCopilot((s) => s.backends)
  const answerAgents = useCopilot((s) => s.answerAgents)
  const selectedAgentKind = useCopilot((s) => s.selectedAgentKind)
  const selectBot = useCopilot((s) => s.selectBot)
  const hydrateAnswerSelection = useCopilot((s) => s.hydrateAnswerSelection)
  const seedAnswerModel = useCopilot((s) => s.seedAnswerModel)
  const queryClient = useQueryClient()

  // 恢复上次会话的历史（StrictMode 双挂载幂等：同 id 重拉无害）
  useEffect(() => {
    void switchSession(sessionId)
    // 只在**挂载时**取一次 sessionId：它是「上次打开的是哪个会话」的快照，之后
    // 跟着 sessionId 变化重跑就是每切一次会话再多拉一次历史（切换本身已经拉过）。
    // switchSession 是 zustand 稳定引用，不进 deps 不会取到旧闭包。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // 可选 agent 后端清单：切换器的数据源。拉取失败静默（切换器退化为纯展示，
  // 发消息仍走后端默认 pi），所以不阻塞宿主打开。
  useEffect(() => {
    void loadBackends()
  }, [loadBackends])

  // 业务页打开入口（案件/合同页的「Bot」按钮）：
  // ①面板尚未挂载时 chunk 加载完从这里取走 pending；②已打开时监听后续事件切上下文
  useEffect(() => {
    const pending = takePendingLaunchContext()
    if (pending) void enterContext(pending)
    const onLaunch = (e: Event) => {
      const detail = (e as CustomEvent<CopilotLaunchContext | null>).detail
      if (detail) void enterContext(detail)
    }
    window.addEventListener(COPILOT_LAUNCH_EVENT, onLaunch)
    return () => window.removeEventListener(COPILOT_LAUNCH_EVENT, onLaunch)
    // 事件订阅只能挂一次：重复执行会二次 consume pending 启动上下文（第二个宿主
    // 拿到一个已经被取走的 context，表现为「点了 Bot但没进案件」）。
    // enterContext 是 zustand 稳定引用，不随渲染变。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // 离线审批入口：宿主打开、每轮流结束、切会话后拉一次待审列表。
  // 后台任务挂起的高危工具调用由此浮出水面，而不是默默超时。
  useEffect(() => {
    if (!streaming) void loadPendingApprovals()
  }, [streaming, sessionId, loadPendingApprovals])

  // 后台清单：**每轮流结束时拉一次**（断线续跑的轮次跑完、子任务结束都在这时才反映到
  // 「还有几个在跑」上），切会话后也拉一次（上一份清单已被清空，新会话要自己那份）。
  // 流式中不拉：那一轮的事归 SSE 帧与气泡，store 的 refreshBackground 里也有一道同样的闸。
  useEffect(() => {
    if (!streaming) void refreshBackground()
  }, [streaming, sessionId, refreshBackground])

  // 后台清单**由有变无** = 刚跑完一个后台任务 / 断线续跑的轮次：它的结果不在本轮
  // 流式路径里，只能靠一次历史刷新浮出来。下面那条 8 秒定时器只更新清单本身、**从不
  // 碰转录**，而 `store/turn-settle` 的延迟对账只排一次 —— 不接这一棒，「结果稍后
  // 自动出现」在断线后 8 秒之后就再无人兜底（后端 detached 上限 1800s）。
  //
  // 判据只要这三条：
  // - 上一次非空、这一次空：还有东西在跑就还在跑，跑完那一刻才值得刷一次；
  // - 同一个会话：切会话会把清单清空（`switchSession`），那不是「跑完了」，且切换
  //   本身已经拉过一次历史；
  // - 不在流式：流式中转录归 SSE 帧，`refreshHistory` 自己也会被 streaming 拦住。
  const prevBackgroundRef = useRef<{ sessionId: string | null; count: number }>({
    sessionId: null,
    count: 0,
  })
  useEffect(() => {
    const prev = prevBackgroundRef.current
    prevBackgroundRef.current = { sessionId, count: background.length }
    if (prev.sessionId !== sessionId || prev.count === 0 || background.length > 0 || streaming) return
    void refreshHistory()
  }, [background, sessionId, streaming, refreshHistory])

  // 待审列表的**低频补拉**：上面那一次拉取只在 sessionId / streaming 变化时发生，于是
  // 「面板开着、但律师没在跟某个会话」（那一栏不在流式输出）时，新弹的审批卡永远不会
  // 浮出来——闸门等满 150 秒就按拒绝处理，律师看到的却是「AI 的动作被拒绝了」，而那张
  // 卡他从头到尾没见过。这里补上「没人推的时候自己看」这一环。
  //
  // 为什么只在 !streaming 时轮询：流式时审批走 SSE 帧（本轮的卡随帧到达），重复拉是白
  // 花请求；空闲态才是「没人推」的那种静默。清理必须在 cleanup 里做：sessionId 变化 /
  // 转入流式 / 宿主关闭都要停表，否则人早走了、这个接口还在后台一直被敲。
  //
  // 后台清单**搭同一条定时器的车**（同一个 tick 里一并拉）：它要的就是「空闲态下
  // 别人在替我干活」这件事，与待审补拉的时机完全重合；为它再起一条定时器只会在
  // 同一毫秒里打两次不同接口。
  useEffect(() => {
    if (!sessionId || streaming) return
    const timer = setInterval(() => {
      // 切走浏览器标签时跳过这一次：人不在屏幕前，刷出来的卡也不会被看见。
      if (document.visibilityState !== 'visible') return
      void loadPendingApprovals()
      void refreshBackground()
    }, APPROVAL_POLL_INTERVAL_MS)
    return () => clearInterval(timer)
  }, [sessionId, streaming, loadPendingApprovals, refreshBackground])

  // 待答提问同口径补拉：模型反问时若页面关着（后台任务/换设备），事件早已错过，
  // 但问题仍在服务端待答——不补拉的话模型只能按假设继续，律师事后无从得知
  useEffect(() => {
    if (!streaming) void loadPendingQuestions()
  }, [streaming, sessionId, loadPendingQuestions])

  // 会话列表按业务范围取：context（案件/合同页打开）时只列该范围的会话；
  // scopeKey 进 queryKey 保证两套列表缓存互不串
  const scopeKey = context ? `${context.origin}:${context.refId}` : 'all'
  const scope = context ? { origin: context.origin, refId: context.refId } : undefined
  const sessionsQuery = useQuery({
    // key / 页大小 / 取数统一在 session-queries（与 SessionSidebar、路由判据同一份）
    ...sessionsQueryOptions(scopeKey, scope),
    enabled: Boolean(sessionId) || Boolean(context),
  })
  const currentSession = sessionId ? sessionsQuery.data?.find((s) => s.session_id === sessionId) : undefined
  // 会话的后端只能从列表缓存读：store 不存它（新会话的归属由本轮勾选推导，见
  // store/turn.ts）。缓存未到 / 新对话时为 null，header 因此不画后端后缀——新对话
  // 本来就没有已定的后端，选谁在输入区的 AnswerAgentMenu。
  const currentAgentKind = currentSession?.agent_kind ?? null

  // 切会话 / 首次打开：把**这个会话上次的本轮选择**（勾了哪几个 AI + 各用什么模型）
  // 一起装回来。不做这一步，刷新一次就退回「不勾 + 默认模型」——多答用户每开一次
  // 都要重勾重选。
  useEffect(() => {
    hydrateAnswerSelection(sessionId)
  }, [sessionId, hydrateAnswerSelection])

  // 本地没选过时，用服务端记录的「上一轮实际用的模型」兜底（`AgentSession.llm_model`
  // 由 stream 层回写）。这条让**换浏览器/换设备**也能续上，而 localStorage 只管
  // 「刚选还没跑」的那一小段。
  useEffect(() => {
    const kind = currentSession?.agent_kind
    const model = currentSession?.llm_model
    // Bot 默认值交给服务端解析。上轮故障降级实际使用的模型不是用户显式覆盖。
    if (kind && model && !currentSession?.bot_id) seedAnswerModel(kind, model)
  }, [currentSession?.agent_kind, currentSession?.llm_model, currentSession?.bot_id, seedAnswerModel])

  // 收件人回填：列表告诉我们这个会话当初绑的是哪条 Bot，把它装回 store 的收件人槽
  // （语义与「为什么不放 switchSession」见 store/bot.ts）。切会话时 store 已把它清成
  // null，这里只负责把**当前会话的**那条装回去——所以 chip 显示的是「这个会话归谁」。
  //
  // 依赖只认 `bot_id` 这一个值：会话没变、绑定没变时不重跑，律师在新对话里选的收件人
  // 不会被一次无关的列表刷新覆盖（切会话/新建会话都会改变这个值）。
  const sessionBotId = currentSession?.bot_id ?? ''
  useEffect(() => {
    if (!sessionBotId) return
    selectBot(sessionBotId)
  }, [sessionBotId, selectBot])

  // 每轮流结束后刷新会话列表：首条消息会自动生成标题，标题要能浮上来
  useEffect(() => {
    if (!streaming && (sessionId || context)) {
      void queryClient.invalidateQueries({ queryKey: SESSIONS_QUERY_PREFIX })
    }
  }, [streaming, sessionId, context, queryClient])

  // 后台任务跑完（updated_at 变化）自动重拉转录：任务的通知消息/产出
  // 不在宿主的流式路径里，只能靠轮询发现的 updated_at 变化来刷新。
  // 对话式会话不走这里（store 已实时追加，重拉只会浪费一次请求）。
  const prevTaskUpdatedRef = useRef('')
  useEffect(() => {
    if (currentSession?.origin !== 'task') return
    const updatedAt = currentSession.updated_at
    if (!updatedAt || updatedAt === prevTaskUpdatedRef.current) return
    const isFirst = prevTaskUpdatedRef.current === ''
    prevTaskUpdatedRef.current = updatedAt
    if (!isFirst && !streaming) void refreshHistory()
  }, [currentSession, streaming, refreshHistory])

  const pendingAgentKind = resolveAnswerAgents({ backends, answerAgents })[0] ?? selectedAgentKind

  return {
    currentTitle: currentSession?.title ?? '',
    currentModel: currentSession?.llm_model ?? '',
    currentAgentKind,
    // 当前会话所用后端的能力声明：输入区据此隐藏插话/压缩入口（`steer=false` 的后端
    // 会把用户敲进去的话丢掉而不报错，比直接禁用糟糕得多）。新对话 / 首轮列表尚未
    // 刷新时按本轮勾选的第一个可用后端推导（与 store/turn.ts 建会话口径一致），
    // 未勾时回落 selectedAgentKind。
    currentCapabilities: resolveCapabilities(backends, currentAgentKind ?? pendingAgentKind),
  }
}
