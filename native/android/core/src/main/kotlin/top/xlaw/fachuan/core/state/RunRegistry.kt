package top.xlaw.fachuan.core.state

import top.xlaw.fachuan.core.model.AgentSpec
import top.xlaw.fachuan.core.model.DraftKey
import top.xlaw.fachuan.core.model.RegenerateMode
import top.xlaw.fachuan.core.model.SSEFrame
import top.xlaw.fachuan.core.model.SendSnapshot

/** 单轮运行阶段（与 Apple `RunRegistry.swift` / Linux `run_registry.rs` 同构，lanes §5.1）。 */
enum class RunPhase {
    Creating,
    Uploading,
    Submitting,
    Streaming,
    Stopping,
    Reconciling,
    CreationUnknown,
    StopUnknown,
    Retryable,
    NeedsSync,
    Completed,
    Degraded,
    Cancelled,
    Failed,
}

data class UploadProgress(val id: String, val filename: String, val state: UploadState)

enum class UploadState { Waiting, Uploading, Uploaded, Failed }

/**
 * 一次会话运行（按 `agent` 分栏，第一期单栏但数据结构预留）。
 *
 * 关键规则（lanes §4.2 / §4.3）：
 * - 游标 `lastEventId` 只由被 `accept` 的帧推进；被拒帧不推进
 * - `accept` 校验：回放限制、栏位匹配、`run_id` 学到的服务端运行 ID、游标单调递增
 * - `done` 按栏：只有 `finish_reason∈{ok,degraded}` 且 `message_id>0` 且该栏无 error 才确认
 * - `error` 帧不终止流；`rate_limited` 读 retry_after_seconds
 */
class SessionRun(val id: String, val agents: List<AgentSpec>, val multi: Boolean = agents.size > 1) {
    val bubbles: MutableMap<String, String> = HashMap() // lane -> 本地 assistant 气泡 ID
    val closed: MutableSet<String> = HashSet()
    val failed: MutableSet<String> = HashSet()
    val confirmed: MutableMap<String, Int> = HashMap()
    val serverRuns: MutableMap<String, String> = HashMap()
    val startedLanes: MutableSet<String> = HashSet()
    val skippedLanes: MutableSet<String> = HashSet()
    var lastEventId: Long = 0
    var degraded: Boolean = false
    var duplicate: Boolean = false
    var rateLimited: Boolean = false
    var retryAfterMillis: Long? = null
    var receivedFrame: Boolean = false
    var phase: RunPhase = RunPhase.Creating
    var mayHaveRun: Boolean = false
    var failedAll: Boolean = false

    /** 运行所属会话（本地草稿创建前为 null）；用于按会话落点、按 run 所属会话发 abort。 */
    var sessionId: String? = null

    /** 是否已开始提交（POST /messages 可能已送达服务端）；false 时失败可安全回滚原稿。 */
    var submitted: Boolean = false

    /** 用户已请求停止；`stopAcknowledged` 记录是否拿到明确停止回执（aborted/not_running/409）。 */
    var stopRequested: Boolean = false
    var stopAcknowledged: Boolean = false

    /** 本轮冻结的发送快照（用于 done 确认清 outbox / 失败 hold / 同键重试）。 */
    var snapshot: SendSnapshot? = null

    /** 最近一条 error 帧的可读文案（保留具体原因，finalize 时优先展示而不是通用文案）。 */
    var lastErrorText: String? = null

    /**
     * 重生成 / 续写来源（`null` = 普通发送）：来源消息的落库主键与模式。
     * 重生成不占 outbox、不发新用户消息、不新建会话；旧回答由服务端 `metadata.superseded` 取代，
     * 本地在确认后把新回答替换到旧气泡位置（保留原阅读锚点）。
     */
    var regenerateFromId: Int? = null
    var regenerateMode: RegenerateMode? = null

    /** 重生成时被本地弱化（`superseded=true`）的旧助手气泡 id（确认后从转录移除/失败恢复）。 */
    var regenerateOldBubbleId: String? = null

    /** 重生成目标没有显式 agentKind 时，服务端按会话默认后端运行，SSE 的 `agent` 不强匹配。 */
    var acceptAnyAgentLane: Boolean = false

    val isRegenerate: Boolean get() = regenerateFromId != null

    fun accept(event: top.xlaw.fachuan.core.model.AgentStreamEvent, cursor: Long?, replay: Boolean): Boolean {
        if (replay && !REPLAY_ACCEPTED.contains(event.type)) return false
        val incomingSession = event.sessionId
        if (!incomingSession.isNullOrEmpty() && !sessionId.isNullOrEmpty() && incomingSession != sessionId) return false
        val agent = event.agent.orEmpty()
        val lane = if (multi) agent else ""
        if (multi && agent.isEmpty()) {
            if (!MULTI_ANON_ACCEPTED.contains(event.type)) return false
        } else {
            if (bubbles[lane] == null || closed.contains(lane)) return false
            if (!multi && !acceptAnyAgentLane && agent.isNotEmpty() && agents.firstOrNull()?.kind != agent) {
                return false
            }
        }
        if (cursor != null && cursor <= lastEventId) return false
        val server = event.runId
        if (!server.isNullOrEmpty()) {
            if (replay && serverRuns[lane] != server) return false
            val expected = serverRuns[lane]
            if (expected != null && server != expected) return false
            if (serverRuns.any { it.key != lane && it.value == server }) return false
            serverRuns[lane] = server
        } else if (replay && event.type == "done" && serverRuns[lane] != null) {
            return false
        }
        if (cursor != null) lastEventId = cursor
        if (multi && lane.isNotEmpty()) startedLanes.add(lane)
        if (event.type == "activity" && event.status == "degraded") degraded = true
        receivedFrame = true
        if (!replay) phase = RunPhase.Streaming
        if (!NON_RUN_TYPES.contains(event.type)) mayHaveRun = true
        return true
    }

