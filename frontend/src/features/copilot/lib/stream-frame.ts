/**
 * 流式增量的**帧内合帧**（纯函数，无 React / 无定时器）：把一帧里到达的多段
 * delta 折成「每个气泡一段」的写回补丁（patch）。
 *
 * 为什么需要：`handlers/content-handlers.ts` 的 `onDelta` 每收到一段正文就跑
 * 一次 `s.messages.map(...)` 并写 store。1000 条转录时这条 map 是 O(1000)，而
 * SSE 的 delta 间隔可以短到十几毫秒（合成压测里 40 段连发），于是订阅 `messages`
 * 的组件每段都要整篇重算/重渲染一次（复核 R3/R7：1000 条流式 31.2 FPS、滚动
 * 40.8 FPS、DOM 31,159；200 条时两个指标都是 60 FPS）。合帧后**一帧最多一次
 * store 写入**，与四端原生同一口径（Android `DELTA_FLUSH_MS = 33L`、Linux
 * `timeout_add_local(33ms)`、Windows `_smoothTimer` 33ms）。
 *
 * 为什么是 33ms 而不是 rAF 的 16.7ms：`useSmoothStreamText` 本来就每 2 帧才放
 * 一次字（约 30Hz，见 `lib/smooth-stream.ts` 的 `SMOOTH_STREAM_TICK_FRAMES`），
 * 再密的 store 写入只会多跑几遍全量派生与重渲染、不会让字出来得更早；30Hz 与
 * 原生端同节拍，也能让「写入次数」与「放字节拍」对齐。
 *
 * 合帧只做两件事，且都不改变语义：
 * - **保序拼接**：同一气泡的正文（或思考）按到达顺序首尾相接，结果等于逐段
 *   追加。这条不变量是 markdown 的命门——`useSmoothStreamText` 的硬性要求是
 *   可见文本始终是全文的前缀，任何重排或丢段都会让整篇 markdown 原地重排。
 * - **按气泡归并**：一帧里每个 targetId 最多产出一段；正文与思考走各自通道
 *   （`thinkingDone` 只能由正文触发，不能被思考带过）。
 *
 * 调度不在这里：本模块只有 buffer 的纯变换，何时 flush 由接线层决定（每
 * `STREAM_FRAME_MS` 一次 + 流结束/停止时同步冲刷一次）。
 */

/** 合帧节拍（ms）：约 30Hz，与四端原生一致 */
export const STREAM_FRAME_MS = 33

/**
 * 文本通道。
 *
 * 两者必须分开累加：正文到达要顺带置 `thinkingDone`，而思考增量不能把
 * 「这一轮已经开答」这个结论带进来（见 `handlers/content-handlers.ts` 的注释）。
 */
export type StreamTextChannel = 'content' | 'thinking'

/** 一帧内某个气泡要写回 store 的增量（`content` / `thinking` 至少一段非空） */
export interface StreamFramePatch {
  /** 目标气泡 id（多答时按 `targetOf(kind)` 落到各自那一栏） */
  readonly targetId: string
  /** 本帧这一栏的正文增量；空串 = 本帧没正文到这栏 */
  readonly content: string
  /** 本帧这一栏的思考增量；空串 = 本帧没思考到这栏 */
  readonly thinking: string
}

/**
 * 一帧的增量缓冲：按气泡**首次出现**的顺序排列。
 *
 * 用数组而不是 Map：多答最多 4 栏，线性查找比哈希便宜，且保序是免费的——
 * 写入顺序要稳定，否则「同一帧内两栏的 pending 补丁」在 store 里落成不同的
 * 顺序，多答的渲染顺序就会随 delta 抖动。
 */
export type StreamFrameBuffer = readonly StreamFramePatch[]

/** 空缓冲：flush 之后回到它（调用方用引用相等判「这一帧没东西要写」） */
export const EMPTY_STREAM_FRAME: StreamFrameBuffer = []

/**
 * 把一段增量并进本帧缓冲，返回新的缓冲。
 *
 * `chunk` 为空串时返回**同一个引用**：`onDelta`/`onThinking` 原本就有
 * `if (!chunk) return` 的短路，这条约定让接线层能继续用引用相等跳过写 store。
 */
export function pushStreamChunk(
  buffer: StreamFrameBuffer,
  targetId: string,
  channel: StreamTextChannel,
  chunk: string,
): StreamFrameBuffer {
  if (!chunk) return buffer
  const index = buffer.findIndex((patch) => patch.targetId === targetId)
  if (index < 0) {
    const patch: StreamFramePatch = {
      targetId,
      content: channel === 'content' ? chunk : '',
      thinking: channel === 'thinking' ? chunk : '',
    }
    return [...buffer, patch]
  }
  return buffer.map((patch, i) => {
    if (i !== index) return patch
    return channel === 'content'
      ? { ...patch, content: patch.content + chunk }
      : { ...patch, thinking: patch.thinking + chunk }
  })
}
