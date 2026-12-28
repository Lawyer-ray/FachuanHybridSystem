package top.xlaw.fachuan.core.model

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject

// ── Auth ──────────────────────────────────────────────────────────────────

@Serializable
data class TokenPair(val access: String, val refresh: String)

@Serializable
data class LoginResponse(val access: String, val refresh: String, val username: String? = null)

@Serializable
data class TokenRefreshResponse(val access: String? = null, val refresh: String? = null)

@Serializable
data class RegisterResponse(
    val success: Boolean,
    val user: LawyerUser? = null,
    @SerialName("requires_approval") val requiresApproval: Boolean = true,
    @SerialName("setup_in_progress") val setupInProgress: Boolean = false,
    val message: String = "",
)

@Serializable
data class LawyerUser(
    val id: Int? = null,
    val username: String,
    @SerialName("real_name") val realName: String? = null,
    val phone: String? = null,
    @SerialName("is_admin") val isAdmin: Boolean? = null,
    @SerialName("is_active") val isActive: Boolean? = null,
    @SerialName("avatar_url") val avatarUrl: String? = null,
)

// ── Sessions / metadata ──────────────────────────────────────────────────

@Serializable
data class AgentSession(
    @SerialName("session_id") val sessionId: String,
    val title: String = "",
    val status: String = "",
    @SerialName("llm_model") val llmModel: String = "",
    @SerialName("agent_kind") val agentKind: String = "pi",
    @SerialName("bot_id") val botId: String? = null,
    val origin: String? = null,
    @SerialName("case_id") val caseId: Int? = null,
    @SerialName("contract_id") val contractId: Int? = null,
    @SerialName("scope_name") val scopeName: String? = null,
    @SerialName("task_state") val taskState: String? = null,
    @SerialName("task_id") val taskId: String? = null,
    @SerialName("task_finished_at") val taskFinishedAt: String? = null,
    @SerialName("task_error") val taskError: String? = null,
    @SerialName("created_at") val createdAt: String = "",
    @SerialName("updated_at") val updatedAt: String = "",
)

/** 会话归属范围（通用 / 合同 / 案件）。 */
@Serializable
data class SessionScope(val kind: Kind, val refId: Int? = null, val title: String = "") {
    enum class Kind(val wire: String) {
        Chat("chat"),
        Contract("contract"),
        Case("case"),
    }

    val origin: String
        get() = kind.wire

    val isChat: Boolean
        get() = kind == Kind.Chat

    companion object {
        val chat = SessionScope(Kind.Chat)

        fun fromOrigin(origin: String?, caseId: Int?, contractId: Int?, scopeName: String?): SessionScope? {
            val name = scopeName.orEmpty()
            return when {
                caseId != null && caseId > 0 && (origin == "case" || origin == "task") ->
                    SessionScope(Kind.Case, caseId, name)

                contractId != null && contractId > 0 && (origin == "contract" || origin == "task") ->
                    SessionScope(Kind.Contract, contractId, name)

                origin == "chat" || origin == "task" -> chat

                else -> null
            }
        }
    }
}

@Serializable
data class ScopeOption(
    val id: String,
    val kind: String,
    val name: String,
    @SerialName("contract_id") val contractId: Int? = null,
    val status: String? = null,
)

/** `GET /contracts/contracts` 分页响应里的列表项（只取 ScopeOption 需要的 3 个字段）。 */
@Serializable
data class ContractSlimDto(val id: Int? = null, val name: String = "", val status: String? = null)

/** `GET /contracts/contracts` 的分页信封 `{items, total, ...}`。 */
@Serializable
data class ContractListPageDto(val items: List<ContractSlimDto> = emptyList(), val total: Int = 0)

/** `GET /cases/cases`slim=true` 的列表项（只取 ScopeOption 需要的字段）。 */
@Serializable
data class CaseSlimDto(
    val id: Int? = null,
    val name: String = "",
    val status: String? = null,
    @SerialName("contract_id") val contractId: Int? = null,
)

@Serializable
data class AgentHistoryMessage(
    @SerialName("message_id") val messageId: Int,
    val role: String,
    val content: String = "",
    @SerialName("tool_name") val toolName: String = "",
    @SerialName("agent_kind") val agentKind: String? = null,
    val rating: String? = null,
    @SerialName("created_at") val createdAt: String = "",
    val metadata: JsonObject? = null,
)

@Serializable
data class AgentSpec(
    val kind: String,
    val model: String? = null,
    @SerialName("thinking_level") val thinkingLevel: String? = null,
)

