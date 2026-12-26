package top.xlaw.fachuan.core.stream

import top.xlaw.fachuan.core.model.AgentStreamEvent
import top.xlaw.fachuan.core.model.ChatRole
import top.xlaw.fachuan.core.model.Citation
import top.xlaw.fachuan.core.model.CopilotMessage
import top.xlaw.fachuan.core.model.PendingApproval
import top.xlaw.fachuan.core.model.PendingQuestion
import top.xlaw.fachuan.core.model.StreamActivityRecord
import top.xlaw.fachuan.core.model.StreamUsage
import top.xlaw.fachuan.core.model.ToolState
import top.xlaw.fachuan.core.model.UiActionRecord
import top.xlaw.fachuan.core.model.jsonElementString

/**
 * 纯函数式 SSE 事件归并：把一帧 [AgentStreamEvent] 应用到转录与待办卡片。
 * 与 Apple `StreamAccumulator.swift` 同口径（lanes §4.3 / §12）。
 */
object StreamAccumulator {

    data class ApplyResult(
        val messages: List<CopilotMessage>,
        val approvals: List<PendingApproval>,
        val questions: List<PendingQuestion>,
    )

    /**
     * 单栏：作用于「最后一条 streaming assistant」。
     */
    fun apply(
        event: AgentStreamEvent,
        messages: List<CopilotMessage>,
        approvals: List<PendingApproval>,
        questions: List<PendingQuestion>,
        nowMillis: () -> Long = { System.currentTimeMillis() },
    ): ApplyResult = applyCore(event, messages, approvals, questions, nowMillis, ::currentAssistantIndex)

    /**
     * 多栏：把帧写进 `event.agent` 对应的那一栏；返回 `null` 表示没有匹配的栏
     * （带栏标识的迟到帧不能回退写入别栏）。
     */
    fun applyLane(
        event: AgentStreamEvent,
        messages: List<CopilotMessage>,
        approvals: List<PendingApproval>,
        questions: List<PendingQuestion>,
        nowMillis: () -> Long = { System.currentTimeMillis() },
    ): ApplyResult? {
        val agent = event.agent.orEmpty()
        if (agent.isEmpty()) return null
        if (laneAssistantIndex(messages, agent) == null) return null
        return applyCore(event, messages, approvals, questions, nowMillis) { rows -> laneAssistantIndex(rows, agent) }
    }

    /** 回放/控制帧：绑定本轮确切占位（bubbleID），占位不再 streaming 也能应用。 */
    fun applyBound(
        event: AgentStreamEvent,
        bubbleId: String?,
        messages: List<CopilotMessage>,
        approvals: List<PendingApproval>,
        questions: List<PendingQuestion>,
        nowMillis: () -> Long = { System.currentTimeMillis() },
    ): ApplyResult = applyCore(event, messages, approvals, questions, nowMillis) { rows ->
        if (bubbleId == null) {
            null
        } else {
            rows.indexOfLast { it.role == ChatRole.Assistant && it.id == bubbleId }.takeIf { it >= 0 }
        }
    }

