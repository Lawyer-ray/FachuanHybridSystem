/**
 * 一轮流**结束之后**要做的事：截断判定、工具行结算、给律师的那一句话、断线回放补帧、
 * 历史对账。
 *
 * 从 `turn-send.ts` 拆出：那边是「发送流水线」（建会话 → 上传附件 → 开流），
 * 这里是「流读完之后」。两者的失败模式正好相反——流水线失败必须**提示**，
 * 收尾阶段失败必须**静默降级**（正文已经在屏幕上了，不能再因为一次刷新失败
 * 把整轮变成错误）。
 *
 * 三条红线：
 * 1. **回放失败全程降级**：401 / 404 / 空数组 / 网络错都只当「没有可补的帧」，
 *    绝不抛、绝不卡住收尾。唯一的真相是服务端落库的历史，回放只是省一次刷新的优化。
 * 2. **先回放、再对账**：回放补的是控制帧（审批卡 / 反问 / 引用 / 水位 / done），
 *    历史对账补的是正文。顺序反了就等于把刚补上的卡又冲掉。
 * 3. **幂等键命中（duplicate_message）既不是断流也不是失败**：后端根本没跑这一轮，
 *    按断流处理会同时冒出「回答可能不完整」的截断标记，可这里一条回答都没有。
 *
 * 调用时机有硬约束：必须在 `streaming: false` **之后**调（`refreshHistory` 在
 * 流式中会直接跳过，避免与实时追加抢转录）。
 */

import * as copilotApi from '../api'
import { classifyStreamEnd, isDuplicateMessageCode } from '../domain'
import { dispatchAgentEvent } from '../streaming'
import type { StreamHandlers, StreamOutcome } from '../streaming'
import type { AgentHistoryMessage, CopilotState } from '../types'
import type { GetState, SetState } from './slice'

type CopilotSet = SetState<CopilotState>
type CopilotGet = GetState<CopilotState>

/**
 * 把给定的气泡标成「已中断」。
 *
 * **不是** `failed`：那是「本轮未做」（后端拒了 / 配额降级），而这里是「没等到完成
 * 信号」——后端可能还在跑，律师该做的是等或追问，而不是重发。
 *
 * 也不按 `streaming` 扫全场：只标本轮那几个 id，否则会误伤下一轮刚开的气泡
 * （停止后马上又发一句就能复现）。
 */
export function markInterrupted(set: CopilotSet, ids: ReadonlySet<string>): void {
  set((s) => ({
    messages: s.messages.map((m) =>
      // 已经标 `failed` 的栏有自己的「本轮未做」：再叠一个「已中断」会让一栏上挂两个
      // 徽标，读不出到底发生了什么（降级 + 断流同时发生时就会这样）
      m.role === 'assistant' && ids.has(m.id) && !m.failed
        ? { ...m, streaming: false, truncated: true }
        : m,
    ),
  }))
}

/**
 * 把**本轮**还在等结果的工具行结算成「已中止」。
 *
 * 停止与断线都会让这一轮的工具行永久停在 `running`：`tool_result` 再也不会到达，
 * 而 `toolState` 里早就有 `'stopped'` 却没有写入点——律师点了停止，屏幕上那几行
 * 工具照样转圈，看起来像「停止没生效」。
 *
 * **只动本轮**：给的 `ids` 是本轮的气泡 id，它在转录里的位置就是锚点——从它往下到
 * 下一个 `user` 消息（= 下一轮的开头）是这一轮的区域。不扫全场的 `running`：
 * 「停止后马上又发一句」时下一轮的工具行已经在同一个数组里，扫全场会把它们一起
 * 标成中止（与 {@link markInterrupted} 踩过的是同一个坑）。
 */
export function settleRunningTools(set: CopilotSet, ids: ReadonlySet<string>): void {
  set((s) => {
    const start = s.messages.findIndex((m) => ids.has(m.id))
    if (start < 0) return {}
    let end = s.messages.length
    for (let i = start + 1; i < s.messages.length; i += 1) {
      if (s.messages[i]!.role === 'user') {
        end = i
        break
      }
    }
    const settledAt = Date.now()
    return {
      messages: s.messages.map((m, i) =>
        i >= start &&
        i < end &&
        m.role === 'tool' &&
        (m.toolState === 'running' || m.toolState === 'preparing')
          ? // 补结束时刻：状态已经终结，耗时不该继续跟着时钟涨（见 ToolElapsed）
            { ...m, toolState: 'stopped' as const, toolEndedAt: m.toolEndedAt ?? settledAt }
          : m,
      ),
    }
  })
}

