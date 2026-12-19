/**
 * 流式消费的**契约面**：一帧能调哪些 handler（`StreamHandlers`）、流读完后
 * 留下什么结论（`StreamOutcome`）。
 *
 * 从 `streaming.ts` 拆出：那边负责 reader 生命周期、切帧与「收尾账」的统计
 * （sawDone / doneKinds / finishReasons / errorKinds / errorCodes / lastEventId），
 * 本文件只有类型。
 * 两个文件的分工是「实现」与「接口」——`handlers/*`、`turn-handlers.ts`、测试
 * 都只依赖这一份契约，不关心帧怎么读出来。
 *
 * import 路径仍是 `from './streaming'`（那边按原样 re-export，见其文件头）。
 */

import type { ErrorInput } from './domain'
import type { AgentStreamEvent, CitationRef, DoneFinishReason, WorkReport } from './types'

/**
 * done 帧的 `finish_reason`：这一轮怎么结束的。
 *
 * 定义在 `types.ts`（那里从生成物 `sse-events.ts` 反推），本文件只转出去：
 * 契约的单一来源是后端 `apps/agent/sse_types.py`，手抄一份就是第二个真相。
 */
export type { DoneFinishReason } from './types'

export type ToolCallEvent = Extract<AgentStreamEvent, { type: 'tool_call' }>
export type ToolResultEvent = Extract<AgentStreamEvent, { type: 'tool_result' }>
export type ToolCancelledEvent = Extract<AgentStreamEvent, { type: 'tool_cancelled' }>
export type ApprovalEvent = Extract<AgentStreamEvent, { type: 'approval_request' }>
export type QuestionEvent = Extract<AgentStreamEvent, { type: 'question_request' }>
export type UiActionEvent = Extract<AgentStreamEvent, { type: 'ui_action' }>
export type UiSnapshotRequestEvent = Extract<AgentStreamEvent, { type: 'ui_snapshot_request' }>

/**
 * usage 事件的归一化载荷。
 *
 * `cacheReadTokens` 是验证「提示词前缀稳定 → 命中 prompt cache」的唯一手段：
 * 它高说明前缀没变（记忆快照没漂、工具集没抖）、成本低；它低说明每轮都在
 * 重建前缀。命中率 = cacheRead / (input + cacheRead + cacheWrite)。
 */
export interface UsagePayload {
  outputTokens: number
  inputTokens: number
  cacheReadTokens: number
  cacheWriteTokens: number
}

/**
 * 「这一帧是谁产的」——多答时前端靠它把交错的事件分到各自的栏。
 *
 * 为什么带在**每个** handler 上而不是进 `StreamHandlers` 的构造参数：一帧只在
 * 帧解析那一刻知道自己的 `agent`，而 handler 是跨帧复用的。带参数的形状让
 * 「事件来自哪个 agent」跟着事件走，不会因为 handler 内部记状态而在交错流里
 * 串栏（两个 agent 的事件是交替到达的，状态一旦落到闭包里就会互相覆盖）。
 */
export interface EventOrigin {
  /** 事件里的 `agent`；缺失时按 pi（见 domain/dual.agentOf） */
  kind: string
  runId: string
}