    private fun applyCore(
        event: AgentStreamEvent,
        messages: List<CopilotMessage>,
        approvals: List<PendingApproval>,
        questions: List<PendingQuestion>,
        nowMillis: () -> Long,
        assistantIndex: (List<CopilotMessage>) -> Int?,
    ): ApplyResult {
        val msgs = messages.toMutableList()
        val apps = approvals.toMutableList()
        val qs = questions.toMutableList()
        val now = nowMillis()

        when (event.type) {
            "delta" -> {
                val chunk = event.content
                if (!chunk.isNullOrEmpty()) {
                    val index = assistantIndex(msgs)
                    if (index != null) {
                        msgs[index] = msgs[index].copy(content = msgs[index].content + chunk, thinkingDone = true)
                    }
                }
            }

            "thinking" -> {
                val index = assistantIndex(msgs)
                if (index != null) {
                    val chunk = event.content
                    val thinking = if (!chunk.isNullOrEmpty()) msgs[index].thinking + chunk else msgs[index].thinking
                    msgs[index] = msgs[index].copy(thinking = thinking, thinkingDone = false)
                }
            }

            "tool_call" -> applyToolCall(event, msgs, now)

            "tool_result" -> applyToolResult(event, msgs, now)

            "tool_cancelled" -> {
                val index = toolIndex(event, msgs)
                if (index != null) {
                    val current = msgs[index]
                    val state = if (current.toolState == null || current.toolState == ToolState.Running ||
                        current.toolState == ToolState.Paused
                    ) {
                        ToolState.Stopped
                    } else {
                        current.toolState
                    }
                    msgs[index] = current.copy(
                        streaming = false,
                        toolState = state,
                        toolEndedAt = current.toolEndedAt ?: now,
                    )
                }
            }

            "citations" -> {
                val incoming = Transcript.narrowCitations(event.citations)
                val index = assistantIndex(msgs)
                if (incoming.isNotEmpty() && index != null) {
                    msgs[index] = msgs[index].copy(
                        citations = Transcript.mergeCitations(msgs[index].citations, incoming),
                    )
                }
            }

            "approval_request" -> {
                val approvalId = event.approvalId
                if (!approvalId.isNullOrEmpty() && apps.none { it.approvalId == approvalId }) {
                    apps.add(
                        PendingApproval(
                            approvalId = approvalId,
                            sessionId = event.sessionId,
                            toolName = event.toolName.orEmpty(),
                            toolArgs = event.toolArgs ?: kotlinx.serialization.json.JsonObject(emptyMap()),
                            message = event.message.orEmpty(),
                            riskLevel = event.riskLevel,
                            needsSecondConfirmation = event.needsSecondConfirmation ?: true,
                            agent = event.agent,
                        ),
                    )
                }
            }

            "question_request" -> {
                val questionId = event.questionId
                val specs = event.questions
                if (!questionId.isNullOrEmpty() && !specs.isNullOrEmpty() && qs.none { it.questionId == questionId }) {
                    qs.add(
                        PendingQuestion(
                            questionId = questionId,
                            sessionId = event.sessionId.orEmpty(),
                            questions = specs,
                            timeoutSeconds = event.timeoutSeconds,
                            agentKind = event.agent,
                        ),
                    )
                }
            }

            "error" -> {
                val index = assistantIndex(msgs)
                if (index != null) {
                    // `error` 帧不终止流（CONTRACT §2.2）；终态（streaming=false/failed=true/thinkingDone=true）
                    // 由 AppSessionStore 在 EOF/对账时结算（真机 F-01 不得留「正在思考…」僵尸气泡）。
                    val current = msgs[index]
                    msgs[index] = current.copy(failed = true, thinkingDone = true)
                }
            }

            "done" -> {
                val index = assistantIndex(msgs)
                if (index != null) {
                    val current = msgs[index]
                    val messageId = event.messageId?.takeIf { it > 0 } ?: current.serverId
                    val reason = event.finishReason ?: "ok"
                    msgs[index] = current.copy(
                        streaming = false,
                        serverId = messageId,
                        finishReason = reason,
                        // `finish_reason=error` 即使没有独立 error 帧，也必须在气泡上标失败（D-06）。
                        failed = current.failed || reason == "error",
                        truncated = current.truncated || reason == "cancelled",
                        contextUsedTokens = event.contextUsedTokens ?: current.contextUsedTokens,
                        contextTotalTokens = event.contextTotalTokens ?: current.contextTotalTokens,
                    )
                }
            }

            "meta" -> {
                val index = assistantIndex(msgs)
                if (index != null) {
                    val current = msgs[index]
                    val agents = event.agents.orEmpty().filter { it.isNotEmpty() }
                    msgs[index] = current.copy(
                        metaSessionId = event.sessionId ?: current.metaSessionId,
                        metaAgents = if (agents.isNotEmpty()) agents else current.metaAgents,
                    )
                }
            }

            "activity" -> {
                val index = assistantIndex(msgs)
                if (index != null) {
                    val current = msgs[index]
                    msgs[index] = current.copy(
                        activityLog = current.activityLog + StreamActivityRecord(
                            status = event.status.orEmpty(),
                            reason = event.reason.orEmpty(),
                            agent = event.agent?.takeIf { it.isNotEmpty() },
                            position = event.position,
                            work = event.work,
                        ),
                    )
                }
            }

            "compaction" -> {
                val index = assistantIndex(msgs)
                val phase = event.phase.orEmpty()
                if (index != null && phase.isNotEmpty()) {
                    val current = msgs[index]
                    msgs[index] = current.copy(compactionNotices = current.compactionNotices + phase)
                }
            }

            "usage" -> {
                val delta = usageFrom(event)
                val index = assistantIndex(msgs)
                if (index != null && delta != null) {
                    val current = msgs[index]
                    msgs[index] = current.copy(usage = (current.usage ?: StreamUsage()) + delta.toUsage())
                }
            }

            "ui_action" -> {
                val index = assistantIndex(msgs)
                val callId = event.callId.orEmpty()
                if (index != null && callId.isNotEmpty()) {
                    val current = msgs[index]
                    if (current.uiActionLog.none { it.type == "ui_action" && it.id == callId }) {
                        msgs[index] = current.copy(
                            uiActionLog = current.uiActionLog + UiActionRecord(
                                type = "ui_action",
                                id = callId,
                                action = event.action.orEmpty(),
                                route = event.route,
                                batchId = event.batchId,
                                sequence = event.sequence,
                            ),
                        )
                    }
                }
            }

            "ui_snapshot_request" -> {
                val index = assistantIndex(msgs)
                val requestId = event.requestId.orEmpty()
                if (index != null && requestId.isNotEmpty()) {
                    val current = msgs[index]
                    if (current.uiActionLog.none { it.type == "ui_snapshot_request" && it.id == requestId }) {
                        msgs[index] = current.copy(
                            uiActionLog = current.uiActionLog + UiActionRecord(
                                type = "ui_snapshot_request",
                                id = requestId,
                                page = event.page,
                            ),
                        )
                    }
                }
            }

            else -> Unit // unknown / tool_*（已单独分支）：不直接入转录，原样字段由事件模型/调用方保留
        }
        return ApplyResult(msgs, apps, qs)
    }

