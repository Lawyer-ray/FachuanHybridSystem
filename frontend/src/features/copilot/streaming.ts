/**
 * SSE 流消费器：读 Response.body、切帧、按事件类型分发给 handlers。
 *
 * 从 store.send 中抽出（保持 store 只做状态编排）：帧解析在 domain/sse.ts（纯函数），
 * 这里负责 reader 生命周期、帧序号（`id:` → `lastEventId`）与收尾账（sawDone /
 * doneKinds / finishReasons / errorKinds / errorCodes）。**一帧该调哪个 handler** 在
 * {@link dispatchAgentEvent}：
 * 断线回放补的帧也走它，分派表全仓只有一份。handler 契约在 `stream-types.ts`。
 * 事件契约见 types.ts / 后端 chat_service。
 *
 * 循环读到底（done 帧后由服务端关流），调用方无需提前退出。
 */

import {
  agentOf,
  narrowCitations,
  normalizeServerId,
  parseSseEvent,
  runIdOf,
  sseFrameId,
  takeSseFrames,
} from './domain'
import type { DoneFinishReason, EventOrigin, StreamHandlers, StreamOutcome } from './stream-types'
import type { AgentStreamEvent } from './types'
import { narrowWork } from './domain/work'

/**
 * 契约面的 import 路径不变：`handlers/*` 与测试都写 `from './streaming'`。
 * 类型搬去 stream-types.ts 只是为了让本文件专注「读流」，不是新的出口约定。
 */
export type {
  DoneFinishReason,
  EventOrigin,
  StreamHandlers,
  StreamOutcome,
  UsagePayload,
} from './stream-types'

/**
 * done 帧里**显式**标注的来源；空串 = 这帧没写 `agent`。
 *
 * 不能用 `agentOf`：它对缺省值回落到 `pi`（多答前只有 pi 在跑），拿来记「谁
 * 跑完了」会把一条没标来源的 done 记成「pi 那一栏跑完了」——多答里 pi 不在第一栏
 * 时，真正跑完的那栏反而会被标成缺 done。
 *
 * 也不用帧里的 `agents`：那是本轮的**全量**栏清单，第一条 done 就带全家，拿它当
 * 「谁跑完了」会让缺 done 的栏永远不被发现——正好是那个静默空栏 bug。
 */
function explicitAgentOf(event: object): string {
  return ((event as { agent?: string }).agent ?? '').trim()
}

/**
 * 把**一帧**交给对应的 handler（全仓唯一的分派表）。
 *
 * 独立成函数有两个理由：
 * - 断线回放补的帧（`events/replay`）必须与实时帧落到**同一处**（审批卡 / 反问 /
 *   引用 / 水位 / done）——复制一份 switch 就是两份会慢慢漂移的真相；
 * - 分派只管「调哪个 handler」，**不**记收尾账（sawDone / doneKinds / errorCodes /
 *   lastEventId）。那些是「这条流发生了什么」的结论，属于读流的这一层：回放补帧
 *   发生在流已经结束之后，它不该改写这次断线的结论。
 */