export interface SettleTurnArgs {
  outcome: StreamOutcome
  sessionId: string
  /** 本轮的 handlers：回放补回来的帧用**同一份**分发，审批卡/反问/引用才会落到该落的栏 */
  handlers: StreamHandlers
  /** 本轮登记的栏（单栏传 `[]`，口径见 domain/stream-guard.classifyStreamEnd） */
  lanes: readonly string[]
  /** 本轮各栏气泡 id：断流时只标它们，不能按 `streaming` 扫全场（会误伤下一轮） */
  laneIds: ReadonlySet<string>
  /** 栏 kind → 气泡 id */
  laneIdOf: (kind: string) => string
  /**
   * 用户按了停止（`ctrl.signal.aborted`）。
   *
   * 停止也是断连，而断连在这一层有两种完全相反的处置：真断线要**对账**（把服务端
   * 跑完的结果拉回来），主动停止要**保住屏幕上的正文**（对账会把转录整段换掉）。
   * 后端 C5 起两种情况下都会把这一轮跑完落库，所以停止后不回放、不提示，也不自动
   * 刷新——那是律师自己按的，刷新会让他以为「停止没生效」。
   */
  aborted: boolean
  get: CopilotGet
  set: CopilotSet
}

/**
 * 断线后把漏掉的控制帧补回来（`GET .../events/replay`）。
 *
 * 走**同一个** {@link dispatchAgentEvent}：审批卡 / 反问 / 引用 / 水位 / done 的
 * 分派只有一份，回放帧与实时帧必须落到同一处。返回真正分发了多少帧（测试与
 * 诊断用；业务上不看它）。
 *
 * 永不抛：401（不是我的会话）/ 404（会话没了）/ 空数组（Redis 未启用或 Stream
 * 已过 5 分钟 TTL）/ 网络失败，一律当成「没有可回放的帧」。
 */
export async function replayMissedFrames(
  sessionId: string,
  lastEventId: number,
  handlers: StreamHandlers,
): Promise<number> {
  // `0` = 这条流一条 `id:` 都没带（旧后端 / Redis 未启用）。此时不能回放：
  // 回放协议里 0 表示「从头」，会把**上一轮**的 done 一并补发，反而把这一轮错收尾。
  if (lastEventId <= 0) return 0
  try {
    const events = await copilotApi.fetchReplayEvents(sessionId, lastEventId)
    let replayed = 0
    for (const event of events ?? []) {
      // 后端返回的是反序列化后的 JSON：形状坏掉的一条跳过就好，不打断其余帧
      if (!event || typeof event.type !== 'string') continue
      dispatchAgentEvent(event, handlers)
      replayed += 1
    }
    return replayed
  } catch {
    return 0
  }
}

/**
 * 断线后补推一次对账的延迟。
 *
 * 只排**一次**、不轮询、不递归：断线续跑的后端会把这一轮跑到自然结束再落库，
 * 常见落库时机是「断线后几秒到几分钟」。排一次延迟刷新能让「结果稍后自动出现」
 * 不是一句空话，又不至于变成又一条后台轮询（轮询会把多标签页一起打爆）。
 *
 * 一次之后的接力不在这里：`hooks/use-active-session.ts` 的 8 秒定时器每拍都拉
 * 后台清单，清单由非空变空即为「后台跑完了」，由它触发一次历史刷新（后端
 * detached 上限 1800s，靠这里的一次性定时器覆盖不了）。
 */
const DISCONNECT_RECONCILE_MS = 8_000

/** 当前转录里助手气泡的数量（对账的最低门槛，见 {@link reconcileAfterDisconnect}） */
function countLocalAssistants(get: CopilotGet): number {
  return get().messages.filter((m) => m.role === 'assistant').length
}

/**
 * 拉一次服务端历史，判断它是否已经覆盖本地的助手气泡数；覆盖则返回这批行供复用。
 *
 * 用「数量 ≥」而不是「找本轮的那一条」：实时气泡用的是本地 id（`local-N`），没有
 * 可靠的本轮锚点；而本轮一旦落库必然**多**一条助手行，没落库则一定少一条。
 * 拉不到历史（网络错/404）返回 `null`，调用方按「没覆盖」处理，宁可不动转录。
 */
async function fetchHistoryCoveringAnswers(
  sessionId: string,
  localCount: number,
): Promise<AgentHistoryMessage[] | null> {
  try {
    const rows = await copilotApi.fetchHistory(sessionId)
    return rows.filter((r) => r.role === 'assistant').length >= localCount ? rows : null
  } catch {
    return null
  }
}