    // ── Tool helpers ────────────────────────────────────────────────────

    private fun applyToolCall(event: AgentStreamEvent, msgs: MutableList<CopilotMessage>, now: Long) {
        val state = if (event.status == "paused") ToolState.Paused else ToolState.Running
        val index = toolIndex(event, msgs)
        if (index != null) {
            val current = msgs[index]
            if (current.toolEndedAt != null) return
            msgs[index] = current.copy(
                toolName = event.name?.takeIf { it.isNotEmpty() } ?: current.toolName,
                agentKind = event.agent?.takeIf { it.isNotEmpty() } ?: current.agentKind,
                streaming = true,
                toolState = state,
                toolStartedAt = current.toolStartedAt ?: now,
                toolArgs = event.arguments ?: current.toolArgs,
            )
            return
        }
        msgs.add(
            CopilotMessage(
                id = nextLocalId(msgs, "tool"),
                role = ChatRole.Tool,
                content = "",
                streaming = true,
                agentKind = event.agent?.takeIf { it.isNotEmpty() },
                toolName = event.name?.takeIf { it.isNotEmpty() },
                toolCallId = event.toolCallId?.takeIf { it.isNotEmpty() },
                toolState = state,
                toolStartedAt = now,
                toolArgs = event.arguments,
            ),
        )
    }