@Serializable
data class BackendCapabilities(
    val streaming: Boolean? = null,
    @SerialName("tool_calls") val toolCalls: Boolean? = null,
    val approval: Boolean? = null,
    val compaction: Boolean? = null,
    @SerialName("manual_compaction") val manualCompaction: Boolean? = null,
    val steer: Boolean? = null,
    @SerialName("concurrent_in_session") val concurrentInSession: Boolean? = null,
    @SerialName("skill_delivery") val skillDelivery: String? = null,
)

@Serializable
data class BackendOption(
    val kind: String,
    val label: String = "",
    val description: String = "",
    val available: Boolean = true,
    val reason: String = "",
    val capabilities: BackendCapabilities? = null,
    val models: List<String>? = null,
    @SerialName("default_model") val defaultModel: String? = null,
    @SerialName("models_age_seconds") val modelsAgeSeconds: Int? = null,
    @SerialName("models_stale") val modelsStale: Boolean? = null,
    val action: String? = null,
    @SerialName("action_label") val actionLabel: String? = null,
    @SerialName("thinking_levels") val thinkingLevels: List<String>? = null,
)

@Serializable
data class SessionStats(
    @SerialName("output_tokens") val outputTokens: Int = 0,
    @SerialName("input_tokens") val inputTokens: Int = 0,
    @SerialName("cache_read_tokens") val cacheReadTokens: Int = 0,
    @SerialName("cache_write_tokens") val cacheWriteTokens: Int = 0,
    @SerialName("context_used_tokens") val contextUsedTokens: Int? = null,
    @SerialName("context_total_tokens") val contextTotalTokens: Int? = null,
    @SerialName("context_percent") val contextPercent: Double? = null,
)

@Serializable
data class CompactReceipt(
    val compacted: Boolean = false,
    @SerialName("context_used_tokens") val contextUsedTokens: Int? = null,
    @SerialName("context_total_tokens") val contextTotalTokens: Int? = null,
)

@Serializable
data class ContextUsage(
    val used: Int? = null,
    val total: Int? = null,
    // 会话累计（最新一轮 SessionStats 快照）四类 token 明细：旧构造/流式增量未刷新时为 null，不伪造 0。
    @SerialName("input_tokens") val inputTokens: Int? = null,
    @SerialName("output_tokens") val outputTokens: Int? = null,
    @SerialName("cache_read_tokens") val cacheReadTokens: Int? = null,
    @SerialName("cache_write_tokens") val cacheWriteTokens: Int? = null,
) {
    val percent: Int?
        get() {
            val u = used ?: return null
            val t = total ?: return null
            if (t <= 0) return null
            return kotlin.math.round(u.toDouble() / t * 100).toInt()
        }

    val tokenDetailText: String?
        get() {
            val u = used ?: return null
            val t = total ?: return null
            if (t <= 0) return null
            return "$u / $t tokens"
        }

    val percentLabel: String?
        get() {
            val u = used ?: return null
            val t = total ?: return null
            if (t <= 0) return null
            val raw = u * 100.0 / t
            if (raw > 0.0 && raw < 1.0) return "<1%"
            return "${kotlin.math.round(raw).toInt()}%"
        }
}

// ── Attachments / approvals / questions ─────────────────────────────────

@Serializable
data class OutgoingAttachment(val id: String, val filename: String, val mime: String, val data: ByteArray) {
    override fun equals(other: Any?): Boolean {
        if (this === other) return true
        if (other !is OutgoingAttachment) return false
        return id == other.id && filename == other.filename && mime == other.mime && data.contentEquals(other.data)
    }

    override fun hashCode(): Int {
        var result = id.hashCode()
        result = 31 * result + filename.hashCode()
        result = 31 * result + mime.hashCode()
        result = 31 * result + data.contentHashCode()
        return result
    }
}

@Serializable
data class AttachmentReceipt(
    @SerialName("attachment_id") val attachmentId: String,
    val filename: String = "",
    val size: Int = 0,
    val mime: String = "",
    @SerialName("ref_owner_kind") val refOwnerKind: String? = null,
    @SerialName("ref_contract_id") val refContractId: Int? = null,
    @SerialName("ref_subpath") val refSubpath: String? = null,
) {
    /** 引用型附件：只有非空 ref_contract_id + 非空 ref_subpath 才算（REVIEW/lanes §14-5）。 */
    val isFolderRef: Boolean
        get() = !refOwnerKind.isNullOrEmpty() && refContractId != null && !refSubpath.isNullOrEmpty()
}

@Serializable
data class AbortReceipt(val success: Boolean = false, val disposition: String = "")