    fun recordError(code: String?, retryAfterSeconds: Int?) {
        when (code?.lowercase()) {
            "duplicate_message" -> duplicate = true
            "rate_limited" -> rateLimited = true
        }
        if (retryAfterSeconds != null && retryAfterSeconds > 0) {
            retryAfterMillis = System.currentTimeMillis() + retryAfterSeconds * 1000L
        }
    }

    fun isConfirmedLane(lane: String): Boolean = confirmed.containsKey(lane)

    fun allLanesConfirmed(): Boolean = bubbles.keys.isNotEmpty() &&
        bubbles.keys.all { closed.contains(it) && confirmed.containsKey(it) && !failed.contains(it) }

    companion object {
        private val REPLAY_ACCEPTED = setOf("approval_request", "question_request", "citations", "error", "done")
        private val MULTI_ANON_ACCEPTED =
            setOf("meta", "activity", "usage", "approval_request", "question_request", "error")
        private val NON_RUN_TYPES = setOf("meta", "activity", "error")
    }
}

/** 运行槽注册表：同一会话只允许一轮活动流（第一期单活槽；Apple 上限 3 已预留）。 */
class RunRegistry(private val maxConcurrent: Int = 1) {
    private val activeRuns = LinkedHashMap<String, SessionRun>()

    val activeCount: Int get() = activeRuns.size
    val activeSessionIds: Set<String> get() = activeRuns.keys

    fun hasActiveRun(sessionId: String): Boolean = activeRuns.containsKey(sessionId)

    fun activeOtherSessionIds(excludingSessionId: String): List<String> =
        activeRuns.keys.filter { it != excludingSessionId }

    fun begin(sessionId: String, run: SessionRun) {
        check(!activeRuns.containsKey(sessionId)) { "同一会话只允许一轮活动流" }
        check(activeRuns.size < maxConcurrent) { "并发会话槽已满" }
        activeRuns[sessionId] = run
    }

    fun release(sessionId: String, run: SessionRun) {
        if (activeRuns[sessionId] == run) activeRuns.remove(sessionId)
    }

    fun get(sessionId: String): SessionRun? = activeRuns[sessionId]
    fun clear() = activeRuns.clear()
}

/**
 * 待办索引（审批 / 提问）：`(session, type, itemId)` 去重 + 本地已处理墓碑，
 * 迟到 SSE 帧、回放、旧快照不能复活（lanes §5.3 / §9）。
 */
class PendingIndex {
    private val handled: MutableSet<String> = HashSet()

    fun isHandled(sessionId: String?, kind: String, itemId: String): Boolean =
        handled.contains(key(sessionId, kind, itemId))

    fun markHandled(sessionId: String?, kind: String, itemId: String) {
        handled.add(key(sessionId, kind, itemId))
    }

    fun clear() = handled.clear()

    private fun key(sessionId: String?, kind: String, itemId: String): String = "${sessionId.orEmpty()}|$kind|$itemId"
}

/** 33ms 合并 delta 的待冲刷缓冲（首帧直出，遇控制帧同步冲刷）。 */
class DeltaBuffer(private val maxPending: Int = 512) {
    private val pendingDelta = StringBuilder()
    private val pendingThinking = StringBuilder()

    /** 追加片段；超出 [maxPending] 时先把旧内容冲刷并返回给调用方消费，避免静默丢字。 */
    fun append(type: String, chunk: String): Pair<String, String>? {
        val sb = if (type == "thinking") pendingThinking else pendingDelta
        val overflow = if (sb.isNotEmpty() && sb.length + chunk.length > maxPending) flush() else null
        sb.append(chunk)
        return overflow
    }

    val hasPending: Boolean get() = pendingDelta.isNotEmpty() || pendingThinking.isNotEmpty()

    fun flush(): Pair<String, String> {
        val delta = pendingDelta.toString()
        val thinking = pendingThinking.toString()
        pendingDelta.setLength(0)
        pendingThinking.setLength(0)
        return delta to thinking
    }
}

/** 把 SSE 帧与运行/转录连接起来的最小类型（App 层 Store 用；单测可单独用 SessionRun）。 */
data class RunFrameEnvelope(val frame: SSEFrame, val replay: Boolean = false)

/** 运行槽与草稿快照的绑定（用于 hold/finish）。 */
data class ActiveSend(val snapshot: SendSnapshot, val sessionId: String?)