export function dispatchAgentEvent(event: AgentStreamEvent, h: StreamHandlers): void {
  // 每帧自己的来源：双答时两个 agent 的事件交替到达，绝不能记在 handler 上
  const origin: EventOrigin = { kind: agentOf(event), runId: runIdOf(event) }
  switch (event.type) {
    case 'thinking':
      h.onProgress()
      h.onThinking(event.content, origin)
      break
    case 'delta':
      h.onProgress()
      h.onDelta(event.content, origin)
      break
    case 'citations':
      // 入站引用（逐句溯源）：一轮内可多次到达，每次只带新增那几条。
      // 收窄只有一处（narrowCitations），实时与历史回放共用同一判据。
      h.onCitations?.(narrowCitations(event.citations), origin)
      break
    case 'tool_call':
      h.onProgress()
      h.onToolCall(event, origin)
      break
    case 'tool_result':
      h.onToolResult(event, origin)
      break
    case 'tool_cancelled':
      // 单点取消的控制帧（不再是 tool_result：模型随后仍会收到一条取消结果并继续跑）。
      // 不调 onProgress：它不是「新一段推进」，只是把已有那一行提前结算。
      h.onToolCancelled?.(event, origin)
      break
    case 'usage':
      // origin 必须跟着走：多答要按栏归集，丢了来源就只能全算在主栏上
      h.onUsage(
        {
          outputTokens: event.output_tokens,
          inputTokens: event.input_tokens ?? 0,
          cacheReadTokens: event.cache_read_tokens ?? 0,
          cacheWriteTokens: event.cache_write_tokens ?? 0,
        },
        origin,
      )
      break
    case 'approval_request':
      h.onApproval(event, origin)
      break
    case 'question_request':
      // 提问不阻断流：卡片与审批同层并列渲染，模型在服务端等回答
      // （超时即按假设继续，前端仍可补答）
      h.onProgress()
      h.onQuestion?.(event, origin)
      break
    case 'ui_action':
      // 界面动作不是工具结果：不进转录、不落 tool 行，只交给执行层就地生效
      // （理由见 handlers/ui-action-handler.ts 文件头）。
      h.onProgress()
      h.onUiAction?.(event, origin)
      break
    case 'ui_snapshot_request':
      // AI 问「现在页面上是什么」：读页面注册表并回传（超时不是错误，后端按没问到继续）。
      // 与 onUiAction 成对：接口成员 + 这里的 case + streaming.ui-snapshot.test.ts 三件套。
      h.onProgress()
      h.onUiSnapshotRequest?.(event, origin)
      break
    case 'compaction':
      h.onCompaction(event.phase)
      break
    case 'activity':
      if (event.status === 'work') {
        const report = narrowWork(event.work)
        if (report) h.onWork?.(report, origin)
        break
      }
      // queued 时带 position（前方名次）；thinking 不入转录；
      // degraded 表示多答被降级成只跑主后端（aux 席位已满）
      if (event.status === 'queued' && typeof event.position === 'number') {
        h.onQueued(event.position)
      } else if (event.status === 'degraded') {
        h.onDegraded?.(event.reason ?? '本轮只跑了主后端')
      }
      break
    case 'error':
      // 每个失败方只发一条（后端保证不堆两条），这里按来源挂到对应栏。
      // 四件套整包转发——少传一个字段，前端就少一条可执行建议（见 onError 注释）。
      h.onProgress()
      h.onError(
        { message: event.message, code: event.code, scope: event.scope, detail: event.detail },
        origin,
      )
      break
    case 'done': {
      h.onProgress()
      // 落库主键先回填给该栏的气泡（评分/续写立刻可用），再收尾——
      // 顺序反了的话「收尾后气泡已不再是 streaming」那一步会漏掉主键。
      const messageId = normalizeServerId(event.message_id)
      if (messageId !== null) h.onDoneMessageId?.(messageId, origin)
      // 水位字段可选：旧后端 / pi 未上报时 undefined，前端隐藏水位显示
      h.onDone(
        event.context_used_tokens === undefined && event.context_total_tokens === undefined
          ? undefined
          : { used: event.context_used_tokens ?? null, total: event.context_total_tokens ?? null },
        origin,
        // done 的 `finish_reason` 是轮级结论（旧后端不带，缺省就是 ok）——
        // 不往下传，前端就只能靠「有没有 done」猜「这一轮跑成没有」
        event.finish_reason ?? 'ok',
      )
      break
    }
    default:
      break // meta / activity(thinking) 不入转录
  }
}