/**
 * 运行中插话 / 追问的回执（`POST /agent/sessions/{id}/steer` 与 `.../follow-up`，L2）。
 * `disposition`：`queued` / `follow_up`（已排队，本轮结束后送达）、`handled`（已插入当前回答）、
 * `dropped` / `queue_full`（未送达）。后端回执 `success` 与 disposition 同源（见 `chat_api._steer_out`）。
 */
@Serializable
data class SteerReceipt(val success: Boolean = false, val disposition: String = "")

/** `DELETE /agent/sessions/{id}/queue` 的回执：撤回的排队消息文本列表（L2）。 */
@Serializable
data class ClearQueueReceipt(val success: Boolean = false, val messages: List<String> = emptyList())

@Serializable
data class RatingReceipt(@SerialName("message_id") val messageId: Int = 0, val rating: String = "")

/** `POST /agent/sessions/{id}/tools/{tool_call_id}/cancel` 的回执（`ok=false` 不是错误，只是就地提示）。 */
@Serializable
data class ToolCancelReceipt(
    val ok: Boolean = false,
    val reason: String = "",
    @SerialName("tool_call_id") val toolCallId: String = "",
)

/** 重生成 / 续写模式（后端 `RegenerateIn.mode`）。 */
enum class RegenerateMode(val wire: String) {
    Regenerate("regenerate"),
    Continue("continue"),
}

@Serializable
data class ApprovalDecideResult(val success: Boolean = false, val approved: Boolean = false, val error: String? = null)

@Serializable
data class QuestionAnswerItem(
    val id: String,
    val selections: List<String> = emptyList(),
    val text: String = "",
    val comment: String = "",
)

@Serializable
data class QuestionAnswerReceipt(
    val success: Boolean = false,
    val accepted: Boolean? = null,
    val note: String? = null,
    val error: String? = null,
)

@Serializable
data class QuestionOption(val label: String, val description: String = "")

@Serializable
data class QuestionSpec(
    val id: String,
    val question: String,
    val context: String = "",
    val options: List<QuestionOption> = emptyList(),
    @SerialName("allow_freeform") val allowFreeform: Boolean = true,
    @SerialName("allow_multiple") val allowMultiple: Boolean = false,
    @SerialName("allow_comment") val allowComment: Boolean = false,
)

@Serializable
data class PendingApproval(
    @SerialName("approval_id") val approvalId: String,
    @SerialName("session_id") val sessionId: String? = null,
    @SerialName("tool_name") val toolName: String = "",
    @SerialName("tool_args") val toolArgs: JsonObject = JsonObject(emptyMap()),
    val message: String = "",
    @SerialName("risk_level") val riskLevel: String? = null,
    /** 离线补拉无该字段时默认保守二次确认（CONTRACT §3 不变量 9）。 */
    @SerialName("needs_second_confirmation") val needsSecondConfirmation: Boolean = true,
    val agent: String? = null,
    @SerialName("waiter_dead") val waiterDead: Boolean = false,
    @SerialName("created_at") val createdAt: String? = null,
)

@Serializable
data class PendingQuestion(
    @SerialName("question_id") val questionId: String,
    @SerialName("session_id") val sessionId: String = "",
    val questions: List<QuestionSpec> = emptyList(),
    @SerialName("timeout_seconds") val timeoutSeconds: Double? = null,
    @SerialName("agent_kind") val agentKind: String? = null,
    val submitted: String? = null,
    @SerialName("created_at") val createdAt: String? = null,
)

// ── Citations / transcript ──────────────────────────────────────────────

@Serializable
data class Citation(
    @SerialName("cite_no") val citeNo: Int,
    val kind: String = "",
    @SerialName("ref_id") val refId: Int? = null,
    val name: String = "",
    val page: Int? = null,
    val clause: String? = null,
    @SerialName("chunk_id") val chunkId: Int? = null,
    @SerialName("attachment_id") val attachmentId: String? = null,
    val text: String = "",
    val keywords: List<String>? = null,
)

@Serializable
data class SentRefMeta(
    val kind: String,
    val ownerId: Int,
    val subpath: String,
    val name: String,
    val isFolder: Boolean = false,
)

@Serializable
data class SelectionQuote(val kind: String, val ownerId: Int, val subpath: String, val name: String, val text: String)

@Serializable
data class BizHint(val kind: String, val title: String, val refId: Int)

enum class ChatRole { User, Assistant, Tool }

enum class ToolState { Preparing, Running, Paused, Ok, Error, Stopped }