/**
 * 断线对账（保守）：**只在服务端历史确实覆盖了本轮时才替换转录**，否则保留本地正文。
 *
 * 为什么不能无脑 `refreshHistory()`：它是整段替换（`store/session.ts` 的
 * `messages: historyToMessages(rows)`），而真实断线最常见的位置是「长工具调用
 * 中途被掐」——那一刻服务端还没落库本轮回答，历史里只有提问。直接替换会把屏幕上
 * 已经流出的半截正文连同 `truncated` 标记一起冲掉，只剩一条提问：比不刷新更糟，
 * 而且提示文案还在说「结果稍后自动出现」，没有任何东西会去兑现它。
 *
 * 因此：
 * - 历史已覆盖本轮 → 整段替换（拿回权威版本，含引用/用量等落库事实）；
 * - 没覆盖 → **不换**，保留本地正文 + 截断标记，并排一次延迟对账。
 *
 * 两个调用点（EOF 断流的 `settleAfterStream`、以及浏览器里 `read()` 直接 reject 的
 * `turn-send` catch 分支）必须用**同一份**判据：catch 那一版原先是 `switchSession`，
 * 先清空再灌历史，长工具中途断线时屏幕上流出的正文会整段消失。
 *
 * 不在这里写 `truncated`：只有调用方知道**本轮是哪几个气泡**（`laneIds`），在这里按
 * `streaming` 扫全场会误伤下一轮刚开的气泡（与 {@link markInterrupted} 同一个坑）。
 * 调用方先 `markInterrupted` 再调本函数，顺序不能反。
 */
export async function reconcileOrKeep(sessionId: string, get: CopilotGet): Promise<void> {
  if (get().sessionId !== sessionId) return
  const rows = await fetchHistoryCoveringAnswers(sessionId, countLocalAssistants(get))
  if (rows) {
    // 行已经拉到手：直接交给 `refreshHistory`，不多打一次 HTTP
    await get().refreshHistory(rows)
    return
  }
  setTimeout(() => {
    // 期间用户切走 / 已经开始新的一轮：这次补账已无意义，也绝不能换掉别人的转录
    if (get().sessionId !== sessionId || get().streaming) return
    void fetchHistoryCoveringAnswers(sessionId, countLocalAssistants(get)).then((late) => {
      if (late && get().sessionId === sessionId) void get().refreshHistory(late)
    })
  }, DISCONNECT_RECONCILE_MS)
}

/**
 * 收尾一轮：判定 → 标注 → 提示 → （断线时）回放 + 对账。
 *
 * 本函数不抛（内部的刷新/回放各自吞掉异常），调用方可以直接 `await`。
 */
export async function settleAfterStream(args: SettleTurnArgs): Promise<void> {
  const { outcome, sessionId, handlers, lanes, laneIds, laneIdOf, aborted, get, set } = args

  // ① 幂等键命中：后端没跑这一轮（也不会发 done）。提示已由 onError 写进
  //    `lastError`（带 code 信封，提示文案与建议见 domain/error-codes 的 CODE_TABLE），
  //    这里只做收尾 + **一次**历史对账——那条消息和它当初的答案可能就在历史上。
  if (outcome.errorCodes.some(isDuplicateMessageCode)) {
    await get().refreshHistory()
    return
  }

  // ② 常规收尾：缺 done 就是截断（不标的话界面上是一排空栏，看起来像「AI 回答了
  //    但内容丢了」）。
  const verdict = classifyStreamEnd({
    lanes,
    doneKinds: outcome.doneKinds,
    sessionLevelDone: outcome.sessionLevelDone,
    // done 上的轮级结论 + error 帧的栏归属：只看 doneKinds 会把「先跑半段、出错、
    // 再发 done」的栏当成完整结束（见 domain/stream-guard 的 StreamEndFacts）
    finishReasons: outcome.finishReasons,
    errorKinds: outcome.errorKinds,
  })
  // 归得到栏就只标那几栏（不能把跑完的栏也标中断）；归不到 = 单栏/会话级 done，
  // 按「整轮气泡」的旧口径标本轮全部
  if (verdict.truncated) {
    markInterrupted(
      set,
      verdict.incompleteLanes.length > 0 ? new Set(verdict.incompleteLanes.map(laneIdOf)) : laneIds,
    )
  }
  // 主动停止与异常结束：本轮还在转圈的工具行不会再等到 `tool_result`，一律结算成
  // 「已中止」，否则它们会永远转下去（正常收尾时工具行早已是 ok / error，不动）。
  if (aborted || !outcome.sawDone) settleRunningTools(set, laneIds)
  // 主动停止：截断标记已打，到此为止（见 args.aborted 的注释）
  if (aborted) return
  // 更具体的错误优先：已说了「对比执行位已满」，再叠一句「连接提前结束」只会绕晕人
  const notice = verdict.notice
  if (notice) set((s) => ({ lastError: s.lastError ?? notice }))

  // ③ 异常结束（EOF 但没等到 done）：先把漏掉的控制帧补回来，再按历史对账。
  //    正文不会因为「连接断了」而消失——后端会把这一轮跑完落库，拉历史就能看见。
  if (!outcome.sawDone) {
    // 律师已经切走：这些帧属于**上一个**会话，灌进当前 store 就是串会话
    // （审批卡挂到别人的会话上）。切会话时会先 stop()，这里只是兵家大忌的兜底。
    if (get().sessionId !== sessionId) return
    await replayMissedFrames(sessionId, outcome.lastEventId, handlers)
    await reconcileOrKeep(sessionId, get)
  }
}
