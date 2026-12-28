package top.xlaw.fachuan.core.state

/**
 * SSE 流式正文合帧策略（纯逻辑，JVM 单测覆盖）。
 *
 * 背景：`AppSessionStore.executeSend` 把 `delta`/`thinking` 帧在 [DeltaBuffer] 里按固定 33ms 窗口合帧，
 * 每批刷新都会让 `messages` 产生新值并触发 mikepenz Markdown 整篇重解析。真机 R6/R7 性能采样显示
 * `bot/2P/SSE` 桶占掉帧 97%+，纯正文高速流是主因——正文越长，单次重解析越贵，而固定 30fps 的刷新
 * 频率对长文来说远超视觉可感知粒度。
 *
 * 策略：短正文保持 33ms（约 30fps，首字出字延迟最低）；正文跨过 1k / 4k 字后逐级放宽合帧窗口，
 * 把长文的整篇重解析次数降到约 14fps / 8.3fps。R9 真机纯正文高速流实测 `bot/2P/SSE` 仍占掉帧
 * 96–99%，配合 `MarkdownBody` 的已完成块缓存后进一步放宽长文合帧，但**语义完全不变**：
 * - 所有 delta 最终仍按顺序消费（`DeltaBuffer` 单次上限 512 字超限即提前冲刷，不丢字）；
 * - 控制帧（tool_call/tool_result/done/error/usage 等）仍由 `executeSend` 立即 `flushDeltaBuffer()`，
 *   不等待窗口；
 * - 停止/关流时 `closePump()` 也会立即冲刷。
 */
object StreamFlushPolicy {
    /** 基线合帧窗口（毫秒）：与历史固定值一致（约 30fps）。 */
    const val BASE_WINDOW_MS: Long = 33L

    /** 正文 < 1k 字时保持基线窗口。 */
    const val SHORT_CONTENT_LIMIT: Int = 1_000

    /** 正文 ≥ 4k 字时使用最宽窗口。 */
    const val LONG_CONTENT_LIMIT: Int = 4_000

    /** 1k–4k 字的中等窗口（约 14fps）。 */
    const val MEDIUM_WINDOW_MS: Long = 70L

    /** ≥4k 字的最宽窗口（约 8.3fps）。 */
    const val LONG_WINDOW_MS: Long = 120L

    /**
     * 按当前正文长度（含本批待冲刷字符）选择合帧窗口（毫秒）：
     * - `contentLength < 1_000` → [BASE_WINDOW_MS]（33ms）
     * - `1_000 <= contentLength < 4_000` → [MEDIUM_WINDOW_MS]（70ms）
     * - `contentLength >= 4_000` → [LONG_WINDOW_MS]（120ms）
     *
     * 负数按短正文处理（防御非法输入）。单调不减，保证窗口不会随长度增长反而缩短。
     */
    fun deltaFlushWindowMs(contentLength: Int): Long = when {
        contentLength < SHORT_CONTENT_LIMIT -> BASE_WINDOW_MS
        contentLength < LONG_CONTENT_LIMIT -> MEDIUM_WINDOW_MS
        else -> LONG_WINDOW_MS
    }
}

/**
 * 按栏累计流式字符数并给出下一批合帧窗口的追踪器（纯逻辑，非线程安全：调用方在 `deltaLock` 内使用）。
 *
 * 为什么按累计字符而不是读当前气泡长度：`executeSend` 里 `appendBuffered` 运行在 SSE 回调线程，
 * 直接读 `_state` 当前消息列表既跨线程又贵（要扫 messages 找气泡）；按栏累计 chunk 长度 O(1) 且单调，
 * 和气泡正文长度只差一个初始偏移，足以作为分段依据。
 */
class StreamFlushWindowTracker {
    private val laneLengths = HashMap<String, Int>()

    /**
     * 记入一栏的一批流式字符，返回此后应使用的合帧窗口（毫秒）。
     * 空栏从 0 累计；负的 chunk 长度按 0 处理（防御非法输入）。
     */
    fun recordChunk(lane: String, chunkLength: Int): Long {
        val next = (laneLengths[lane] ?: 0) + chunkLength.coerceAtLeast(0)
        laneLengths[lane] = next
        return StreamFlushPolicy.deltaFlushWindowMs(next)
    }

    /** 某栏当前累计字符数（测试/诊断用）。 */
    fun laneLength(lane: String): Int = laneLengths[lane] ?: 0

    /** 清空全部累计（新一轮发送复用同一实例时使用）。 */
    fun reset() {
        laneLengths.clear()
    }
}