/** 流内 `usage` 事件累计（后端为逐段增量，需要累加而不是覆盖）。 */
data class StreamUsage(
    val inputTokens: Int = 0,
    val outputTokens: Int = 0,
    val cacheReadTokens: Int = 0,
    val cacheWriteTokens: Int = 0,
) {
    val totalTokens: Int get() = inputTokens + outputTokens + cacheReadTokens + cacheWriteTokens

    operator fun plus(other: StreamUsage): StreamUsage = StreamUsage(
        inputTokens = inputTokens + other.inputTokens,
        outputTokens = outputTokens + other.outputTokens,
        cacheReadTokens = cacheReadTokens + other.cacheReadTokens,
        cacheWriteTokens = cacheWriteTokens + other.cacheWriteTokens,
    )
}

/** `activity` 事件落点（工作过程/降级原因，不丢）。 */
data class StreamActivityRecord(
    val status: String = "",
    val reason: String = "",
    val agent: String? = null,
    val position: Int? = null,
    val work: JsonObject? = null,
)

/** `ui_action` / `ui_snapshot_request` 落点（转录内保留记录；实时回执由 Store 发、replay 不重发）。 */
data class UiActionRecord(
    val type: String,
    val id: String,
    val action: String = "",
    val route: String? = null,
    val page: String? = null,
    val batchId: String? = null,
    val sequence: Int? = null,
)

/** `POST /agent/ui-action-results` 回执（`success=false` 不是错误：等待方可能已超时）。 */
@Serializable
data class UiActionReceipt(val accepted: Boolean? = null, val success: Boolean? = null, val note: String? = null)

/** `POST /agent/ui-snapshots/{request_id}` 回执（`success=false` 不是错误：等待方可能已超时）。 */
@Serializable
data class UiSnapshotReceipt(val accepted: Boolean? = null, val success: Boolean? = null, val note: String? = null)

/** 历史用户消息里 `[已上传附件：name (attachment_id=…)]` 解析出的可点击附件引用（X4）。 */
@Serializable
data class MessageAttachmentRef(val name: String, val attachmentId: String)

data class CopilotMessage(
    val id: String,
    val serverId: Int? = null,
    val role: ChatRole,
    val content: String = "",
    val createdAt: String? = null,
    val streaming: Boolean = false,
    val failed: Boolean = false,
    val truncated: Boolean = false,
    val thinking: String = "",
    val thinkingDone: Boolean = false,
    val agentKind: String? = null,
    val toolName: String? = null,
    val toolCallId: String? = null,
    val citations: List<Citation> = emptyList(),
    val rating: String? = null,
    val refs: List<SentRefMeta> = emptyList(),
    val attachmentNames: List<String> = emptyList(),
    /** 历史/本地用户气泡附件（带 attachment_id，可点击下载预览）；`attachmentNames` 仍保留兼容。 */
    val attachments: List<MessageAttachmentRef> = emptyList(),
    val quote: SelectionQuote? = null,
    val pageHint: String? = null,
    val bizHint: BizHint? = null,
    val finishReason: String? = null,
    val contextUsedTokens: Int? = null,
    val contextTotalTokens: Int? = null,
    val toolState: ToolState? = null,
    val toolStartedAt: Long? = null,
    val toolEndedAt: Long? = null,
    val toolArgs: JsonElement? = null,
    /** 本地轮次标识（与 `SessionRun.id` 同值），用于把本地气泡与落库行对齐。 */
    val localTurn: String? = null,
    /** 同一轮的服务端 user 行已落库时，重复本地提问副本的标记（只用于展示折叠）。 */
    val isLocalCopy: Boolean = false,
    val activityLog: List<StreamActivityRecord> = emptyList(),
    /** `compaction` 事件的 phase 序列（start/end）。 */
    val compactionNotices: List<String> = emptyList(),
    val usage: StreamUsage? = null,
    val metaSessionId: String? = null,
    val metaAgents: List<String> = emptyList(),
    val uiActionLog: List<UiActionRecord> = emptyList(),
    /** 旧回答被重生成取代（后端 `metadata.superseded=true`）；UI 弱化/隐藏，历史合并双向剔除。 */
    val superseded: Boolean = false,
    /** 本轮发送快照 id（= `SendSnapshot.id`）；失败气泡据此对应 `state.recoverableSends` 的重试/取回。 */
    val sendSnapshotId: String? = null,
    /** 工具取消回执 `ok=false` 的就地提示（不弹全局错误）。 */
    val toolCancelReason: String? = null,
)

// ── SSE events ──────────────────────────────────────────────────────────

@Serializable
data class SSEFrame(val id: Long? = null, val event: AgentStreamEvent)