export interface StreamHandlers {
  /** 思考增量（不计入正文） */
  onThinking(chunk: string, origin: EventOrigin): void
  /** 正文增量 */
  onDelta(chunk: string, origin: EventOrigin): void
  onToolCall(event: ToolCallEvent, origin: EventOrigin): void
  onToolResult(event: ToolResultEvent, origin: EventOrigin): void
  /**
   * 某一行的工具被取消了（`tool_cancelled` 控制帧：律师点了「停止这个工具」）。
   *
   * 与 `onUiAction` 同一类开关：**可选实现，但不实现就等于把取消丢掉**——那一行会
   * 一直转圈到 `tool_result` 到达（`tool_result` 会来，但可能还要几十秒），看起来像
   * 「停止没生效」。所以开关两侧必须成对改：本接口加成员 + `streaming.ts` 的
   * `switch (event.type)` 加 `case 'tool_cancelled'` + `streaming.tool-cancelled.test.ts`。
   *
   * 幂等：同一行的取消可能重复到达（用户连点 / 后端补帧），处理方只需重复写同一个
   * 结算态，不做「先判有没有」这类逻辑。
   */
  onToolCancelled?(event: ToolCancelledEvent, origin: EventOrigin): void
  /** usage 事件（pi 精确计数，一轮内多段 assistant 逐次上报）
   *
   * 传结构体而不是位置参数：字段还会长（cache 已是第三个维度），
   * 位置参数每加一个就要改所有实现，且容易错位。
   */
  onUsage(usage: UsagePayload, origin: EventOrigin): void
  /**
   * 审批请求。
   *
   * `origin` 不可省：多答时两栏可能同时要审批，卡上不写来源，律师根本分不清
   * 「这是哪条回答要用我的库表」。注意 `origin.kind` 缺失时会回落 pi（为了事件
   * 路由），**不能**拿它当栏来源——单栏/旧后端的「没有来源」由 handler 按本轮
   * 栏数（`columnCount`）判断并记空串。
   */
  onApproval(event: ApprovalEvent, origin: EventOrigin): void
  /**
   * 模型反问（结构化提问）。
   *
   * 可选实现，但**不实现就等于把提问丢掉**：后端会阻塞等 180s，然后按假设
   * 继续——法律场景里那等于「AI 自己编了个事实接着干」。所以真正开流的 store
   * 必须实现它。`questions` 是后端归一化后的自由形状（字段见
   * services/question.py），由 domain/question.normalizeQuestions 宽容解析。
   */
  onQuestion?(event: QuestionEvent, origin: EventOrigin): void
  /**
   * 界面动作下发（`ui_action`）。
   *
   * **可选实现，但不实现就等于把动作丢掉**：后端不会因为前端没接住而报错或重发
   * （T1 是单向指令），于是模型照旧对律师说「已帮你切过去」，页面一动不动，而日志
   * 里连一条错误都没有。2026-11-27 今天就踩了这一次：`createUiActionHandler` 返回的
   * 键名是事件名 `ui_action`，而这里的分发是写死的 `switch (event.type)`，没有
   * `case 'ui_action'`，帧直接落进 `default: break`——**编译期不报错**（`turn-handlers`
   * 用 spread 合并，TS 的 excess-property 检查对 spread 不生效）。
   * 因此开关两侧必须成对改：本接口加成员 + switch 加 case + 回归用例
   * `streaming.ui-action.test.ts` 钉死。
   *
   * 为什么带 `origin`：多栏并答时两栏都可能下发动动作，横幅要能标清「是哪一栏在动」
   * （单栏时 handler 按 `columnCount` 决定是否显示来源）。
   */
  onUiAction?(event: UiActionEvent, origin: EventOrigin): void
  /**
   * 页面状态快照请求（`ui_snapshot_request`）—— AI 想知道「现在页面上是什么」。
   *
   * 与 `onUiAction` 同一类开关：**可选实现，但不实现就等于把请求丢掉**，而后端只等 3 秒
   * （超时按「没问到」继续，不会重试），于是模型只能改问律师、白丢一次省往返的机会。
   * 2026-11-27 的 P0-1 就是「只加 handler 工厂、忘了 switch 的 case」，帧被静默丢弃。
   * 所以开关两侧必须成对改：本接口加成员 + switch 加 case + `streaming.ui-snapshot.test.ts`。
   */
  onUiSnapshotRequest?(event: UiSnapshotRequestEvent, origin: EventOrigin): void
  /**
   * 引用表增量（逐句溯源）。
   *
   * 一轮内可多次到达（后端按检索/引用产生顺序分段推），调用方必须**追加合并**而
   * 不是替换。载荷已是收窄后的 `CitationRef`（snake_case → camelCase 只在
   * domain/knowledge.narrowCitations 一处做）。可选实现：不实现就等于把溯源丢掉
   * ——正文里的 `[Kn]` 仍会渲染成纯文本，只是点不开。
   *
   * `origin` 不可省：多答时两栏各有自己的引用，写死主栏会把 A 栏引的材料挂到
   * B 栏的回答下面（点开的那份不是那句话的出处）。
   */
  onCitations?(citations: CitationRef[], origin: EventOrigin): void
  onWork?(work: WorkReport, origin: EventOrigin): void
  /** 排队事件：前方名次（1 起，含自己在队列中的位置） */
  onQueued(position: number): void
  /** 上下文压缩进行/完成（自动压缩原本无声，律师会以为 AI「失忆」） */
  onCompaction(phase: 'start' | 'end'): void
  /** 首个推进事件（delta/thinking/tool_call/error/done）：清掉排队提示 */
  onProgress(): void
  /**
   * 后端降级：本轮只跑了主后端（aux 席位已满），`reason` 是给律师看的一句话。
   *
   * 可选实现：不关心降级的调用方（测试替身、单后端路径）不必提供。不提供的话，
   * 被丢下的那几栏会一直留在 streaming 状态（光标转不停、done 永远不来），所以
   * 真正开多栏的 store 必须实现它。
   */
  onDegraded?(reason: string): void
  /**
   * 后端 `error` 帧。
   *
   * 传**整个结构体**（`message` + `code` / `scope` / `detail`）而不是光一个
   * `message`：后端从 2026-10 起就在帧上给了这三件套（`sse_types.py` 的
   * `ErrorMessage`），而这里曾经只转发 `event.message`，把 `code` / `scope` /
   * `detail` 全扔了。后果链：`lastError` 变成裸文案 → `classifyError` 拿不到
   * code → 一律落 `unknown` → 律师看到「未知错误｜请联系管理员」，而诊断里
   * 连 `detail.session_id` 都没有（2026-11-24 实测：`session_not_found` 就是
   * 这么被报成 unknown 的）。写方直接交给 `encodeError` 即可（见 lane-lifecycle）。
   */
  onError(err: ErrorInput, origin: EventOrigin): void
  /**
   * done 帧上的 `message_id`：本轮**落库的**助手消息主键（C3 起后端在 done 里回填）。
   *
   * 可选实现，但不实现就等于「这一轮的回答在刷新前永远没有主键」：评分/续写按钮
   * 都靠 `domain/message-id.ratableMessageId` 判定，没有主键就是灰的——律师看着
   * 刚生成的回答点不了赞、也续不了写，只有手动刷新一次会话才恢复。
   *
   * 只在帧上真的带了合法主键时才调（缺字段 / 0 / 非数字 = 旧后端或拿不到主键，
   * 一律不调），所以实现方不必再判空。
   */
  onDoneMessageId?(messageId: number, origin: EventOrigin): void
  /**
   * 某一方跑完。
   *
   * `origin` 不可省：双答时两个后端**各自**发 done（后端保证整轮只有一个
   * done 事件，但那是「会话级」的；每栏仍需要知道「我这栏跑完了」）。
   * 不收 origin 的话，先完成的那栏会让 `finishAssistant()` 把另一栏一起收掉
   * ——另一栏后续的 delta 无处可去，界面上就是「(无内容)」。
   *
   * `finishReason` 是**轮级**结论，后端盖在每一栏的 done 上（`multi.py`）：某栏
   * done 说 `degraded` **不**代表这栏失败，只代表本轮有栏没跑成。所以它只能当
   * 「本轮不干净」的开关，不能当「这栏失败」的证据。
   */
  onDone(
    context: { used: number | null; total: number | null } | undefined,
    origin: EventOrigin,
    finishReason: DoneFinishReason,
  ): void
  /**
   * 流到了 EOF——**不管有没有 done**。`sawDone=false` 就是「这是断流」。
   *
   * 与返回值分工：返回值是给**调用方**的收尾结论（store 据此按栏标截断），本回调
   * 是给 **handler 自己**的：有些状态只能靠「又一个事件」退场（如 `compaction end`
   * 才清的 `compacting`），流被掐断时它就永远转下去了。可选项。
   */
  onStreamEnd?(outcome: StreamOutcome): void
}