/** 消费一条 agent SSE 流，逐帧分发；流读尽或中途异常时返回/抛出。 */
export async function consumeAgentStream(resp: Response, h: StreamHandlers): Promise<StreamOutcome> {
  const reader = resp.body!.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  /** 收到 done 的栏（按显式 `agent`）；会话级 done 另记一个开关 */
  const doneKinds = new Set<string>()
  let sessionLevelDone = false
  /** 见过的最大帧序号（断线重连游标）；0 = 这条流一条 `id:` 都没带 */
  let lastEventId = 0
  /** error 帧上出现过的 code：`duplicate_message` 这类「不是失败」的 code 靠它分辨 */
  const errorCodes = new Set<string>()
  /** done 帧上的轮级结论（去重）与出过 error 帧的栏：收尾时判「这一栏算不算跑完」 */
  const finishReasons: DoneFinishReason[] = []
  const errorKinds = new Set<string>()
  for (;;) {
    const { done, value } = await reader.read()
    let frames: string[]
    if (done) {
      // EOF：缓冲区里的残渣要再解析一轮。`decoder.decode()` 无参调用把流式解码器
      // 里攒着的半个多字节字符冲出来（中文被切在 chunk 边界上时不冲就是乱码）。
      //
      // 为什么必须做：服务端写完最后一帧常常直接关流、不补 `\n\n`，那个尾巴上
      // 可能正好是 done（丢了就把正常轮次记成断流），也可能是最后一截正文或一次
      // usage（丢了就是可见的数据丢失）。
      buffer += decoder.decode()
      const tail = takeSseFrames(buffer)
      frames = tail.frames
      const leftover = tail.rest.trim()
      // 剩下的是没有空行结尾的那一帧（或半帧）：是完整 JSON 就照发，半帧由
      // parseSseEvent 的 JSON.parse 兜住（容错返回 null，流不当异常）
      if (leftover) frames = [...frames, leftover]
    } else {
      buffer += decoder.decode(value, { stream: true })
      const part = takeSseFrames(buffer)
      buffer = part.rest
      frames = part.frames
    }
    for (const frame of frames) {
      const event = parseSseEvent(frame)
      if (!event) continue
      const seq = sseFrameId(frame)
      if (seq !== null && seq > lastEventId) lastEventId = seq
      // 收尾账在**本层**记：它描述的是「这条流发生了什么」，不是「这一帧该调谁」。
      // 回放补帧只走 dispatchAgentEvent，不会污染这里（断线的结论早已定下）。
      if (event.type === 'error') {
        if (event.code) errorCodes.add(event.code)
        // error 帧是**每栏各发一条**的（多答时一个后端失败别的照常输出），
        // 所以帧里的 agent 就是「哪一栏没跑成」的唯一归属
        const who = explicitAgentOf(event)
        if (who) errorKinds.add(who)
      } else if (event.type === 'done') {
        // 按栏记账（只认显式 agent）：收尾时要能回答「哪一栏没等到 done」
        const who = explicitAgentOf(event)
        if (who) doneKinds.add(who)
        else sessionLevelDone = true
        // 轮级结论单独记：done 齐了不代表这轮跑成了（先跑半段、出错、再发 done）
        const reason = event.finish_reason ?? 'ok'
        if (!finishReasons.includes(reason)) finishReasons.push(reason)
      }
      dispatchAgentEvent(event, h)
    }
    // EOF 这一轮的 frames 已经分发完：必须跳出，否则 read() 会一直返回 done:true
    // 永不结束（缓冲区残渣会被反复重新分发，表现为整轮挂死）
    if (done) break
  }

  const outcome: StreamOutcome = {
    sawDone: sessionLevelDone || doneKinds.size > 0,
    doneKinds: [...doneKinds],
    sessionLevelDone,
    lastEventId,
    errorCodes: [...errorCodes],
    finishReasons,
    errorKinds: [...errorKinds],
  }
  // 两条通道，各管各的：回调给 handler 清瞬态（此刻仍在读循环的上下文里），返回值
  // 给 store 做收尾判定。store **不能**在回调里收尾：它还要 finishAssistant() 清
  // streaming，两处写同一帧状态会互相覆盖。
  h.onStreamEnd?.(outcome)
  return outcome
}