/**
 * 后端 `apps/agent/sse_types.py` 的 17 类事件的宽容承载结构。
 * 全部字段可选：未知字段/未来字段不导致整帧失败（REVIEW §3 不变量、lanes §4.3）。
 */
@Serializable
data class AgentStreamEvent(
    val type: String = "unknown",
    @SerialName("run_id") val runId: String? = null,
    val agent: String? = null,
    @SerialName("parent_run_id") val parentRunId: String? = null,
    @SerialName("session_id") val sessionId: String? = null,
    val agents: List<String>? = null,
    val content: String? = null,
    val status: String? = null,
    val position: Int? = null,
    val reason: String? = null,
    @SerialName("tool_call_id") val toolCallId: String? = null,
    val name: String? = null,
    val arguments: JsonElement? = null,
    val result: String? = null,
    @SerialName("is_error") val isError: Boolean? = null,
    @SerialName("approval_id") val approvalId: String? = null,
    @SerialName("tool_name") val toolName: String? = null,
    @SerialName("tool_args") val toolArgs: JsonObject? = null,
    val message: String? = null,
    @SerialName("risk_level") val riskLevel: String? = null,
    @SerialName("needs_second_confirmation") val needsSecondConfirmation: Boolean? = null,
    @SerialName("output_tokens") val outputTokens: Int? = null,
    @SerialName("input_tokens") val inputTokens: Int? = null,
    @SerialName("cache_read_tokens") val cacheReadTokens: Int? = null,
    @SerialName("cache_write_tokens") val cacheWriteTokens: Int? = null,
    @SerialName("question_id") val questionId: String? = null,
    val questions: List<QuestionSpec>? = null,
    @SerialName("timeout_seconds") val timeoutSeconds: Double? = null,
    @SerialName("call_id") val callId: String? = null,
    @SerialName("request_id") val requestId: String? = null,
    val action: String? = null,
    val route: String? = null,
    val sequence: Int? = null,
    @SerialName("batch_id") val batchId: String? = null,
    @SerialName("batch_index") val batchIndex: Int? = null,
    val page: String? = null,
    val phase: String? = null,
    val citations: List<Citation>? = null,
    val code: String? = null,
    val scope: String? = null,
    @SerialName("message_id") val messageId: Int? = null,
    @SerialName("finish_reason") val finishReason: String? = null,
    @SerialName("context_used_tokens") val contextUsedTokens: Int? = null,
    @SerialName("context_total_tokens") val contextTotalTokens: Int? = null,
    val detail: JsonObject? = null,
    val raw: JsonObject? = null,
    /** `activity.work` 等工作过程报告（lanes §14-7：保留原样，不丢字段）。 */
    val work: JsonObject? = null,
)

// ── Draft / outgoing ────────────────────────────────────────────────────

@Serializable
data class MentionCandidate(
    val kind: String,
    val refId: Int? = null,
    val label: String = "",
    val sublabel: String? = null,
    val subpath: String? = null,
    val ownerKind: String,
    val ownerId: Int,
)

@Serializable
data class DraftAttachment(val id: String, val filename: String, val mime: String, val size: Int) {
    // 原件只在内存中随草稿/快照持有，不参与序列化（Apple 同口径：重启后需重新选择）。
    @kotlinx.serialization.Transient
    var data: ByteArray? = null

    val needsReselection: Boolean
        get() = data == null

    companion object {
        val allowedExtensions: Set<String> =
            setOf("pdf", "docx", "doc", "png", "jpg", "jpeg", "tif", "tiff", "txt")
        const val MAX_BYTES: Int = 20 * 1024 * 1024

        fun from(outgoing: OutgoingAttachment): DraftAttachment =
            DraftAttachment(outgoing.id, outgoing.filename, outgoing.mime, outgoing.data.size).also {
                it.data =
                    outgoing.data
            }
    }
}

enum class SendMode(val wire: String) {
    Message("message"),
    Background("background"),
    Steer("steer"),
    FollowUp("followUp"),
}

@Serializable
data class DraftKey(
    val accountId: String,
    val sessionId: String? = null,
    val localId: String? = null,
    val kind: SessionScope.Kind? = null,
    val refId: Int? = null,
) {
    val isLocal: Boolean
        get() = sessionId == null

    fun matches(scope: SessionScope): Boolean = kind == scope.kind && refId == scope.refId

    companion object {
        fun local(accountId: String, scope: SessionScope?, localId: String): DraftKey =
            DraftKey(accountId = accountId, localId = localId, kind = scope?.kind, refId = scope?.refId)

        fun session(accountId: String, sessionId: String, scope: SessionScope?): DraftKey =
            DraftKey(accountId = accountId, sessionId = sessionId, kind = scope?.kind, refId = scope?.refId)
    }
}