    private fun applyToolResult(event: AgentStreamEvent, msgs: MutableList<CopilotMessage>, now: Long) {
        val result = event.result.orEmpty()
        val state = if (event.isError == true) ToolState.Error else ToolState.Ok
        val index = toolIndex(event, msgs)
        if (index != null) {
            val current = msgs[index]
            if (current.toolState == ToolState.Stopped) {
                // 已 stopped 保持 stopped（先到终态胜），但回填第一次到达的结果正文
                msgs[index] = current.copy(content = result, truncated = false)
                return
            }
            if (!current.streaming && current.toolEndedAt != null) return
            msgs[index] = current.copy(
                content = result,
                truncated = false,
                streaming = false,
                toolState = state,
                toolEndedAt = now,
                toolName = if (event.name?.isNotEmpty() == true &&
                    current.toolName == null
                ) {
                    event.name
                } else {
                    current.toolName
                },
            )
            return
        }
        msgs.add(
            CopilotMessage(
                id = nextLocalId(msgs, "tool"),
                role = ChatRole.Tool,
                content = result,
                streaming = false,
                truncated = false,
                agentKind = event.agent?.takeIf { it.isNotEmpty() },
                toolName = event.name?.takeIf { it.isNotEmpty() },
                toolCallId = event.toolCallId?.takeIf { it.isNotEmpty() },
                toolState = state,
                toolEndedAt = now,
            ),
        )
    }

    // ── Lookup helpers ──────────────────────────────────────────────────

    private fun currentAssistantIndex(messages: List<CopilotMessage>): Int? =
        messages.indexOfLast { it.role == ChatRole.Assistant && it.streaming }.takeIf { it >= 0 }

    private fun laneAssistantIndex(messages: List<CopilotMessage>, agent: String): Int? = messages.indexOfLast {
        it.role == ChatRole.Assistant && it.agentKind == agent && it.streaming
    }.takeIf { it >= 0 }

    private fun toolIndex(event: AgentStreamEvent, messages: List<CopilotMessage>): Int? {
        val callId = event.toolCallId
        if (callId.isNullOrEmpty()) return null
        return messages.indexOfLast { row ->
            row.role == ChatRole.Tool && row.toolCallId == callId &&
                (event.agent == null || row.agentKind == null || event.agent == row.agentKind)
        }.takeIf { it >= 0 }
    }

    private fun nextLocalId(messages: List<CopilotMessage>, prefix: String): String =
        "$prefix-${messages.size}-${messages.hashCode()}"

    /** 从 usage 事件提取 token 计数；非 usage 或全空返回 null。 */
    fun usageFrom(event: AgentStreamEvent): UsageDelta? {
        if (event.type != "usage") return null
        if (event.outputTokens == null && event.inputTokens == null &&
            event.cacheReadTokens == null && event.cacheWriteTokens == null
        ) {
            return null
        }
        return UsageDelta(
            output = event.outputTokens ?: 0,
            input = event.inputTokens ?: 0,
            cacheRead = event.cacheReadTokens ?: 0,
            cacheWrite = event.cacheWriteTokens ?: 0,
        )
    }

    data class UsageDelta(val output: Int, val input: Int, val cacheRead: Int, val cacheWrite: Int) {
        fun toUsage(): StreamUsage = StreamUsage(
            inputTokens = input,
            outputTokens = output,
            cacheReadTokens = cacheRead,
            cacheWriteTokens = cacheWrite,
        )
    }

    /** 从 error 事件的 detail 里读退避秒数（`retry_after_seconds` / `retry_after`）。 */
    fun retryAfterSeconds(event: AgentStreamEvent): Int? {
        val detail = event.detail ?: return null
        val raw = detail["retry_after_seconds"] ?: detail["retry_after"] ?: detail["retryAfterSeconds"]
        val text = jsonElementString(raw) ?: return null
        return text.toIntOrNull()?.takeIf { it > 0 }
    }
}