/**
 * 流的收尾结论。
 *
 * `sawDone=false` 是**可观测的异常**：连接被掐断时 `reader.read()` 只会正常
 * 返回 `done:true`，看上去和「服务端跑完了」一模一样——不区分就会把断流记成
 * 正常完成（红队审查 R1）。
 */
export interface StreamOutcome {
  /** 是否收到过 done 帧（每栏各发一条，多答时 ≥1 即算正常收尾） */
  sawDone: boolean
  /**
   * 真正收到 done 的栏（只认 done 帧里**显式**的 `agent`）。
   *
   * 全局 `sawDone` 回答不了「**哪一栏**跑完了」：三栏只到 1 个 done 时它照样是
   * `true`，另两栏就此静默留空（真实事故：界面上两个空栏头，看起来像「AI 回答了
   * 但内容丢了」）。按栏记账后，收尾时才能把缺的栏标「已中断」（判定见
   * domain/stream-guard.classifyStreamEnd）。
   */
  doneKinds: string[]
  /** 收到过「没写来源」的会话级 done（旧后端/单栏：等于整轮都收尾了） */
  sessionLevelDone: boolean
  /**
   * 见过的最大 SSE `id:`（后端控制帧序号）；`0` = 一条都没带。
   *
   * 断线重连的游标：`GET .../events/replay?last_event_id=<它>` 只补这之后的事件。
   * `0` 时**不要**回放——回放协议里 0 表示「从头」，会把上一轮的 done 一并补发
   * （旧后端/Redis 未启用的帧本来就没有戳，那时候回放也没有内容）。
   */
  lastEventId: number
  /**
   * error 帧上出现过的 code（去重，原样保留后端拼写）。
   *
   * 为什么要单独记：有些 code 不是「失败」，而是「这一轮根本没跑」（幂等键命中的
   * `duplicate_message` 就是），收尾路径必须能分辨，而 handler 只拿到单帧、看不到
   * 全局。认 code 不认文案——文案会改，code 是线路契约。
   */
  errorCodes: string[]
  /**
   * done 帧上的 `finish_reason`（去重，原样保留后端拼写；按到达顺序）。
   *
   * 它是「这一轮有没有跑成」的权威结论，而 `sawDone` 只回答「有没有收到收尾信号」
   * ——一栏可以先跑出半段、出错、再发 done，两者在那时完全不一样。
   */
  finishReasons: DoneFinishReason[]
  /**
   * 出过 error 帧的栏（按帧里**显式**的 `agent` 归集，去重）。
   *
   * 与 {@link StreamOutcome.finishReasons} 配对才有用：`finish_reason` 是轮级的，
   * error 帧才是「哪一栏没跑成」的归属（见 domain/stream-guard.classifyStreamEnd）。
   */
  errorKinds: string[]
}