@Serializable
data class DraftOwner(val key: DraftKey, val login: String, val generation: String, val editorId: String)

@Serializable
data class ComposerDraft(
    val key: DraftKey,
    val revision: Long = 0,
    val editorId: String = "",
    val text: String = "",
    val attachments: List<DraftAttachment> = emptyList(),
    val mentions: List<MentionCandidate> = emptyList(),
    val quote: SelectionQuote? = null,
    val sendMode: SendMode = SendMode.Message,
) {
    val hasMaterials: Boolean
        get() = attachments.isNotEmpty() || mentions.isNotEmpty() || quote != null

    val isEmpty: Boolean
        get() = text.isEmpty() && !hasMaterials
}

@Serializable
data class SendIntent(val owner: DraftOwner, val revision: Long, val mode: SendMode, val scope: SessionScope)

@Serializable
data class SendSnapshot(
    val id: String,
    val intent: SendIntent,
    val draft: ComposerDraft,
    val scope: SessionScope,
    val agents: List<AgentSpec>,
    val idempotencyKey: String? = null,
) {
    val text: String
        get() = draft.text.trim()
}

// ── Tasks / background (X1 / E4) ────────────────────────────────────────

/** `POST /agent/tasks` 的受理回执（后端 `TaskOut`）。 */
@Serializable
data class TaskReceipt(
    @SerialName("session_id") val sessionId: String = "",
    @SerialName("task_id") val taskId: String = "",
    @SerialName("task_state") val taskState: String = "",
    val title: String = "",
)

/** `GET /agent/tasks/{session_id}` 的状态回执（后端 `TaskOut`，与提交回执同形）。 */
@Serializable
data class TaskStatus(
    @SerialName("session_id") val sessionId: String = "",
    @SerialName("task_id") val taskId: String = "",
    @SerialName("task_state") val taskState: String = "",
    val title: String = "",
)

/** `DELETE /agent/tasks/{session_id}` 的回执：`success=false` 不是传输错误（如运行中不支持中途终止）。 */
@Serializable
data class TaskCancelReceipt(
    val success: Boolean = false,
    @SerialName("task_state") val taskState: String = "",
    val message: String = "",
)

/** `GET /agent/sessions/{session_id}/subtasks` 的一行（主 agent 派出的子任务）。 */
@Serializable
data class Subtask(
    @SerialName("subtask_id") val subtaskId: String = "",
    val kind: String = "",
    val status: String = "",
    val label: String = "",
    @SerialName("result_excerpt") val resultExcerpt: String = "",
    val tokens: Long = 0,
    @SerialName("duration_ms") val durationMs: Long = 0,
    @SerialName("created_at") val createdAt: String = "",
    @SerialName("finished_at") val finishedAt: String = "",
)

/** `BackgroundOut.items[]`：一条「后台还在跑」的工作（turn / subtask / task）。 */
@Serializable
data class BackgroundItem(
    val kind: String = "",
    val id: String = "",
    val label: String = "",
    val status: String = "",
    val agent: String = "",
    @SerialName("started_at") val startedAt: String = "",
)

/** `GET /agent/sessions/{session_id}/background` 的只读视图。 */
@Serializable
data class BackgroundInfo(
    @SerialName("session_id") val sessionId: String = "",
    val items: List<BackgroundItem> = emptyList(),
    val running: Int = 0,
)

/** 任务中心一行（`task_state` 归一化后的展示模型，不依赖当前会话）。 */
data class TaskItem(
    val sessionId: String,
    val taskId: String = "",
    val title: String = "",
    val state: TaskState = TaskState.Unknown,
    val taskError: String = "",
    val taskFinishedAt: String = "",
    val updatedAt: String = "",
    val scopeName: String = "",
) {
    enum class TaskState(val wire: String, val label: String) {
        Queued("queued", "排队中"),
        Running("running", "运行中"),
        Succeeded("succeeded", "已完成"),
        Failed("failed", "失败"),
        Cancelled("cancelled", "已取消"),
        Unknown("", "未知状态"),
        ;

        val isActive: Boolean get() = this == Queued || this == Running
        val isTerminal: Boolean get() = this == Succeeded || this == Failed || this == Cancelled

        companion object {
            /** 宽容解析：未知/空串一律回落 [Unknown]，不当异常。 */
            fun parse(raw: String?): TaskState {
                val cleaned = raw?.trim()?.lowercase().orEmpty()
                return entries.firstOrNull { it.wire.isNotEmpty() && it.wire == cleaned } ?: Unknown
            }
        }
    }

    /** 只有排队中的**任务会话**才支持取消（运行中后端诚实拒绝中途终止，见 task_runner.cancel_agent_task）。 */
    val supportsCancel: Boolean get() = state == TaskState.Queued

    /** 失败时展示的原因（人话，不含堆栈）。 */
    val failureText: String? get() = taskError.trim().takeIf { it.isNotEmpty() && state == TaskState.Failed }
}

/** 任务中心纯逻辑：从会话列表筛出任务、派生条目、排序与取消回执文案。 */
object TaskCenterModel {
    /** 从任意来源的会话列表中只取 `origin=task` 的会话（列表接口可能含全部会话）。 */
    fun fromSessions(sessions: List<AgentSession>): List<TaskItem> = sessions
        .filter { it.origin == "task" }
        .map { fromSession(it) }
        .sortedWith(compareBy<TaskItem> { sortRank(it) }.thenByDescending { it.updatedAt })

    fun fromSession(session: AgentSession): TaskItem = TaskItem(
        sessionId = session.sessionId,
        taskId = session.taskId.orEmpty(),
        title = session.title,
        state = TaskItem.TaskState.parse(session.taskState),
        taskError = session.taskError.orEmpty(),
        taskFinishedAt = session.taskFinishedAt.orEmpty(),
        updatedAt = session.updatedAt,
        scopeName = session.scopeName.orEmpty(),
    )

    /** 用 `GET /agent/tasks/{id}` 的最新状态覆盖本地条目（先读本地列表，回包为准）。 */
    fun merge(list: List<TaskItem>, fresh: TaskItem): List<TaskItem> {
        val idx = list.indexOfFirst { it.sessionId == fresh.sessionId }
        if (idx <
            0
        ) {
            return (list + fresh).sortedWith(compareBy<TaskItem> { sortRank(it) }.thenByDescending { it.updatedAt })
        }
        val merged = list.toMutableList()
        merged[idx] = list[idx].copy(
            taskId = fresh.taskId.ifBlank { list[idx].taskId },
            title = list[idx].title.ifBlank { fresh.title },
            state = fresh.state,
        )
        return merged
    }

    /** 活动中的排前面（排队 → 运行 → 失败 → 已完成 → 已取消），同档按更新时间倒序。 */
    fun sortRank(item: TaskItem): Int = when (item.state) {
        TaskItem.TaskState.Running -> 0
        TaskItem.TaskState.Queued -> 1
        TaskItem.TaskState.Failed -> 2
        TaskItem.TaskState.Succeeded -> 3
        TaskItem.TaskState.Cancelled -> 4
        TaskItem.TaskState.Unknown -> 5
    }

    /** 取消回执 → 用户可读提示（`success=false` 也如实展示后端说明）。 */
    fun cancelFeedback(receipt: TaskCancelReceipt): String {
        val message = receipt.message.trim()
        if (message.isNotEmpty()) return message
        return if (receipt.success) "已取消排队中的任务" else "该任务当前无法取消"
    }
}

// ── Usage (X5) ──────────────────────────────────────────────────────────

/** `GET /agent/usage` 汇总（`UsageOut`；字段缺失/为 null 一律宽容回落 0）。 */
@Serializable
data class UsageSummary(
    val runs: Int = 0,
    @SerialName("ok_runs") val okRuns: Int = 0,
    @SerialName("error_runs") val errorRuns: Int = 0,
    @SerialName("cancelled_runs") val cancelledRuns: Int = 0,
    @SerialName("input_tokens") val inputTokens: Long = 0,
    @SerialName("output_tokens") val outputTokens: Long = 0,
    @SerialName("total_tokens") val totalTokens: Long = 0,
    @SerialName("cache_read_tokens") val cacheReadTokens: Long = 0,
    @SerialName("cache_write_tokens") val cacheWriteTokens: Long = 0,
    @SerialName("cache_hit_rate") val cacheHitRate: Double = 0.0,
    @SerialName("tool_calls") val toolCalls: Int = 0,
    @SerialName("avg_duration_ms") val avgDurationMs: Long = 0,
    @SerialName("error_rate") val errorRate: Double = 0.0,
    @SerialName("month_tokens") val monthTokens: Long = 0,
    @SerialName("budget_tokens") val budgetTokens: Long = 0,
    @SerialName("budget_warn") val budgetWarn: Boolean = false,
)

/** `GET /agent/usage/daily` 一行（后端为 `list[dict]`，宽松解析）。 */
@Serializable
data class UsageDailyRow(
    val day: String = "",
    val runs: Int = 0,
    @SerialName("input_tokens") val inputTokens: Long = 0,
    @SerialName("output_tokens") val outputTokens: Long = 0,
    @SerialName("cache_read_tokens") val cacheReadTokens: Long = 0,
    @SerialName("cache_write_tokens") val cacheWriteTokens: Long = 0,
    val errors: Int = 0,
)

/** `GET /agent/usage/by-model` 一行（后端为 `list[dict]`，宽松解析）。 */
@Serializable
data class UsageByModelRow(
    val model: String = "",
    val runs: Int = 0,
    @SerialName("input_tokens") val inputTokens: Long = 0,
    @SerialName("output_tokens") val outputTokens: Long = 0,
    @SerialName("cache_read_tokens") val cacheReadTokens: Long = 0,
    @SerialName("cache_write_tokens") val cacheWriteTokens: Long = 0,
    @SerialName("cache_hit_rate") val cacheHitRate: Double = 0.0,
)

// ── @ 引用候选 / / 技能数据面 (X3) ──────────────────────────────────────

/** 文件夹或文书条目（案件 / 合同 `folder-entries` 的 folders[] / files[] 合一口径）。 */
@Serializable
data class FolderEntryItem(
    val name: String = "",
    val subpath: String = "",
    val size: Long = 0,
    @SerialName("modified_at") val modifiedAt: String = "",
    @SerialName("file_count") val fileCount: Int = 0,
)

/** `GET /cases/{id}/folder-entries` 与 `GET /contracts/{id}/folder-entries` 的响应（同形）。 */
@Serializable
data class FolderEntriesPage(
    val browsable: Boolean = false,
    val message: String? = null,
    @SerialName("path_display") val pathDisplay: String = "",
    val subpath: String = "",
    @SerialName("parent_subpath") val parentSubpath: String = "",
    val folders: List<FolderEntryItem> = emptyList(),
    val files: List<FolderEntryItem> = emptyList(),
) {
    /** 展平为 @ 引用候选列表：文件夹（kind=folder）在前、文书（kind=document）在后。 */
    fun candidates(): List<FolderEntryCandidate> =
        folders.map { FolderEntryCandidate(name = it.name, subpath = it.subpath, kind = "folder") } +
            files.map { FolderEntryCandidate(name = it.name, subpath = it.subpath, kind = "document") }
}

/** @ 引用候选（kind = `folder` | `document`；subpath 为绑定根下相对路径）。 */
@Serializable
data class FolderEntryCandidate(val name: String, val subpath: String, val kind: String)

/** `GET /agent/skills` 清单项的宽松投影（`SkillOut` 只取 `/` 菜单需要的字段）。 */
@Serializable
data class SkillSummary(
    val key: String = "",
    val name: String = "",
    val title: String = "",
    val description: String = "",
    val scope: String = "",
    val source: String = "",
    val enabled: Boolean = true,
    val effective: Boolean = true,
) {
    /** `/` 菜单里可用的技能：已启用且未被更高层遮蔽。 */
    val selectable: Boolean
        get() = enabled && effective && (key.isNotBlank() || name.isNotBlank())
}

/** `GET /agent/skills` 信封 `{skills: [...]}`。 */
@Serializable
data class SkillListDto(val skills: List<SkillSummary> = emptyList())

/** `POST/DELETE /agent/devices/push` 回执（后端 `PushDeviceAck` 固定 `{"ok": true}`）。 */
@Serializable
data class PushDeviceAck(val ok: Boolean = true)

/** `GET /agent/bots` 清单项：专业 Bot（按业务范围 `global`/`contract`/`case` 可复用）。 */
@Serializable
data class AgentBot(
    @SerialName("bot_id") val botId: String = "",
    val name: String = "",
    @SerialName("agent_kind") val agentKind: String = "pi",
    val model: String = "",
    @SerialName("scope_origin") val scopeOrigin: String = "global",
    @SerialName("scope_ref_id") val scopeRefId: Int? = null,
    @SerialName("scope_title") val scopeTitle: String = "",
    @SerialName("approval_tier") val approvalTier: String = "",
    val skills: List<String> = emptyList(),
    val instructions: String = "",
    @SerialName("is_builtin") val isBuiltin: Boolean = false,
    @SerialName("owner_id") val ownerId: Int? = null,
    @SerialName("created_at") val createdAt: String = "",
    @SerialName("updated_at") val updatedAt: String = "",
)
