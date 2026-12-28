package top.xlaw.fachuan.store

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.async
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import okhttp3.Call
import top.xlaw.fachuan.core.auth.AuthManager
import top.xlaw.fachuan.core.model.AgentBot
import top.xlaw.fachuan.core.model.AgentHistoryMessage
import top.xlaw.fachuan.core.model.AgentSession
import top.xlaw.fachuan.core.model.AgentSpec
import top.xlaw.fachuan.core.model.AgentStreamEvent
import top.xlaw.fachuan.core.model.AttachmentReceipt
import top.xlaw.fachuan.core.model.BackendOption
import top.xlaw.fachuan.core.model.BackgroundInfo
import top.xlaw.fachuan.core.model.ChatRole
import top.xlaw.fachuan.core.model.ClearQueueReceipt
import top.xlaw.fachuan.core.model.ComposerDraft
import top.xlaw.fachuan.core.model.ContextUsage
import top.xlaw.fachuan.core.model.CopilotMessage
import top.xlaw.fachuan.core.model.DraftKey
import top.xlaw.fachuan.core.model.FachuanJson
import top.xlaw.fachuan.core.model.FolderEntriesPage
import top.xlaw.fachuan.core.model.FolderEntryCandidate
import top.xlaw.fachuan.core.model.LawyerUser
import top.xlaw.fachuan.core.model.MessageAttachmentRef
import top.xlaw.fachuan.core.model.OutgoingAttachment
import top.xlaw.fachuan.core.model.PendingApproval
import top.xlaw.fachuan.core.model.PendingQuestion
import top.xlaw.fachuan.core.model.QuestionAnswerItem
import top.xlaw.fachuan.core.model.RegenerateMode
import top.xlaw.fachuan.core.model.RegisterResponse
import top.xlaw.fachuan.core.model.SSEFrame
import top.xlaw.fachuan.core.model.ScopeOption
import top.xlaw.fachuan.core.model.SendMode
import top.xlaw.fachuan.core.model.SendSnapshot
import top.xlaw.fachuan.core.model.SessionScope
import top.xlaw.fachuan.core.model.SessionStats
import top.xlaw.fachuan.core.model.SkillSummary
import top.xlaw.fachuan.core.model.SteerReceipt
import top.xlaw.fachuan.core.model.Subtask
import top.xlaw.fachuan.core.model.TaskCancelReceipt
import top.xlaw.fachuan.core.model.TaskCenterModel
import top.xlaw.fachuan.core.model.TaskItem
import top.xlaw.fachuan.core.model.TaskReceipt
import top.xlaw.fachuan.core.model.TaskStatus
import top.xlaw.fachuan.core.model.TokenPair
import top.xlaw.fachuan.core.model.ToolCancelReceipt
import top.xlaw.fachuan.core.model.ToolState
import top.xlaw.fachuan.core.model.UiActionReceipt
import top.xlaw.fachuan.core.model.UiSnapshotReceipt
import top.xlaw.fachuan.core.model.UsageByModelRow
import top.xlaw.fachuan.core.model.UsageDailyRow
import top.xlaw.fachuan.core.model.UsageSummary
import top.xlaw.fachuan.core.net.ApiClient
import top.xlaw.fachuan.core.net.ApiError
import top.xlaw.fachuan.core.net.ErrorCopy
import top.xlaw.fachuan.core.security.AccountNamespace
import top.xlaw.fachuan.core.state.AgentCouncilPolicy
import top.xlaw.fachuan.core.state.AttachmentIntakePolicy
import top.xlaw.fachuan.core.state.BootstrapSelection
import top.xlaw.fachuan.core.state.BotSelectionPlan
import top.xlaw.fachuan.core.state.DeltaBuffer
import top.xlaw.fachuan.core.state.DraftBook
import top.xlaw.fachuan.core.state.DraftStorage
import top.xlaw.fachuan.core.state.MessageActions
import top.xlaw.fachuan.core.state.PendingIndex
import top.xlaw.fachuan.core.state.RunPhase
import top.xlaw.fachuan.core.state.RunRegistry
import top.xlaw.fachuan.core.state.SessionRun
import top.xlaw.fachuan.core.state.SteerPolicy
import top.xlaw.fachuan.core.state.StreamFlushPolicy
import top.xlaw.fachuan.core.state.StreamFlushWindowTracker
import top.xlaw.fachuan.core.state.UiActionPolicy
import top.xlaw.fachuan.core.state.botSelectionPlan
import top.xlaw.fachuan.core.stream.OutgoingBuilder
import top.xlaw.fachuan.core.stream.StreamAccumulator
import top.xlaw.fachuan.core.stream.Transcript
import top.xlaw.fachuan.core.stream.TranscriptReconciler
import top.xlaw.fachuan.data.cache.LEGACY_CACHE_ACCOUNT_ID
import top.xlaw.fachuan.data.cache.SessionCacheRepository
import top.xlaw.fachuan.data.settings.SettingsStore
import top.xlaw.fachuan.data.settings.WebViewPlatformState
import top.xlaw.fachuan.debug.appDebugBridge
import top.xlaw.fachuan.ui.web.DownloadEnvelope
import java.util.Collections
import java.util.IdentityHashMap
import java.util.UUID
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicLong

/** 业务 Store 依赖的 API 表面（生产实现为 [ApiClientGateway]；单测可注入确定性假实现）。 */
internal interface SessionApi {
    fun listSessions(
        limit: Int = 200,
        origin: String? = null,
        caseId: Int? = null,
        contractId: Int? = null,
    ): List<AgentSession>

    fun createSession(title: String, agentKind: String?, scope: SessionScope): AgentSession

    /** 建会话并指定专业 Bot（`POST /agent/sessions` 的 `bot_id`）；旧假实现不覆写回落三参。 */
    fun createSession(title: String, agentKind: String?, scope: SessionScope, botId: String?): AgentSession =
        createSession(title, agentKind, scope)

    /** `GET /agent/bots` 专业 Bot 清单；旧假实现可不覆写（默认空清单）。 */
    fun fetchBots(): List<AgentBot> = emptyList()

    fun renameSession(sessionId: String, title: String): AgentSession

    fun deleteSession(sessionId: String): Boolean

    fun fetchHistory(sessionId: String, limit: Int = 200, beforeId: Int? = null): List<AgentHistoryMessage>

    fun fetchBackends(): List<BackendOption>

    fun sessionStats(sessionId: String): SessionStats

    fun compact(sessionId: String): top.xlaw.fachuan.core.model.CompactReceipt

    fun fetchScopeOptions(): List<ScopeOption>

    fun abort(sessionId: String): top.xlaw.fachuan.core.model.AbortReceipt

    fun decideApproval(
        approvalId: String,
        approved: Boolean,
        reason: String = "",
    ): top.xlaw.fachuan.core.model.ApprovalDecideResult

    fun pendingApprovals(): List<PendingApproval>

    fun answerQuestion(
        questionId: String,
        answers: List<QuestionAnswerItem>,
        skipped: Boolean = false,
    ): top.xlaw.fachuan.core.model.QuestionAnswerReceipt

    fun pendingQuestions(): List<PendingQuestion>

    fun rateMessage(messageId: Int, rating: String): top.xlaw.fachuan.core.model.RatingReceipt

    fun replayEvents(sessionId: String, lastEventId: Long): List<AgentStreamEvent>

    fun uploadAttachment(sessionId: String, filename: String, mime: String, data: ByteArray): AttachmentReceipt

    fun sendMessage(
        sessionId: String,
        message: String,
        agents: List<AgentSpec>?,
        idempotencyKey: String?,
        onFrame: (SSEFrame) -> Unit,
        onCall: ((Call) -> Unit)? = null,
    )

    /** 重生成 / 续写（SSE）；假实现可不覆写，调用方会按「不可用」暴露错误而不是崩溃。 */
    fun regenerate(
        sessionId: String,
        fromMessageId: Int,
        mode: RegenerateMode,
        agents: List<String>?,
        onFrame: (SSEFrame) -> Unit,
        onCall: ((Call) -> Unit)? = null,
    ): Unit = throw UnsupportedOperationException("regenerate not implemented")

    /** 单点取消运行中的工具调用；`ok=false` 不是错误，只是就地提示。 */
    fun cancelTool(sessionId: String, toolCallId: String): ToolCancelReceipt =
        ToolCancelReceipt(ok = false, reason = "当前版本不支持取消工具调用")

    // ── 运行中插话 / 追问 / 撤回排队（L2）：旧假实现可不覆写 ──────────────

    fun steer(sessionId: String, message: String): SteerReceipt =
        throw UnsupportedOperationException("steer not implemented")

    fun followUp(sessionId: String, message: String): SteerReceipt =
        throw UnsupportedOperationException("followUp not implemented")

    fun clearQueue(sessionId: String): ClearQueueReceipt = ClearQueueReceipt(success = false)

    // ── 任务中心（X1）：旧假实现可不覆写 ───────────────────────────────

    fun submitTask(message: String, title: String, caseId: Int?, contractId: Int?, botId: String?): TaskReceipt =
        throw UnsupportedOperationException("submitTask not implemented")

    fun taskStatus(sessionId: String): TaskStatus = throw UnsupportedOperationException("taskStatus not implemented")

    fun cancelTask(sessionId: String): TaskCancelReceipt =
        throw UnsupportedOperationException("cancelTask not implemented")

    fun listSubtasks(sessionId: String, limit: Int = 20): List<Subtask> = emptyList()

    fun sessionBackground(sessionId: String): BackgroundInfo = BackgroundInfo(sessionId = sessionId)

    // ── 用量（X5） ───────────────────────────────────────────────────

    fun agentUsage(days: Int): UsageSummary = UsageSummary()

    fun usageDaily(days: Int): List<UsageDailyRow> = emptyList()

    fun usageByModel(days: Int): List<UsageByModelRow> = emptyList()

    // ── @ 引用与 / 技能数据面（X3） ─────────────────────────────────

    fun caseFolderEntries(caseId: Int, subpath: String): FolderEntriesPage = FolderEntriesPage()

    fun contractFolderEntries(contractId: Int, subpath: String): FolderEntriesPage = FolderEntriesPage()

    fun listSkills(scope: String): List<SkillSummary> = emptyList()

    /** 下载会话附件原件（X4 历史附件预览）；旧假实现可不覆写。 */
    fun downloadAttachment(sessionId: String, attachmentId: String): ByteArray =
        throw UnsupportedOperationException("downloadAttachment not implemented")

    // ── UI 动作回执 / 页面状态快照（D-21）；旧假实现可不覆写 ─────────────

    /** `POST /agent/ui-action-results`；`success=false` 不是错误。 */
    fun submitUiActionResult(
        callId: String,
        outcome: String,
        code: String = "",
        detail: String = "",
        observedLocation: String = "native",
    ): UiActionReceipt = UiActionReceipt()

    /** `POST /agent/ui-snapshots/{request_id}`；`success=false` 不是错误。 */
    fun submitUiSnapshot(
        requestId: String,
        state: Map<String, JsonElement> = emptyMap(),
        route: String = "native",
        note: String = "原生端无页面状态",
        availableActions: List<String> = emptyList(),
        blockedActions: List<String> = emptyList(),
        privateState: Map<String, JsonElement> = emptyMap(),
    ): UiSnapshotReceipt = UiSnapshotReceipt()
}

internal class ApiClientGateway(private val api: ApiClient) : SessionApi {
    override fun listSessions(limit: Int, origin: String?, caseId: Int?, contractId: Int?): List<AgentSession> =
        api.listSessions(limit, origin, caseId, contractId)

    override fun createSession(title: String, agentKind: String?, scope: SessionScope): AgentSession =
        api.createSession(title, agentKind, scope)

    override fun createSession(title: String, agentKind: String?, scope: SessionScope, botId: String?): AgentSession =
        api.createSession(title, agentKind, scope, botId)

    override fun fetchBots(): List<AgentBot> = api.fetchBots()

    override fun renameSession(sessionId: String, title: String): AgentSession = api.renameSession(sessionId, title)

    override fun deleteSession(sessionId: String): Boolean = api.deleteSession(sessionId)

    override fun fetchHistory(sessionId: String, limit: Int, beforeId: Int?): List<AgentHistoryMessage> =
        api.fetchHistory(sessionId, limit, beforeId)

    override fun fetchBackends(): List<BackendOption> = api.fetchBackends()

    override fun sessionStats(sessionId: String): SessionStats = api.sessionStats(sessionId)

    override fun compact(sessionId: String): top.xlaw.fachuan.core.model.CompactReceipt = api.compact(sessionId)

    override fun fetchScopeOptions(): List<ScopeOption> = api.fetchScopeOptions()

    override fun abort(sessionId: String): top.xlaw.fachuan.core.model.AbortReceipt = api.abort(sessionId)

    override fun decideApproval(
        approvalId: String,
        approved: Boolean,
        reason: String,
    ): top.xlaw.fachuan.core.model.ApprovalDecideResult = api.decideApproval(approvalId, approved, reason)

    override fun pendingApprovals(): List<PendingApproval> = api.pendingApprovals()

    override fun answerQuestion(
        questionId: String,
        answers: List<QuestionAnswerItem>,
        skipped: Boolean,
    ): top.xlaw.fachuan.core.model.QuestionAnswerReceipt = api.answerQuestion(questionId, answers, skipped)

    override fun pendingQuestions(): List<PendingQuestion> = api.pendingQuestions()

    override fun rateMessage(messageId: Int, rating: String): top.xlaw.fachuan.core.model.RatingReceipt =
        api.rateMessage(messageId, rating)

    override fun replayEvents(sessionId: String, lastEventId: Long): List<AgentStreamEvent> =
        api.replayEvents(sessionId, lastEventId)

    override fun uploadAttachment(
        sessionId: String,
        filename: String,
        mime: String,
        data: ByteArray,
    ): AttachmentReceipt = api.uploadAttachment(sessionId, filename, mime, data)

    override fun sendMessage(
        sessionId: String,
        message: String,
        agents: List<AgentSpec>?,
        idempotencyKey: String?,
        onFrame: (SSEFrame) -> Unit,
        onCall: ((Call) -> Unit)?,
    ) {
        api.sendMessage(sessionId, message, agents, idempotencyKey, onFrame, onCall)
    }

    override fun regenerate(
        sessionId: String,
        fromMessageId: Int,
        mode: RegenerateMode,
        agents: List<String>?,
        onFrame: (SSEFrame) -> Unit,
        onCall: ((Call) -> Unit)?,
    ) {
        api.regenerate(sessionId, fromMessageId, mode, agents, onFrame, onCall)
    }

    override fun cancelTool(sessionId: String, toolCallId: String): ToolCancelReceipt =
        api.cancelTool(sessionId, toolCallId)

    override fun steer(sessionId: String, message: String): SteerReceipt = api.steer(sessionId, message)

    override fun followUp(sessionId: String, message: String): SteerReceipt = api.followUp(sessionId, message)

    override fun clearQueue(sessionId: String): ClearQueueReceipt = api.clearQueue(sessionId)

    override fun submitTask(
        message: String,
        title: String,
        caseId: Int?,
        contractId: Int?,
        botId: String?,
    ): TaskReceipt = api.submitTask(message, title, caseId, contractId, botId)

    override fun taskStatus(sessionId: String): TaskStatus = api.taskStatus(sessionId)

    override fun cancelTask(sessionId: String): TaskCancelReceipt = api.cancelTask(sessionId)

    override fun listSubtasks(sessionId: String, limit: Int): List<Subtask> = api.listSubtasks(sessionId, limit)

    override fun sessionBackground(sessionId: String): BackgroundInfo = api.sessionBackground(sessionId)

    override fun agentUsage(days: Int): UsageSummary = api.agentUsage(days)

    override fun usageDaily(days: Int): List<UsageDailyRow> = api.usageDaily(days)

    override fun usageByModel(days: Int): List<UsageByModelRow> = api.usageByModel(days)

    override fun caseFolderEntries(caseId: Int, subpath: String): FolderEntriesPage =
        api.caseFolderEntries(caseId, subpath)

    override fun contractFolderEntries(contractId: Int, subpath: String): FolderEntriesPage =
        api.contractFolderEntries(contractId, subpath)

    override fun submitUiActionResult(
        callId: String,
        outcome: String,
        code: String,
        detail: String,
        observedLocation: String,
    ): UiActionReceipt = api.submitUiActionResult(callId, outcome, code, detail, observedLocation)

    override fun submitUiSnapshot(
        requestId: String,
        state: Map<String, JsonElement>,
        route: String,
        note: String,
        availableActions: List<String>,
        blockedActions: List<String>,
        privateState: Map<String, JsonElement>,
    ): UiSnapshotReceipt = api.submitUiSnapshot(
        requestId,
        state,
        route,
        note,
        availableActions,
        blockedActions,
        privateState,
    )

    override fun listSkills(scope: String): List<SkillSummary> = api.listSkills(scope)

    override fun downloadAttachment(sessionId: String, attachmentId: String): ByteArray =
        api.downloadAttachment(sessionId, attachmentId)
}

/** 多专家合议（L1）流式缓冲冲刷出来的单栏片段。 */
private data class LaneChunk(val lane: String, val delta: String, val thinking: String)

/** 历史附件下载后的预览载荷（X4：可点开历史用户消息附件）。 */
class HistoryAttachmentPreview(
    val filename: String,
    val bytes: ByteArray,
    val kind: AttachmentIntakePolicy.PreviewKind,
)

/** 界面状态（单一不可变快照）。 */
data class BotUiState(
    val user: LawyerUser? = null,
    val accountId: String? = null,
    val sessions: List<AgentSession> = emptyList(),
    val sessionsLoaded: Boolean = false,
    val currentSessionId: String? = null,
    val messages: List<CopilotMessage> = emptyList(),

    /** 正在切换会话并拉历史（对齐 Apple `isLoadingHistory`）：期间不渲染空态，避免闪一下「新对话」松鼠页。 */
    val loadingHistory: Boolean = false,
    val hasMoreHistory: Boolean = false,
    val loadingMoreHistory: Boolean = false,
    val approvals: List<PendingApproval> = emptyList(),
    val questions: List<PendingQuestion> = emptyList(),
    val streaming: Boolean = false,

    /** 已排队但尚未生效的插话/追问（L2；本轮结束/切会话/登出清空）。 */
    val queuedSteers: List<String> = emptyList(),

    /** 插话/追问/撤回排队请求在飞（防重入；失败也归位）。 */
    val isSteering: Boolean = false,
    val errorMessage: String? = null,
    val statusNotice: String? = null,
    val contextUsage: ContextUsage? = null,
    val backends: List<BackendOption> = emptyList(),
    /** `GET /agent/bots` 专业 Bot 清单（`loadBots` 拉取；失败保留旧值）。 */
    val bots: List<AgentBot> = emptyList(),
    /** 专业 Bot 收件人槽：下一条新会话建会话时作为 `bot_id`；切到已绑 Bot 的会话时由会话回填。 */
    val selectedBotId: String? = null,
    val scopeOptions: List<ScopeOption> = emptyList(),
    val selectedBackend: String? = null,
    val selectedModel: String? = null,
    val selectedThinkingLevel: String = "",
    val scope: SessionScope = SessionScope.chat,
    val draft: ComposerDraft? = null,
    val lastEventId: Long = 0,
    val loading: Boolean = false,
    val offline: Boolean = false,
    val tokenVersion: Long = 0,
    val pendingDownload: DownloadEnvelope? = null,
    val pendingWebPath: String? = null,
    val pendingTab: String? = null,
    val isCompacting: Boolean = false,
    val pendingExternalUrl: String? = null,
    val loggedOutByAuth: Boolean = false,
    val needsAccessVerification: Boolean = false,
    /** 当前编辑区可「同键重试 / 取回编辑」的未确认发送快照（来自 DraftBook.outbox，不含在飞）。 */
    val recoverableSends: List<SendSnapshot> = emptyList(),
    /** 正在提交的审批 / 提问 ID（防重复提交，卡片据此禁用按钮）。 */
    val submittingApprovalIds: Set<String> = emptySet(),
    val submittingQuestionIds: Set<String> = emptySet(),

    // ── 任务中心（X1）──
    /** `origin=task` 会话派生的任务条目（状态/错误/更新时间）；不依赖当前会话。 */
    val taskItems: List<TaskItem> = emptyList(),
    val taskLoading: Boolean = false,
    val taskError: String? = null,
    /** 正在请求取消的任务会话 ID（防重复点击，取消按钮据此禁用）。 */
    val cancellingTaskIds: Set<String> = emptySet(),
    /** 按会话缓存的「后台还在跑什么」与子任务清单。 */
    val backgroundBySession: Map<String, BackgroundInfo> = emptyMap(),
    val subtasksBySession: Map<String, List<Subtask>> = emptyMap(),

    // ── 全局待办（X2 补全）：不依赖当前会话，后台任务/其他会话的审批与提问也能提醒 ──
    val globalApprovals: List<PendingApproval> = emptyList(),
    val globalQuestions: List<PendingQuestion> = emptyList(),
    /** 通知点击定位待办卡的一次性信号（自增 nonce；Bot 待办区消费后把首张卡滚入视野）。 */
    val pendingFocusNonce: Int = 0,

    // ── 用量（X5）──
    val usageSummary: UsageSummary? = null,
    val usageDaily: List<UsageDailyRow> = emptyList(),
    val usageByModel: List<UsageByModelRow> = emptyList(),
    val usageLoading: Boolean = false,
    val usageError: String? = null,

    // ── @ 引用 / 技能数据面（X3）──
    val folderEntries: List<FolderEntryCandidate> = emptyList(),
    val skills: List<SkillSummary> = emptyList(),

    // ── 批4A：多专家合议（L1）与历史附件预览（X4）──
    /** 多专家合议选中的后端 kind（≤5，保序，首栏为主栏）；空表示按单选 `selectedBackend` 逻辑。 */
    val selectedAgentKinds: List<String> = emptyList(),
    /** 正在下载的历史附件 attachment_id（UI 显示「正在下载附件…」）。 */
    val historyAttachmentLoadingId: String? = null,
    /** 已下载、待 UI 展示的历史附件预览载荷（PDF 交给 PdfPreviewDialog，图片/文本走内置弹窗）。 */
    val historyAttachmentPreview: HistoryAttachmentPreview? = null,

    /** 实时 `ui_action` 反馈条（对齐 Apple `session.uiActionBanner`；回执后按 ok/error 自动消失）。 */
    val uiActionBanner: UiActionBanner? = null,
)

/** `ui_action` 反馈条快照：`action` 为动作名，`state` 取 running / ok / error；`webPath` 供「在 Web 标签打开」。 */
data class UiActionBanner(val action: String, val state: String, val detail: String = "", val webPath: String? = null)

/** Web 桥刷新结果（通过 SharedFlow 精确回传给对应 request id，成功和失败都不会挂死）。 */
data class WebRefreshResult(val id: String, val access: String?, val refresh: String?, val error: String?)

/** 单个会话（或本地草稿）的运行时视图：切会话只换投影，不抹掉在飞 run 的落点。 */
private data class SessionRuntimeView(
    var messages: List<CopilotMessage> = emptyList(),
    var approvals: List<PendingApproval> = emptyList(),
    var questions: List<PendingQuestion> = emptyList(),
    var contextUsage: ContextUsage? = null,
    var hasMoreHistory: Boolean = false,
    var loadingHistory: Boolean = false,
    var loadingMoreHistory: Boolean = false,
    var errorMessage: String? = null,
    var offline: Boolean = false,
    var compacting: Boolean = false,
    var lastEventId: Long = 0L,
    /** 本视图本地已知被重生成取代的服务端消息主键（历史合并双向剔除，缓存回放不复活旧回答）。 */
    val supersededIds: MutableSet<Int> = HashSet(),
)

/**
 * Android 端唯一业务 Store（进程级单例；不继承 ViewModel，避免 Activity 重建触发 onCleared 误杀协程）。
 *
 * 职责：
 * - 会话列表/选择/新建/重命名/删除/历史分页 + Room3 字段级加密缓存兜底
 * - 发送四件套：validate → 冻结 SendSnapshot → DraftBook.stage → 懒惰建会话(同步更新 key) → 上传附件 → SSE → 逐栏 done
 * - 审批/提问/评分/中止(含取消 OkHttp Call + 只读对账)
 * - 草稿按 AccountNamespace 隔离，退登全链路清理
 *
 * 并发与代次：
 * - [accountEpoch]：登录/换号/登出/401 失效都会递增；所有异步续体在写状态前校验，旧账号结果一律丢弃。
 * - 每会话运行时视图（[views]）按 `session:<id>` / `draft:<localId>` 存消息/待办/水位/游标；
 *   切会话只换当前视图投影，在飞 run 仍按自身视图落帧，切回可见。
 * - 草稿写盘走单写者 IO 队列（[QueuedDraftStorage]），主线程不执行 Keystore 加密 + fsync。
 */
class AppSessionStore internal constructor(
    private val auth: AuthManager,
    private val api: SessionApi,
    private val draftStorage: DraftStorage,
    private val sessionCache: SessionCacheRepository? = null,
    private val pendingIndex: PendingIndex = PendingIndex(),
    private val runRegistry: RunRegistry = RunRegistry(maxConcurrent = 1),
    private val onAccountBound: ((String) -> Unit)? = null,
    private val onCleanupPlatformState: (() -> Unit)? = null,
    private val settingsStore: SettingsStore? = null,
    private val onCleanupWebViewState: (() -> Unit)? = { WebViewPlatformState.clear() },
    mainDispatcher: CoroutineDispatcher = Dispatchers.Main.immediate,
    ioDispatcher: CoroutineDispatcher = Dispatchers.IO,
) {
    /** 公开构造（签名保持向后兼容，AppModule 调用不变）。 */
    constructor(
        auth: AuthManager,
        api: ApiClient,
        draftStorage: DraftStorage,
        sessionCache: SessionCacheRepository? = null,
        pendingIndex: PendingIndex = PendingIndex(),
        runRegistry: RunRegistry = RunRegistry(maxConcurrent = 1),
        onAccountBound: ((String) -> Unit)? = null,
        onCleanupPlatformState: (() -> Unit)? = null,
        settingsStore: SettingsStore? = null,
    ) : this(
        auth = auth,
        api = ApiClientGateway(api),
        draftStorage = draftStorage,
        sessionCache = sessionCache,
        pendingIndex = pendingIndex,
        runRegistry = runRegistry,
        onAccountBound = onAccountBound,
        onCleanupPlatformState = onCleanupPlatformState,
        settingsStore = settingsStore,
        mainDispatcher = Dispatchers.Main.immediate,
        ioDispatcher = Dispatchers.IO,
    )

    private val storeScope = CoroutineScope(SupervisorJob() + mainDispatcher)
    private val ioDispatcher = ioDispatcher
    private val runLock = Any()
    private val viewLock = Any()

    private val draftQueue = QueuedDraftStorage(draftStorage)

    private val _state = MutableStateFlow(BotUiState())
    val state: StateFlow<BotUiState> = _state.asStateFlow()

    private val _webRefreshEvents = MutableSharedFlow<WebRefreshResult>(extraBufferCapacity = 16)
    val webRefreshEvents: SharedFlow<WebRefreshResult> = _webRefreshEvents.asSharedFlow()

    /**
     * 一次性用户提示（snackbar 事件）。与 `state.statusNotice` 双写：旧 UI 继续走
     * `state.statusNotice + consumeNotice()`；新 UI 改为 `LaunchedEffect(Unit) { store.notices.collect { showSnackbar(it) } }`
     * 可避免 `consumeNotice()` 把 state 置空导致 snackbar 被自身取消（质量报告 Top #9 / 真机 F-11）。
     */
    private val _notices = MutableSharedFlow<String>(extraBufferCapacity = 16)
    val notices: SharedFlow<String> = _notices.asSharedFlow()

    @Volatile
    private var accountEpoch: Long = 0L

    /**
     * 本进程最近一次绑定过的账号命名空间（登出清零 state.accountId 后仍保留）。
     * R2-14：登出→立即登录另一账号时，logout 清理可能因 epoch 变化被跳过（D-02 设计），
     * 靠它识别「换号」并在 bindAccount 里补清 WebView 平台状态。
     */
    @Volatile
    private var lastBoundAccount: String? = null

    private var draftBook: DraftBook? = null
    private var currentRun: SessionRun? = null

    // 每会话视图与游标（受 viewLock 保护）。
    private val views = HashMap<String, SessionRuntimeView>()
    private var currentViewKey: String = "draft:init"
    private val lastEventIds = HashMap<String, Long>()
    private val statsNonce = HashMap<String, Long>()
    private val sentWireBodies = HashMap<String, String>()

    /** `SendSnapshot.id` → 本轮上传回执转成的附件引用（X4：重试时回填新用户气泡的可点胶囊）。 */
    private val sentAttachmentRefs = HashMap<String, List<MessageAttachmentRef>>()
    private val reconcileSeq = HashMap<String, Long>()

    // 运行登记（受 runLock 保护）。锁顺序约定：viewLock -> runLock；runLock 内不得再取 viewLock。
    private val activeRuns = LinkedHashSet<SessionRun>()
    private val runViews = IdentityHashMap<SessionRun, String>()
    private val runBooks = IdentityHashMap<SessionRun, DraftBook>()
    private val runEpochs = IdentityHashMap<SessionRun, Long>()
    private val runUserBubbles = IdentityHashMap<SessionRun, String>()
    private val finishedRuns: MutableSet<SessionRun> = Collections.newSetFromMap(IdentityHashMap())
    private val failedRunBubbles = HashMap<String, Set<String>>()

    /** 本轮已处理的 `ui_action` / `ui_snapshot_request` 去重（`action:<callId>` / `snapshot:<requestId>`，随 run 清理）。 */
    private val uiReceiptMarks = IdentityHashMap<SessionRun, MutableSet<String>>()

    /**
     * 待办快照拉取序号（后发起者胜）：`selectSession`/reconcile 的 `refreshPendingFor` 与 30s 轮询
     * `refreshGlobalPending` 可能乱序返回；旧请求晚到不得覆盖新快照（否则刚裁剪的已处理卡会短暂复活）。
     * 只在主线程协程里读写（storeScope 单线程），Atomic 仅作防御。
     */
    private val pendingFetchSeq = AtomicLong(0L)
    private val pendingAppliedSeq = AtomicLong(0L)

    @Volatile
    private var activeSseCall: Call? = null
    private var activeSendJob: Job? = null
    private val cancellingToolCallIds: MutableSet<String> =
        Collections.synchronizedSet(HashSet<String>())
    private var historyJob: Job? = null
    private val reconcileJobs = HashMap<String, Job>()
    private var cleanupJob: Job? = null

    // ── 登录 / 注册 / 会话恢复 ───────────────────────────────────────────

    suspend fun restoreSession(): Boolean {
        val epoch = accountEpoch
        cleanupJob?.join()
        return try {
            val user = auth.restoreSession() ?: return false
            if (epoch != accountEpoch) return false
            bindAccount(user)
            true
        } catch (_: ApiError.AccessVerificationRequired) {
            if (epoch == accountEpoch) _state.update { it.copy(needsAccessVerification = true) }
            false
        }
    }

    suspend fun login(username: String, password: String): String? {
        cleanupJob?.join()
        val epoch = accountEpoch
        return try {
            val user = auth.login(username, password)
            if (epoch != accountEpoch) return ErrorCopy.LOGIN_FAILED
            bindAccount(user)
            null
        } catch (e: ApiError.AccessVerificationRequired) {
            if (epoch == accountEpoch) _state.update { it.copy(needsAccessVerification = true) }
            ErrorCopy.forLogin(e)
        } catch (e: ApiError) {
            ErrorCopy.forLogin(e)
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            ErrorCopy.forLogin(e)
        }
    }

    suspend fun register(
        username: String,
        password: String,
        realName: String? = null,
        phone: String? = null,
    ): Result<RegisterResponse> {
        val epoch = accountEpoch
        return try {
            Result.success(auth.register(username, password, realName, phone))
        } catch (e: ApiError.AccessVerificationRequired) {
            if (epoch == accountEpoch) _state.update { it.copy(needsAccessVerification = true) }
            Result.failure(IllegalStateException(ErrorCopy.forSession(e), e))
        } catch (e: ApiError) {
            Result.failure(IllegalStateException(ErrorCopy.forSession(e), e))
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            Result.failure(e)
        }
    }

    fun requestAccessVerification() {
        _state.update { it.copy(needsAccessVerification = true) }
    }

    fun onAccessVerified() {
        synchronized(viewLock) {
            val epoch = accountEpoch
            val view = views.getOrPut(currentViewKey) { SessionRuntimeView() }
            if (view.errorMessage == ErrorCopy.ACCESS_VERIFICATION_REQUIRED) view.errorMessage = null
            _state.update {
                it.copy(
                    needsAccessVerification = false,
                    offline = false,
                    errorMessage = if (it.errorMessage ==
                        ErrorCopy.ACCESS_VERIFICATION_REQUIRED
                    ) {
                        null
                    } else {
                        it.errorMessage
                    },
                )
            }
            projectLocked(epoch)
        }
    }

    fun dismissAccessVerificationPrompt() {
        _state.update { it.copy(needsAccessVerification = false) }
    }

    /**
     * 绑定账号。换号（或首次绑定）会递增 [accountEpoch]、取消在飞任务、清空旧视图/审批/游标/缓存/待办墓碑，
     * 并在 IO 线程构造 DraftBook（不阻塞主线程）；同账号重复调用幂等（配置重建不重建草稿档案，D-35）。
     */
    private suspend fun bindAccount(user: LawyerUser) {
        cleanupJob?.join()
        val rawIdentity = user.id?.toString() ?: "u:${user.username}"
        val accountId = AccountNamespace.fromAccountId(rawIdentity).value
        val currentState = _state.value
        val existingBook = draftBook
        if (currentState.accountId == accountId && existingBook != null && currentState.user != null) {
            // 同账号幂等：只刷新用户信息，保留在飞 run / 草稿 / 视图。
            _state.update { it.copy(user = user, loggedOutByAuth = false, needsAccessVerification = false) }
            return
        }

        val myEpoch = synchronized(viewLock) { ++accountEpoch }
        val oldBook = existingBook
        val oldAccount = currentState.accountId
        val oldCall = activeSseCall
        val oldSendJob = activeSendJob
        val oldHistory = historyJob
        val oldReconciles = reconcileJobs.values.toList()
        activeSseCall = null
        activeSendJob = null
        historyJob = null
        reconcileJobs.clear()
        synchronizeAccountMutation(oldCall, oldSendJob, oldHistory, oldReconciles, oldBook)

        if (oldBook != null && oldAccount != accountId) {
            withContext(ioDispatcher) { runCatching { oldBook.invalidate() } }
        }
        val book = withContext(ioDispatcher) { DraftBook(accountId, draftQueue) }
        if (myEpoch != accountEpoch) {
            withContext(ioDispatcher) { runCatching { book.invalidate() } }
            return
        }

        synchronized(viewLock) {
            if (myEpoch != accountEpoch) return
            views.clear()
            lastEventIds.clear()
            statsNonce.clear()
            sentWireBodies.clear()
            sentAttachmentRefs.clear()
            currentViewKey = viewKeyForDraft(book.currentKey)
            views[currentViewKey] = SessionRuntimeView()
        }
        synchronized(runLock) {
            failedRunBubbles.clear()
            finishedRuns.clear()
        }
        draftBook = book
        onAccountBound?.invoke(accountId)
        val next = BotUiState(
            user = user,
            accountId = accountId,
            draft = book.current,
            scope = SessionScope.chat,
            loggedOutByAuth = false,
            needsAccessVerification = false,
            tokenVersion = currentState.tokenVersion + 1,
        )
        _state.value = next
        // 账号级缓存清理（C-01）：Room 缓存表已按 account_id 命名空间隔离（PR #801）。
        // - 换号：只清旧账号自己的命名空间（不用 clearAll，多账号同机时不动新账号/其它账号的缓存）；
        // - 无论首次绑定还是换号：顺手清掉保留命名空间 __legacy__（v3→v4 迁移旧行，任何真实账号都读不到，
        //   但留在磁盘上没有意义）。
        // 同账号幂等路径已在函数开头提前返回，同账号 refresh / Web tokenUpdate 不会走到这里，不会误清缓存。
        val previousBoundAccount = lastBoundAccount
        val victimAccount = oldAccount?.takeIf { it != accountId }
        val isAccountSwitch = !previousBoundAccount.isNullOrBlank() && previousBoundAccount != accountId
        lastBoundAccount = accountId
        storeScope.launch {
            withContext(ioDispatcher) {
                runCatching { sessionCache?.clearAccount(LEGACY_CACHE_ACCOUNT_ID) }.let { _ -> }
                if (!victimAccount.isNullOrBlank()) {
                    runCatching { sessionCache?.clearAccount(victimAccount) }.let { _ -> }
                }
            }
            // R2-14：旧全局 L4 置顶/归档键属于整机元数据，首次绑定/换号一并清掉；
            // 按账号存储的偏好（SettingsStore.sessionOrganizationFlow(accountId)）不动其它账号。
            runCatching { withContext(ioDispatcher) { settingsStore?.purgeLegacySessionOrganization() } }
            // R2-14：换号（accountId 变化）必须清 WebView Cookie / WebStorage，避免旧 Web 会话
            // cookie 留在 WebView；首次绑定（oldAccount 为空）没有旧账号可泄漏，不清理。
            // 同账号幂等路径已在函数开头提前返回，refresh / Web tokenUpdate 不会走到这里。
            // CookieManager 回调依赖调用线程 Looper，必须在主线程（storeScope 的 mainDispatcher）调用。
            if (isAccountSwitch && myEpoch == accountEpoch) {
                runCatching { onCleanupWebViewState?.invoke() }
            }
        }
    }

    /** 换号/登出时同步取消在飞任务并清空运行登记（状态重置由调用方完成）。 */
    private fun synchronizeAccountMutation(
        oldCall: Call?,
        oldSendJob: Job?,
        oldHistory: Job?,
        oldReconciles: List<Job>,
        oldBook: DraftBook?,
    ) {
        oldCall?.cancel()
        oldSendJob?.cancel()
        oldHistory?.cancel()
        oldReconciles.forEach { it.cancel() }
        pendingIndex.clear()
        synchronized(runLock) {
            runRegistry.clear()
            currentRun = null
            activeRuns.clear()
            runViews.clear()
            runBooks.clear()
            runEpochs.clear()
            runUserBubbles.clear()
            failedRunBubbles.clear()
            finishedRuns.clear()
            uiReceiptMarks.clear()
        }
        // 旧 DraftBook 的 invalidate/wipe 由调用方在 IO 线程执行。
        oldBook?.let { }
    }

    /**
     * 退登（可等待；返回清理 Job）。调用时同步切换 epoch 并清空界面状态，
     * 清理步骤使用调用时的局部引用，绝不触碰随后新登录账号的 DraftBook/state/Cookie/推送/队列。
     */
    fun logout(): Job = beginLogout(expired = false)

    private fun handleAuthExpired(epoch: Long, selfJob: Job? = null) {
        if (epoch != accountEpoch) return
        if (_state.value.loggedOutByAuth) return
        beginLogout(expired = true, selfJob = selfJob)
    }

    private fun beginLogout(expired: Boolean, selfJob: Job? = null): Job {
        val oldBook: DraftBook?
        val oldAccount: String?
        val myEpoch: Long
        val oldCall: Call?
        val oldHistory: Job?
        val oldReconciles: List<Job>
        synchronized(viewLock) {
            myEpoch = ++accountEpoch
            oldBook = draftBook
            draftBook = null
            oldAccount = _state.value.accountId
            oldCall = activeSseCall
            activeSseCall = null
            oldHistory = historyJob
            historyJob = null
            oldReconciles = reconcileJobs.values.toList()
            reconcileJobs.clear()
            views.clear()
            lastEventIds.clear()
            statsNonce.clear()
            sentWireBodies.clear()
            sentAttachmentRefs.clear()
            currentViewKey = "draft:init"
            val tokenVersion = _state.value.tokenVersion + 1
            _state.value = BotUiState(
                loggedOutByAuth = expired,
                errorMessage = if (expired) ErrorCopy.LOGIN_EXPIRED else null,
                tokenVersion = tokenVersion,
            )
        }
        val sendJob = activeSendJob
        activeSendJob = null
        if (sendJob != null && sendJob !== selfJob) sendJob.cancel()
        synchronizeAccountMutation(oldCall, null, oldHistory, oldReconciles, oldBook)

        val previous = cleanupJob
        val job = storeScope.launch(start = CoroutineStart.LAZY) {
            previous?.join()
            try {
                withContext(ioDispatcher) { runCatching { auth.logout() } }
            } finally {
                withContext(ioDispatcher) {
                    runCatching { oldBook?.invalidate() }
                    runCatching { draftQueue.flushNow() }.let { _ -> }
                    if (!oldAccount.isNullOrBlank()) {
                        runCatching { draftQueue.wipeNow(oldAccount) }.let { _ -> }
                    }
                    runCatching { sessionCache?.clearAll() }
                }
                if (myEpoch == accountEpoch) {
                    runCatching { onCleanupPlatformState?.invoke() }.let { _ -> }
                }
            }
        }
        cleanupJob = job
        job.start()
        return job
    }

    // ── 会话列表 / 选择 / CRUD / 缓存 ───────────────────────────────────

    fun refreshSessions() {
        val epoch = accountEpoch
        storeScope.launch {
            if (epoch != accountEpoch) return@launch
            _state.update { if (epoch != accountEpoch) it else it.copy(loading = true) }
            // 冷启动先读加密缓存秒开（仅在当前列表为空时）；必须带当前 accountId 命名空间，
            // 未绑定账号（accountId 为空）时不读也不写缓存，绝不跨账号（C-01）。
            val cacheAccount = _state.value.accountId?.takeIf { it.isNotBlank() }
            if (_state.value.sessions.isEmpty() && sessionCache != null && cacheAccount != null) {
                val cached = withContext(ioDispatcher) {
                    runCatching { sessionCache.loadSessions(cacheAccount) }.getOrNull()
                }
                if (epoch != accountEpoch) return@launch
                if (!cached.isNullOrEmpty()) {
                    _state.update { s -> if (s.sessions.isEmpty()) s.copy(sessions = cached) else s }
                }
            }
            try {
                val sessions = withContext(ioDispatcher) { api.listSessions() }
                if (epoch != accountEpoch) return@launch
                if (cacheAccount != null) {
                    withContext(ioDispatcher) { runCatching { sessionCache?.saveSessions(cacheAccount, sessions) } }
                }
                if (epoch != accountEpoch) return@launch
                synchronized(viewLock) {
                    if (epoch != accountEpoch) return@launch
                    views.values.forEach { it.offline = false }
                    _state.update {
                        it.copy(sessions = sessions, sessionsLoaded = true, loading = false, offline = false)
                    }
                    projectLocked(epoch)
                }
                restoreBootstrapSelection(sessions, epoch)
            } catch (_: ApiError.Unauthorized) {
                handleAuthExpired(epoch)
            } catch (_: ApiError.AccessVerificationRequired) {
                if (epoch == accountEpoch) {
                    synchronized(viewLock) {
                        views.getOrPut(currentViewKey) { SessionRuntimeView() }.errorMessage =
                            ErrorCopy.ACCESS_VERIFICATION_REQUIRED
                        projectLocked(epoch)
                    }
                    _state.update {
                        it.copy(
                            loading = false,
                            sessionsLoaded = true,
                            needsAccessVerification = true,
                            errorMessage = ErrorCopy.ACCESS_VERIFICATION_REQUIRED,
                        )
                    }
                }
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                if (epoch == accountEpoch) {
                    synchronized(viewLock) {
                        views.getOrPut(currentViewKey) { SessionRuntimeView() }.offline = true
                        _state.update { it.copy(loading = false, sessionsLoaded = true, offline = true) }
                        projectLocked(epoch)
                    }
                }
            }
        }
    }

    /**
     * 冷启动恢复上次草稿/会话（对齐 Apple `AppModel.bootstrap`）：
     * 仅在用户还没动过编辑区（仍为空、无 currentSessionId、无消息）时做一次；
     * 决策纯函数在 [BootstrapSelection]（:core 单测覆盖）。
     */
    private fun restoreBootstrapSelection(sessions: List<AgentSession>, epoch: Long) {
        if (epoch != accountEpoch) return
        val book = draftBook ?: return
        val state = _state.value
        if (state.currentSessionId != null || state.messages.isNotEmpty()) return
        val current = state.draft ?: return
        if (!current.isEmpty || current.revision != 0L) return
        val choice = BootstrapSelection.choose(
            lastKey = book.lastKey,
            localDraftKeys = book.localDrafts.map { it.key }.toSet(),
            sessionIds = sessions.map { it.sessionId },
        )
        when (choice) {
            is BootstrapSelection.Choice.Session -> selectSession(choice.sessionId)

            is BootstrapSelection.Choice.LocalDraft -> {
                if (choice.key == book.currentKey) return
                val kind = choice.key.kind ?: SessionScope.Kind.Chat
                val scope = when (kind) {
                    SessionScope.Kind.Chat -> SessionScope.chat

                    SessionScope.Kind.Case, SessionScope.Kind.Contract -> {
                        val prefix = if (kind == SessionScope.Kind.Case) "case:" else "contract:"
                        val option = _state.value.scopeOptions.firstOrNull { it.id == "$prefix${choice.key.refId}" }
                        SessionScope(kind, choice.key.refId, option?.name.orEmpty())
                    }
                }
                book.select(choice.key, scope)
                synchronized(viewLock) {
                    if (epoch != accountEpoch) return
                    currentViewKey = viewKeyForDraft(book.currentKey)
                    views.getOrPut(currentViewKey) { SessionRuntimeView() }
                    _state.update {
                        it.copy(
                            currentSessionId = null,
                            scope = scope,
                            draft = book.current,
                            recoverableSends = book.recoverable,
                        )
                    }
                    projectLocked(epoch)
                }
            }

            BootstrapSelection.Choice.None -> Unit
        }
    }

    fun loadScopeOptions() {
        val epoch = accountEpoch
        storeScope.launch {
            try {
                val options = withContext(ioDispatcher) { api.fetchScopeOptions() }
                if (epoch != accountEpoch) return@launch
                _state.update { it.copy(scopeOptions = options) }
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
            }
        }
    }

    fun selectSession(sessionId: String) {
        val book = draftBook ?: return
        val epoch = accountEpoch
        val session = _state.value.sessions.firstOrNull { it.sessionId == sessionId }
        val scope =
            SessionScope.fromOrigin(session?.origin, session?.caseId, session?.contractId, session?.scopeName)
                ?: SessionScope.chat
        // D-16：会话级后端/模型回填——旧会话记住的 agent_kind / llm_model 同步到当前选择，
        // 否则向历史会话发消息会带着 loadBackends 默认（另一后端/模型）静默切后端。
        // 若会话不属于当前列表或字段为空，保留现有选择。
        if (session != null) syncSelectionFromSession(session)
        historyJob?.cancel()
        historyJob = null
        book.select(DraftKey.session(bookAccount(), sessionId, scope), scope)
        val viewKey = viewKeyForSession(sessionId)
        synchronized(viewLock) {
            if (epoch != accountEpoch) return
            currentViewKey = viewKey
            val view = views.getOrPut(viewKey) { SessionRuntimeView() }
            // D-12：切会话重置上下文水位与压缩/翻页状态，避免显示上一会话的百分比；运行时消息/待办保留。
            view.contextUsage = null
            view.compacting = false
            view.loadingMoreHistory = false
            view.loadingHistory = true
            view.errorMessage = null
            view.lastEventId = maxOf(view.lastEventId, lastEventIds[sessionId] ?: 0L)
            val streaming = isStreamingViewLocked(viewKey)
            val next = _state.value.copy(
                currentSessionId = sessionId,
                scope = scope,
                messages = view.messages,
                approvals = view.approvals,
                questions = view.questions,
                loadingHistory = true,
                hasMoreHistory = view.hasMoreHistory,
                loadingMoreHistory = false,
                errorMessage = null,
                contextUsage = null,
                isCompacting = false,
                offline = view.offline,
                lastEventId = view.lastEventId,
                draft = book.current,
                recoverableSends = book.recoverable,
                pendingTab = "bot",
                streaming = streaming,
                // 专业 Bot：切到已绑 Bot 的会话回填收件人槽，裸会话（空串/null）清空（对齐 Apple syncSelectedBot）。
                selectedBotId = session?.botId?.trim()?.takeIf { it.isNotEmpty() },
                // L2：queuedSteers 是会话级运行态，切会话清空（对齐 Apple session.queuedSteers）。
                queuedSteers = emptyList(),
                isSteering = false,
                uiActionBanner = null,
                // N-R4-06：selectedAgentKinds 是跨会话保留的用户选择（对齐 Apple selectedAgents
                // 只在 invalidate/登出清）。切会话不再清空；只在用户显式单选某个后端时退出合议。
            )
            _state.update { appDebugBridge.preserveDebugMocks(it, next) }
        }
        startLoadHistory(sessionId, viewKey, epoch)
    }

    /**
     * 把会话自身记录的 `agent_kind` / `llm_model` 同步到 `selectedBackend/selectedModel`（D-16）。
     * - 只回填非空字段；会话没有模型（未对话过）时保留当前模型。
     * - 后端切换时按新后端的 `thinkingLevels` 白名单清理非法档位（与 Apple 同口径）。
     */
    private fun syncSelectionFromSession(session: AgentSession) {
        // 合议进行中不回填会话单栏引擎：否则 selectedBackend 会被会话 agent_kind 改写成第二套口径，
        // 与 selectedAgentKinds[0]（主栏）冲突（N-R4-06）。退出合议由用户单选 / 清除按钮触发。
        if (_state.value.selectedAgentKinds.isNotEmpty()) return
        val sessionKind = session.agentKind.trim().takeIf { it.isNotEmpty() }
        val sessionModel = session.llmModel.trim().takeIf { it.isNotEmpty() }
        if (sessionKind == null && sessionModel == null) return
        _state.update { st ->
            val nextBackend = sessionKind ?: st.selectedBackend
            val backendChanged = nextBackend != st.selectedBackend
            val backendOption = st.backends.firstOrNull { it.kind == nextBackend }
            val levels = backendOption?.thinkingLevels.orEmpty()
            val nextThinking = when {
                levels.isEmpty() -> st.selectedThinkingLevel
                st.selectedThinkingLevel.isEmpty() -> st.selectedThinkingLevel
                levels.contains(st.selectedThinkingLevel) -> st.selectedThinkingLevel
                else -> ""
            }
            val nextModel = sessionModel ?: if (backendChanged) backendOption?.defaultModel else st.selectedModel
            st.copy(
                selectedBackend = nextBackend,
                selectedModel = nextModel,
                selectedThinkingLevel = nextThinking,
            )
        }
    }

    private fun startLoadHistory(sessionId: String, viewKey: String, epoch: Long) {
        historyJob?.cancel()
        val cacheAccount = _state.value.accountId?.takeIf { it.isNotBlank() }
        val job = storeScope.launch(start = CoroutineStart.LAZY) {
            try {
                if (sessionCache != null && cacheAccount != null) {
                    val cachedRows = withContext(ioDispatcher) {
                        runCatching { sessionCache.loadHistory(cacheAccount, sessionId) }.getOrNull()
                    }
                    if (epoch == accountEpoch && !cachedRows.isNullOrEmpty()) {
                        synchronized(viewLock) {
                            if (epoch != accountEpoch) return@launch
                            val view = views.getOrPut(viewKey) { SessionRuntimeView() }
                            // D-07/D-20：缓存路径同样走 Reconciler 合并（过滤 superseded、保留本地气泡）。
                            view.messages =
                                TranscriptReconciler.merge(view.messages, cachedRows, superseded = view.supersededIds)
                            if (viewKey == currentViewKey) projectLocked(epoch, preserveMocks = true)
                        }
                    }
                }
                val rows = withContext(ioDispatcher) { api.fetchHistory(sessionId, HISTORY_PAGE_SIZE) }
                if (epoch != accountEpoch) return@launch
                if (cacheAccount != null) {
                    withContext(ioDispatcher) {
                        runCatching { sessionCache?.saveHistory(cacheAccount, sessionId, rows) }
                    }
                }
                if (epoch != accountEpoch) return@launch
                synchronized(viewLock) {
                    if (epoch != accountEpoch) return@launch
                    val view = views.getOrPut(viewKey) { SessionRuntimeView() }
                    view.messages = TranscriptReconciler.merge(view.messages, rows, superseded = view.supersededIds)
                    view.loadingHistory = false
                    view.hasMoreHistory = rows.size >= HISTORY_PAGE_SIZE
                    // 只清与历史加载相关的离线标记，不吞掉并行操作（审批/发送）产生的错误提示。
                    view.offline = false
                    if (viewKey == currentViewKey) {
                        _state.update { it.copy(offline = false) }
                        projectLocked(epoch, preserveMocks = true)
                    }
                }
                if (epoch == accountEpoch && viewKey == currentViewKey) {
                    refreshPending()
                    refreshStats()
                }
            } catch (e: ApiError.Unauthorized) {
                handleAuthExpired(epoch)
            } catch (e: ApiError.AccessVerificationRequired) {
                if (epoch == accountEpoch) {
                    synchronized(viewLock) {
                        val view = views.getOrPut(viewKey) { SessionRuntimeView() }
                        view.loadingHistory = false
                        view.errorMessage = ErrorCopy.ACCESS_VERIFICATION_REQUIRED
                        projectLocked(epoch)
                    }
                    _state.update { it.copy(needsAccessVerification = true) }
                }
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                if (epoch == accountEpoch) {
                    synchronized(viewLock) {
                        val view = views.getOrPut(viewKey) { SessionRuntimeView() }
                        view.loadingHistory = false
                        view.offline = true
                        if (viewKey == currentViewKey) {
                            _state.update { it.copy(offline = true) }
                            projectLocked(epoch)
                        }
                    }
                }
            }
        }
        historyJob = job
        job.start()
    }

    fun loadMoreHistory() {
        val current = _state.value
        val sessionId = current.currentSessionId ?: return
        val viewKey = currentViewKey
        if (!current.hasMoreHistory || current.loadingMoreHistory) return
        val oldestServerId = current.messages.firstOrNull { it.serverId != null }?.serverId ?: return
        val epoch = accountEpoch
        val cacheAccount = current.accountId?.takeIf { it.isNotBlank() }
        storeScope.launch {
            synchronized(viewLock) {
                if (epoch != accountEpoch || currentViewKey != viewKey) return@launch
                views.getOrPut(viewKey) { SessionRuntimeView() }.loadingMoreHistory = true
                projectLocked(epoch)
            }
            try {
                val olderRows = withContext(ioDispatcher) {
                    api.fetchHistory(sessionId, HISTORY_PAGE_SIZE, oldestServerId)
                }
                if (epoch != accountEpoch) return@launch
                if (cacheAccount != null) {
                    withContext(ioDispatcher) {
                        runCatching { sessionCache?.saveHistory(cacheAccount, sessionId, olderRows) }
                    }
                }
                if (epoch != accountEpoch) return@launch
                synchronized(viewLock) {
                    if (epoch != accountEpoch) return@launch
                    val view = views.getOrPut(viewKey) { SessionRuntimeView() }
                    view.messages =
                        TranscriptReconciler.merge(
                            view.messages,
                            olderRows,
                            superseded = view.supersededIds,
                            older = true,
                        )
                    view.hasMoreHistory = olderRows.size >= HISTORY_PAGE_SIZE
                    view.loadingMoreHistory = false
                    if (viewKey == currentViewKey) projectLocked(epoch)
                }
            } catch (e: ApiError.Unauthorized) {
                handleAuthExpired(epoch)
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                if (epoch == accountEpoch) {
                    synchronized(viewLock) {
                        val view = views.getOrPut(viewKey) { SessionRuntimeView() }
                        view.loadingMoreHistory = false
                        if (viewKey == currentViewKey) projectLocked(epoch)
                    }
                }
            }
        }
    }

    /**
     * 开一份新本地草稿。默认清空专业 Bot 收件人槽（显式「新对话」不继承上次选的 Bot）；
     * `keepBotSelection = true` 仅供分享入站等「接着用当前选好的 Bot 处理这段文字」场景。
     */
    fun newLocalDraft(scope: SessionScope = SessionScope.chat, keepBotSelection: Boolean = false) {
        val book = draftBook ?: return
        val epoch = accountEpoch
        val key = DraftKey.local(bookAccount(), scope, UUID.randomUUID().toString())
        book.select(key, scope)
        synchronized(viewLock) {
            if (epoch != accountEpoch) return
            currentViewKey = viewKeyForDraft(book.currentKey)
            views.getOrPut(currentViewKey) { SessionRuntimeView() }
            val next = _state.value.copy(
                currentSessionId = null,
                scope = scope,
                messages = emptyList(),
                loadingHistory = false,
                hasMoreHistory = false,
                loadingMoreHistory = false,
                approvals = emptyList(),
                questions = emptyList(),
                contextUsage = null,
                isCompacting = false,
                errorMessage = null,
                draft = book.current,
                recoverableSends = book.recoverable,
                pendingTab = "bot",
                lastEventId = 0,
                streaming = isStreamingViewLocked(currentViewKey),
                offline = false,
                queuedSteers = emptyList(),
                isSteering = false,
                uiActionBanner = null,
                // 新对话从「不指定专业 Bot」起步（对齐 Apple startDraft 清收件人槽；selectBot 会在此后重新写回）。
                // 分享入站 keepBotSelection=true：保留用户刚选/最近会话绑定的 Bot（R23-N1）。
                selectedBotId = if (keepBotSelection) _state.value.selectedBotId else null,
                // N-R4-06：「新对话」保留当前合议选择（同 Apple selectedAgents 不因新会话被清）。
            )
            _state.update { next }
        }
    }

    fun renameSession(sessionId: String, title: String) {
        val cleaned = title.trim()
        if (cleaned.isEmpty()) return
        val epoch = accountEpoch
        storeScope.launch {
            try {
                withContext(ioDispatcher) { api.renameSession(sessionId, cleaned) }
                if (epoch != accountEpoch) return@launch
                _state.update { s ->
                    s.copy(
                        sessions = s.sessions.map {
                            // D-24：只更新标题，保留 scopeName/task 等本地已 hydrate 字段。
                            if (it.sessionId == sessionId) it.copy(title = cleaned) else it
                        },
                    )
                }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                if (epoch == accountEpoch) setViewError(currentViewKey, epoch, friendlyError(e))
            }
        }
    }

    fun deleteSession(sessionId: String) {
        val epoch = accountEpoch
        val activeRun = synchronized(runLock) {
            runRegistry.hasActiveRun(sessionId) || currentRun?.sessionId == sessionId
        }
        if (activeRun) {
            setViewError(currentViewKey, epoch, "该会话正在回答中，请先停止后再删除")
            return
        }
        val taskState = _state.value.sessions.firstOrNull { it.sessionId == sessionId }?.taskState?.lowercase()
        if (taskState == "running" || taskState == "queued" || taskState == "pending") {
            setViewError(currentViewKey, epoch, "该会话有后台任务正在运行，请先等待任务结束")
            return
        }
        storeScope.launch {
            try {
                withContext(ioDispatcher) { api.deleteSession(sessionId) }
                if (epoch != accountEpoch) return@launch
                historyJob?.cancel()
                historyJob = null
                val cacheAccount = _state.value.accountId?.takeIf { it.isNotBlank() }
                if (cacheAccount != null) {
                    withContext(ioDispatcher) {
                        runCatching { sessionCache?.deleteSession(cacheAccount, sessionId) }.let { _ -> }
                    }
                }
                val book = draftBook
                synchronized(viewLock) {
                    if (epoch != accountEpoch) return@launch
                    val wasCurrent = _state.value.currentSessionId == sessionId
                    views.remove(viewKeyForSession(sessionId))
                    lastEventIds.remove(sessionId)
                    statsNonce.remove(sessionId)
                    reconcileSeq.remove(sessionId)
                    reconcileJobs.remove(sessionId)?.cancel()
                    synchronized(runLock) {
                        sentWireBodies.keys.retainAll { key ->
                            book?.outbox?.any { it.id == key } == true
                        }
                        sentAttachmentRefs.keys.retainAll { key ->
                            book?.outbox?.any { it.id == key } == true
                        }
                    }
                    book?.discardSession(sessionId)
                    val next = if (wasCurrent) {
                        currentViewKey = book?.let { viewKeyForDraft(it.currentKey) } ?: "draft:init"
                        views.getOrPut(currentViewKey) { SessionRuntimeView() }.let { _ -> }
                        _state.value.copy(
                            sessions = _state.value.sessions.filterNot { it.sessionId == sessionId },
                            currentSessionId = null,
                            scope = SessionScope.chat,
                            messages = emptyList(),
                            approvals = emptyList(),
                            questions = emptyList(),
                            contextUsage = null,
                            loadingHistory = false,
                            hasMoreHistory = false,
                            loadingMoreHistory = false,
                            isCompacting = false,
                            errorMessage = null,
                            lastEventId = 0,
                            draft = book?.current,
                            recoverableSends = book?.recoverable.orEmpty(),
                            streaming = false,
                            queuedSteers = emptyList(),
                            isSteering = false,
                            // 删除当前会话后回到新的本地稿：收件人槽清回 nil（对齐 Apple）。
                            selectedBotId = null,
                        )
                    } else {
                        _state.value.copy(
                            sessions = _state.value.sessions.filterNot { it.sessionId == sessionId },
                            draft = book?.current ?: _state.value.draft,
                            recoverableSends = book?.recoverable.orEmpty(),
                        )
                    }
                    _state.value = next
                }
            } catch (e: ApiError.Unauthorized) {
                handleAuthExpired(epoch)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                if (epoch == accountEpoch) setViewError(currentViewKey, epoch, friendlyError(e))
            }
        }
    }

    // ── 输入与发送 ─────────────────────────────────────────────────────

    fun editDraft(transform: (ComposerDraft) -> ComposerDraft) {
        val book = draftBook ?: return
        val epoch = accountEpoch
        val owner = book.owner
        if (book.edit(owner, transform)) {
            synchronized(viewLock) {
                if (epoch == accountEpoch) syncDraftStateLocked(epoch, book)
            }
        }
    }

    fun attachFile(attachment: OutgoingAttachment) {
        val book = draftBook ?: return
        val epoch = accountEpoch
        if (book.attach(book.owner, attachment)) {
            synchronized(viewLock) {
                if (epoch == accountEpoch) syncDraftStateLocked(epoch, book)
            }
        }
    }

    fun removeAttachment(attachmentId: String) {
        editDraft { draft ->
            draft.copy(attachments = draft.attachments.filterNot { it.id == attachmentId })
        }
    }

    /**
     * 触发发送四件套。仅当校验通过并进入 outbox 后返回 `true`（调用方据此决定是否清空输入栏，
     * 校验失败必须返回 `false` 保留原稿）。
     */
    fun send(): Boolean {
        val book = draftBook ?: return false
        val state = _state.value
        val epoch = accountEpoch
        if (state.streaming) return false
        if (epoch != accountEpoch || draftBook !== book) return false
        if (synchronized(runLock) { activeRuns.isNotEmpty() || currentRun != null }) {
            setViewError(currentViewKey, epoch, "当前有其他会话正在回答，请先等待或停止")
            return false
        }
        val scope = state.scope
        val draft = book.current
        try {
            OutgoingBuilder.validate(draft, SendMode.Message, scope)
        } catch (e: IllegalArgumentException) {
            setViewError(currentViewKey, epoch, e.message ?: "请输入消息")
            return false
        } catch (e: OutgoingBuilder.ValidationException) {
            setViewError(currentViewKey, epoch, e.message)
            return false
        }

        val session = state.sessions.firstOrNull { it.sessionId == state.currentSessionId }
        var agents: List<AgentSpec> = state.selectedAgents()
        if (agents.isEmpty()) {
            // 兜底：后端未加载时按会话自身 agentKind 构造单栏，避免 server 帧 agent 不匹配被全部拒绝。
            agents = listOf(AgentSpec(session?.agentKind?.takeIf { it.isNotEmpty() } ?: "pi"))
        }
        val snapshot = OutgoingBuilder.snapshot(draft, scope, agents, SendMode.Message)
        val viewKey = currentViewKey
        val userBubbleId = UUID.randomUUID().toString()
        val bubbleId = UUID.randomUUID().toString()
        val run = SessionRun(
            id = UUID.randomUUID().toString(),
            agents = agents,
            multi = agents.size > 1,
        )
        run.phase = RunPhase.Creating
        run.sessionId = state.currentSessionId
        run.snapshot = snapshot
        val laneBubbles = buildAssistantBubbles(run, agents, bubbleId, snapshot.id, state.selectedBackend)
        val userBubble = Transcript.userBubble(userBubbleId, OutgoingBuilder.base(snapshot)).copy(
            localTurn = run.id,
            sendSnapshotId = snapshot.id,
        )

        book.stage(snapshot)
        synchronized(runLock) {
            registerRunLocked(run, viewKey, book, epoch)
            runUserBubbles[run] = userBubbleId
            activeRuns.add(run)
            currentRun = run
        }
        synchronized(viewLock) {
            if (epoch != accountEpoch) return false
            val view = views.getOrPut(viewKey) { SessionRuntimeView() }
            view.messages = view.messages + userBubble + laneBubbles
            view.errorMessage = null
            syncDraftStateLocked(epoch, book)
            projectLocked(epoch)
        }
        val preboundSession = state.currentSessionId
        // 专业 Bot：首轮建会话的 `bot_id` 在发送那一刻冻结（在途改槽/开新稿不能污染本轮）。
        frozenCreationBotId = if (preboundSession == null) normalizeBotId(state.selectedBotId) else null
        val job = storeScope.launch(start = CoroutineStart.LAZY) {
            executeSend(book, snapshot, run, bubbleId, preboundSession, viewKey, prebuiltBody = null)
        }
        activeSendJob = job
        job.start()
        return true
    }

    /**
     * 按本轮 agent 清单生成助手占位气泡并登记 `run.bubbles[lane]`（多专家合议 L1）：
     * 单栏 lane=""（沿用旧口径），多栏按 kind 各建一条（首栏复用传入的 [primaryBubbleId]）。
     */
    private fun buildAssistantBubbles(
        run: SessionRun,
        agents: List<AgentSpec>,
        primaryBubbleId: String,
        snapshotId: String?,
        fallbackKind: String?,
    ): List<CopilotMessage> = agents.mapIndexed { index, spec ->
        val id = if (index == 0) primaryBubbleId else UUID.randomUUID().toString()
        val lane = if (run.multi) spec.kind else ""
        synchronized(runLock) { run.bubbles[lane] = id }
        CopilotMessage(
            id = id,
            role = ChatRole.Assistant,
            streaming = true,
            agentKind = spec.kind.ifEmpty { fallbackKind ?: "pi" },
            localTurn = run.id,
            sendSnapshotId = snapshotId,
        )
    }

    // ── 重生成 / 续写（N1，`POST /agent/sessions/{id}/regenerate`） ─────────

    /**
     * 重生成 / 续写一条已落库的消息（N1）：
     * - 不发新用户消息、不新建会话、不占 outbox（`DraftBook` 不参与）；
     * - 旧助手气泡本地先标 `superseded=true` 弱化/隐藏，确认成功后从转录移除并记入
     *   `view.supersededIds`（历史合并双向剔除，刷新不复活）；
     * - 失败/未确认 → 恢复旧回答可见（服务端已回滚 superseded），移除空占位，错误走同一错误提示；
     * - 流式中/其他会话运行中/目标未落库 → 明确提示并返回 false。
     */
    fun regenerate(fromMessageId: Int, mode: RegenerateMode = RegenerateMode.Regenerate): Boolean {
        val book = draftBook ?: return false
        val state = _state.value
        val epoch = accountEpoch
        val sessionId = state.currentSessionId ?: run {
            setViewError(currentViewKey, epoch, "请先选择会话再重新生成")
            return false
        }
        if (state.streaming || synchronized(runLock) { activeRuns.isNotEmpty() || currentRun != null }) {
            setViewError(currentViewKey, epoch, "回答生成中，请稍后重试")
            return false
        }
        if (fromMessageId <= 0) {
            setViewError(currentViewKey, epoch, "这条消息还没落库，暂时不能重生成")
            return false
        }
        val viewKey = currentViewKey
        val target: CopilotMessage
        val oldBubble: CopilotMessage
        synchronized(viewLock) {
            if (epoch != accountEpoch) return false
            val view = views.getOrPut(viewKey) { SessionRuntimeView() }
            val messages = view.messages
            val index = messages.indexOfLast { it.serverId == fromMessageId }
            if (index < 0) {
                setViewError(viewKey, epoch, "这条消息还没落库，暂时不能重生成")
                return false
            }
            target = messages[index]
            if (target.role != ChatRole.Assistant && target.role != ChatRole.User) {
                setViewError(viewKey, epoch, "只能对提问或回答重新生成")
                return false
            }
            if (target.streaming) {
                setViewError(viewKey, epoch, "回答生成中，请稍后重试")
                return false
            }
            if (target.role == ChatRole.Assistant && target.superseded) {
                setViewError(viewKey, epoch, "这条回答已被重新生成取代")
                return false
            }
            if (mode == RegenerateMode.Continue) {
                if (target.role != ChatRole.Assistant || target.content.isBlank()) {
                    setViewError(viewKey, epoch, "续写需要一条已有正文的回答")
                    return false
                }
                if (target.serverId == null) {
                    setViewError(viewKey, epoch, "这条回答还没落库，暂时不能继续写")
                    return false
                }
            }
            val old = if (target.role == ChatRole.Assistant) {
                target
            } else {
                // 提问行：同一轮的助手回答 = 紧随其后的第一条已落库助手气泡
                messages.drop(index + 1).firstOrNull { it.role == ChatRole.Assistant && it.serverId != null }
                    ?: run {
                        setViewError(viewKey, epoch, "找不到这条提问对应的回答，无法重新生成")
                        return false
                    }
            }
            oldBubble = old
        }
        val lane = oldBubble.agentKind?.takeIf { it.isNotEmpty() }
            ?: target.agentKind?.takeIf { it.isNotEmpty() }
        val runAgentKind = lane ?: state.selectedBackend?.takeIf { it.isNotEmpty() } ?: "pi"
        val agents = listOf(AgentSpec(kind = runAgentKind))
        val bubbleId = UUID.randomUUID().toString()
        val run = SessionRun(
            id = UUID.randomUUID().toString(),
            agents = agents,
            multi = false,
        ).apply {
            phase = RunPhase.Submitting
            this.sessionId = sessionId
            submitted = true
            regenerateFromId = fromMessageId
            regenerateMode = mode
            regenerateOldBubbleId = oldBubble.id
            acceptAnyAgentLane = lane == null
            bubbles[""] = bubbleId
        }
        synchronized(runLock) {
            registerRunLocked(run, viewKey, book, epoch)
            activeRuns.add(run)
            currentRun = run
        }
        synchronized(viewLock) {
            if (epoch != accountEpoch) return false
            val view = views.getOrPut(viewKey) { SessionRuntimeView() }
            val oldId = oldBubble.id
            view.messages = view.messages.map { msg ->
                if (msg.id == oldId) msg.copy(superseded = true) else msg
            } + CopilotMessage(
                id = bubbleId,
                role = ChatRole.Assistant,
                streaming = true,
                agentKind = runAgentKind,
                localTurn = run.id,
                superseded = false,
            )
            view.errorMessage = null
            projectLocked(epoch)
        }
        val job = storeScope.launch(start = CoroutineStart.LAZY) {
            launchRegenerate(run, bubbleId, sessionId, viewKey, epoch, fromMessageId, mode, lane)
        }
        activeSendJob = job
        job.start()
        return true
    }

    private suspend fun launchRegenerate(
        run: SessionRun,
        bubbleId: String,
        sessionId: String,
        viewKey: String,
        epoch: Long,
        fromMessageId: Int,
        mode: RegenerateMode,
        lane: String?,
    ) {
        if (epoch != accountEpoch) return
        val selfJob = currentCoroutineContext()[Job]
        var myCall: Call? = null
        try {
            synchronized(runLock) {
                if (epoch != accountEpoch) return
                run.phase = RunPhase.Streaming
                runRegistry.begin(sessionId, run)
            }
            appDebugBridge.onSseStart(runId = bubbleId, sessionId = sessionId)
            var sseStatus = "eof"
            try {
                withContext(ioDispatcher) {
                    api.regenerate(
                        sessionId = sessionId,
                        fromMessageId = fromMessageId,
                        mode = mode,
                        agents = lane?.let { listOf(it) },
                        onFrame = { frame ->
                            if (runStopped(run)) return@regenerate
                            if (!frame.event.sessionId.isNullOrEmpty() && frame.event.sessionId != sessionId) {
                                return@regenerate
                            }
                            onSseFrame(sessionId, run, bubbleId, frame)
                        },
                        onCall = { call ->
                            myCall = call
                            if (epoch == accountEpoch) {
                                activeSseCall = call
                            } else {
                                call.cancel()
                            }
                        },
                    )
                }
                sseStatus = synchronized(runLock) { run.phase.name.lowercase() }
            } catch (e: ApiError.Cancelled) {
                sseStatus = "cancelled"
                throw e
            } catch (e: ApiError.Unauthorized) {
                sseStatus = "unauthorized"
                throw e
            } catch (e: ApiError) {
                sseStatus = e::class.simpleName?.lowercase() ?: "api_error"
                throw e
            } catch (e: CancellationException) {
                sseStatus = "cancelled"
                throw e
            } catch (e: Exception) {
                sseStatus = e::class.simpleName?.lowercase() ?: "error"
                throw e
            } finally {
                appDebugBridge.onSseEnd(runId = bubbleId, status = sseStatus)
            }
            if (runStopped(run)) return
            finalizeRegenerate(run, sessionId, viewKey, epoch)
        } catch (e: ApiError.Cancelled) {
            if (epoch != accountEpoch) return
            if (!run.stopRequested) {
                handleRegenerateFailure(run, sessionId, viewKey, epoch, friendlyError(e))
            }
        } catch (e: CancellationException) {
            if (epoch != accountEpoch) return
            if (!run.stopRequested) throw e
        } catch (e: ApiError.Unauthorized) {
            if (epoch != accountEpoch) return
            handleAuthExpired(epoch, selfJob)
        } catch (e: ApiError.AccessVerificationRequired) {
            if (epoch != accountEpoch) return
            _state.update { it.copy(needsAccessVerification = true) }
            handleRegenerateFailure(run, sessionId, viewKey, epoch, ErrorCopy.ACCESS_VERIFICATION_REQUIRED)
        } catch (e: ApiError) {
            if (epoch != accountEpoch) return
            handleRegenerateFailure(run, sessionId, viewKey, epoch, friendlyError(e))
        } catch (e: Exception) {
            if (epoch != accountEpoch) return
            handleRegenerateFailure(run, sessionId, viewKey, epoch, e.message ?: "重新生成失败")
        } finally {
            if (myCall != null && activeSseCall === myCall) activeSseCall = null
            if (activeSendJob === selfJob) activeSendJob = null
        }
    }

    /** 重生成失败/未确认：恢复旧回答、移除空占位、落错误文案并只读对账。 */
    private fun handleRegenerateFailure(
        run: SessionRun,
        sessionId: String,
        viewKey: String,
        epoch: Long,
        message: String,
    ) {
        if (epoch != accountEpoch) return
        val failed = synchronized(runLock) {
            if (run.phase != RunPhase.Failed) run.phase = RunPhase.Failed
            activeRuns.remove(run)
            if (currentRun === run) currentRun = null
            runRegistry.release(sessionId, run)
            run.failed.isNotEmpty()
        }
        val shown = message.ifBlank { "新回答未确认，已保留原答" }
        synchronized(viewLock) {
            if (epoch != accountEpoch) return
            val view = views.getOrPut(viewKey) { SessionRuntimeView() }
            settleRegenerateLocked(view, run, RegenerateOutcome.Restored)
            settleRunBubblesLocked(view, run, streaming = false, failed = if (failed) true else null)
            view.errorMessage = shown
            if (viewKey == currentViewKey) projectLocked(epoch)
        }
        reconcile(sessionId, run.lastEventId, run)
    }

    private fun finalizeRegenerate(run: SessionRun, sessionId: String, viewKey: String, epoch: Long) {
        if (epoch != accountEpoch) {
            unregisterRun(run, epoch)
            return
        }
        val confirmed: Boolean
        val failed: Boolean
        synchronized(runLock) {
            confirmed = run.confirmed.isNotEmpty() && run.failed.isEmpty()
            failed = run.failed.isNotEmpty()
            if (confirmed) {
                run.phase = if (run.degraded) RunPhase.Degraded else RunPhase.Completed
            } else {
                if (run.phase != RunPhase.Failed) run.phase = RunPhase.Failed
            }
        }
        if (confirmed) {
            synchronized(viewLock) {
                if (epoch != accountEpoch) return
                val view = views.getOrPut(viewKey) { SessionRuntimeView() }
                settleRegenerateLocked(view, run, RegenerateOutcome.Replaced)
                settleRunBubblesLocked(view, run, streaming = false)
                view.errorMessage = null
                if (viewKey == currentViewKey) projectLocked(epoch)
            }
            unregisterRun(run, epoch)
            refreshSessions()
            // R15：重生成确认后自动刷新 stats，上下文弹窗才能显示四类 token 明细（done 帧本身只带 used/total）。
            if (epoch == accountEpoch) storeScope.launch { refreshStatsFor(sessionId, viewKey, epoch) }
            return
        }
        val message = if (failed) {
            run.lastErrorText?.takeIf { it.isNotBlank() } ?: "新回答未确认，已保留原答"
        } else {
            "新回答未确认，已保留原答"
        }
        synchronized(viewLock) {
            if (epoch != accountEpoch) return
            val view = views.getOrPut(viewKey) { SessionRuntimeView() }
            settleRegenerateLocked(view, run, RegenerateOutcome.Restored)
            settleRunBubblesLocked(view, run, streaming = false, failed = if (failed) true else null)
            view.errorMessage = message
            if (viewKey == currentViewKey) projectLocked(epoch)
        }
        synchronized(runLock) { activeRuns.remove(run) }
        reconcile(sessionId, run.lastEventId, run)
        refreshSessions()
    }

    private enum class RegenerateOutcome { Replaced, Restored, Stopped }

    /**
     * 重生成结束后的转录结算（幂等）：
     * - [RegenerateOutcome.Replaced]（已确认）：旧回答从转录移除并记入 `supersededIds`，新回答留在原处；
     * - [RegenerateOutcome.Restored]（失败/未确认）：恢复旧回答可见，移除本轮空占位；
     * - [RegenerateOutcome.Stopped]（用户停止）：旧回答保持隐藏（服务端已标 superseded），清空占位。
     */
    private fun settleRegenerateLocked(view: SessionRuntimeView, run: SessionRun, outcome: RegenerateOutcome) {
        val fromId = run.regenerateFromId ?: return
        val oldBubbleId = run.regenerateOldBubbleId
        val bubbleIds = synchronized(runLock) { runBubbleIdsLocked(run) }
        when (outcome) {
            RegenerateOutcome.Replaced -> {
                view.supersededIds.add(fromId)
                view.messages = view.messages.filterNot { msg ->
                    msg.role == ChatRole.Assistant &&
                        (msg.id == oldBubbleId || msg.serverId == fromId)
                }
            }

            RegenerateOutcome.Restored -> {
                view.supersededIds.remove(fromId)
                view.messages = view.messages
                    .map { msg ->
                        if (msg.role == ChatRole.Assistant && (msg.id == oldBubbleId || msg.serverId == fromId) &&
                            msg.superseded
                        ) {
                            msg.copy(superseded = false)
                        } else {
                            msg
                        }
                    }
                    .filterNot { msg ->
                        msg.role == ChatRole.Assistant && msg.id in bubbleIds && msg.serverId == null &&
                            msg.content.isEmpty() && msg.thinking.isEmpty()
                    }
            }

            RegenerateOutcome.Stopped -> {
                view.supersededIds.add(fromId)
                view.messages = view.messages.filterNot { msg ->
                    msg.role == ChatRole.Assistant && msg.id in bubbleIds && msg.serverId == null &&
                        msg.content.isEmpty() && msg.thinking.isEmpty()
                }
            }
        }
    }

    private suspend fun executeSend(
        book: DraftBook,
        initialSnapshot: SendSnapshot,
        run: SessionRun,
        bubbleId: String,
        preboundSessionId: String?,
        viewKey: String,
        prebuiltBody: String?,
    ) {
        val epoch = synchronized(runLock) { runEpochs[run] } ?: accountEpoch
        if (epoch != accountEpoch) return
        val selfJob = currentCoroutineContext()[Job]
        var activeSnapshot = initialSnapshot
        var sessionId: String? = preboundSessionId
        var myCall: Call? = null
        // 多专家合议（L1）：每栏一个缓冲，合成 delta 事件时带上 `agent`，consume 才能路由到对应栏气泡。
        val laneBuffers = HashMap<String, DeltaBuffer>()
        // 各栏累计已写入正文/思考字符数（只增不减），用于 [StreamFlushPolicy] 自适应合帧窗口：
        // 正文越长整篇 Markdown 重解析越贵，放宽窗口减少重解析次数；控制帧仍立即 flush，语义不变。
        val flushWindowTracker = StreamFlushWindowTracker()
        val deltaLock = Any()
        var flushScheduled = false
        var pumpClosed = false

        fun applyChunks(lane: String, thinking: String, delta: String) {
            val sid = sessionId ?: return
            if (epoch != accountEpoch) return
            val agent = lane.takeIf { run.multi && it.isNotEmpty() }
            if (thinking.isNotEmpty()) {
                consume(
                    sid,
                    run,
                    bubbleId,
                    AgentStreamEvent(type = "thinking", content = thinking, agent = agent),
                    cursor = null,
                )
            }
            if (delta.isNotEmpty()) {
                consume(
                    sid,
                    run,
                    bubbleId,
                    AgentStreamEvent(type = "delta", content = delta, agent = agent),
                    cursor = null,
                )
            }
        }

        fun flushDeltaBuffer() {
            while (true) {
                val pending = synchronized(deltaLock) {
                    val lane = laneBuffers.entries.firstOrNull { it.value.hasPending } ?: return@synchronized null
                    val flushed = lane.value.flush()
                    LaneChunk(lane.key, flushed.first, flushed.second)
                } ?: break
                applyChunks(pending.lane, pending.thinking, pending.delta)
            }
        }

        fun appendBuffered(lane: String, type: String, chunk: String) {
            val overflow: Pair<String, String>?
            var shouldSchedule = false
            var flushWindowMs = StreamFlushPolicy.BASE_WINDOW_MS
            synchronized(deltaLock) {
                if (pumpClosed) return
                val buffer = laneBuffers.getOrPut(lane) { DeltaBuffer() }
                overflow = buffer.append(type, chunk)
                val windowMs = flushWindowTracker.recordChunk(lane, chunk.length)
                if (!flushScheduled) {
                    flushScheduled = true
                    shouldSchedule = true
                    flushWindowMs = windowMs
                }
            }
            overflow?.let { applyChunks(lane, it.second, it.first) }
            if (shouldSchedule) {
                val flushJob = storeScope.launch(start = CoroutineStart.LAZY) {
                    try {
                        delay(flushWindowMs)
                        synchronized(deltaLock) { flushScheduled = false }
                        flushDeltaBuffer()
                    } catch (_: CancellationException) {
                        synchronized(deltaLock) { flushScheduled = false }
                    }
                }
                flushJob.start()
            }
        }

        fun closePump() {
            synchronized(deltaLock) { pumpClosed = true }
            flushDeltaBuffer()
        }

        fun handleFrame(frame: SSEFrame) {
            val event = frame.event
            appDebugBridge.onSseEvent(runId = bubbleId, eventType = event.type)
            if (runStopped(run)) {
                // 停止已请求：放弃后续帧，避免与 stop() 的乐观结算/对账竞态。
                return
            }
            if (!event.sessionId.isNullOrEmpty() && event.sessionId != sessionId) return
            if (event.type == "delta" || event.type == "thinking") {
                val chunk = event.content
                if (chunk.isNullOrEmpty()) return
                if (run.multi && event.agent.isNullOrEmpty()) return
                val lane = if (run.multi) event.agent.orEmpty() else ""
                // 缓冲前先做 server run_id 归属校验/学习，避免错 run 的 delta 混入（多栏按栏学，run_id 每栏不同）。
                val runIdOk = synchronized(runLock) {
                    val server = event.runId
                    if (server.isNullOrEmpty()) {
                        true
                    } else {
                        val expected = run.serverRuns[lane]
                        if (expected != null && server != expected) {
                            false
                        } else {
                            run.serverRuns[lane] = server
                            true
                        }
                    }
                }
                if (!runIdOk) return
                appendBuffered(lane, event.type, chunk)
            } else {
                flushDeltaBuffer()
                onSseFrame(sessionId ?: return, run, bubbleId, frame)
            }
        }

        try {
            if (sessionId == null) {
                val (createdId, boundSnapshot) = createSessionForDraft(book, initialSnapshot, run, viewKey, epoch)
                activeSnapshot = boundSnapshot
                sessionId = createdId
            }
            val sid = sessionId!!
            if (epoch != accountEpoch) {
                closePump()
                return
            }
            synchronized(runLock) {
                if (epoch != accountEpoch) return
                run.sessionId = sid
                run.phase = RunPhase.Uploading
                runRegistry.begin(sid, run)
            }

            var body = prebuiltBody
            if (body == null) {
                val receipts = HashMap<String, AttachmentReceipt>()
                for (file in activeSnapshot.draft.attachments) {
                    val data = file.data ?: throw IllegalStateException("附件需重新选择：${file.filename}")
                    val receipt = withContext(ioDispatcher) {
                        api.uploadAttachment(sid, file.filename, file.mime, data)
                    }
                    receipts[file.id] = receipt
                }
                body = OutgoingBuilder.message(activeSnapshot, receipts)
                val refs = activeSnapshot.draft.attachments.mapNotNull { file ->
                    receipts[file.id]?.attachmentId?.takeIf { it.isNotEmpty() }?.let {
                        MessageAttachmentRef(file.filename, it)
                    }
                }
                runLocked {
                    sentWireBodies[activeSnapshot.id] = body
                    sentAttachmentRefs[activeSnapshot.id] = refs
                }
                attachRefsToUserBubble(run, viewKey, epoch, refs)
            } else {
                // 同键重试复用已保存的 wire body：回填上次上传得到的附件引用给新用户气泡。
                val refs: List<MessageAttachmentRef> = withRunLock { sentAttachmentRefs[activeSnapshot.id] }.orEmpty()
                attachRefsToUserBubble(run, viewKey, epoch, refs)
            }

            synchronized(runLock) {
                if (epoch != accountEpoch || run.stopRequested) return
                run.phase = RunPhase.Submitting
                run.submitted = true
            }
            appDebugBridge.onSseStart(runId = bubbleId, sessionId = sid)
            var sseStatus = "eof"
            try {
                withContext(ioDispatcher) {
                    api.sendMessage(
                        sessionId = sid,
                        message = body,
                        agents = activeSnapshot.agents,
                        idempotencyKey = activeSnapshot.idempotencyKey,
                        onFrame = { frame -> handleFrame(frame) },
                        onCall = { call ->
                            myCall = call
                            if (epoch == accountEpoch) {
                                activeSseCall = call
                            } else {
                                call.cancel()
                            }
                        },
                    )
                }
                sseStatus = synchronized(runLock) { run.phase.name.lowercase() }
            } catch (e: ApiError.Cancelled) {
                sseStatus = "cancelled"
                throw e
            } catch (e: ApiError.Unauthorized) {
                sseStatus = "unauthorized"
                throw e
            } catch (e: ApiError) {
                sseStatus = e::class.simpleName?.lowercase() ?: "api_error"
                throw e
            } catch (e: CancellationException) {
                sseStatus = "cancelled"
                throw e
            } catch (e: Exception) {
                sseStatus = e::class.simpleName?.lowercase() ?: "error"
                throw e
            } finally {
                appDebugBridge.onSseEnd(runId = bubbleId, status = sseStatus)
            }
            closePump()
            // 用户已请求停止：后续收尾由 stop() 的 abort 回执/只读对账接管，避免双入口覆盖状态。
            if (runStopped(run)) return
            // 流正常 EOF 不是证明：只有 accept 过的 done 才算确认
            finalizeRun(book, activeSnapshot, run, sid, viewKey, epoch)
        } catch (e: ApiError.Cancelled) {
            closePump()
            if (epoch != accountEpoch) return
            if (!run.stopRequested) {
                // 非用户停止的取消（例如连接被意外掐断）：先标记失败再只读对账。
                handlePostSubmitFailure(
                    book,
                    activeSnapshot,
                    run,
                    sessionId,
                    viewKey,
                    epoch,
                    friendlyError(e),
                    reconcileOnFailure = true,
                )
            }
        } catch (e: CancellationException) {
            closePump()
            if (epoch != accountEpoch) return
            if (!run.stopRequested) throw e
        } catch (e: ApiError.Unauthorized) {
            closePump()
            if (epoch != accountEpoch) return
            handleAuthExpired(epoch, selfJob)
        } catch (e: ApiError.AccessVerificationRequired) {
            closePump()
            if (epoch != accountEpoch) return
            _state.update { it.copy(needsAccessVerification = true) }
            handleSendException(
                book,
                activeSnapshot,
                run,
                sessionId,
                viewKey,
                epoch,
                ErrorCopy.ACCESS_VERIFICATION_REQUIRED,
            )
        } catch (e: ApiError.Transport) {
            closePump()
            if (epoch != accountEpoch) return
            handleSendException(
                book,
                activeSnapshot,
                run,
                sessionId,
                viewKey,
                epoch,
                friendlyError(e),
                networkFailure = true,
            )
        } catch (e: ApiError) {
            closePump()
            if (epoch != accountEpoch) return
            handleSendException(book, activeSnapshot, run, sessionId, viewKey, epoch, friendlyError(e))
        } catch (e: Exception) {
            closePump()
            if (epoch != accountEpoch) return
            handleSendException(book, activeSnapshot, run, sessionId, viewKey, epoch, e.message ?: "发送失败")
        } finally {
            closePump()
            if (myCall != null && activeSseCall === myCall) activeSseCall = null
            if (activeSendJob === selfJob) activeSendJob = null
        }
    }

    /** 上传拿到附件回执后，把 attachment_id 回填到本轮本地用户气泡（X4：可点预览）。 */
    private fun attachRefsToUserBubble(
        run: SessionRun,
        viewKey: String,
        epoch: Long,
        refs: List<MessageAttachmentRef>,
    ) {
        if (refs.isEmpty()) return
        val userBubbleId = synchronized(runLock) { runUserBubbles[run] } ?: return
        synchronized(viewLock) {
            if (epoch != accountEpoch) return
            val view = views.getOrPut(viewKey) { SessionRuntimeView() }
            val changed = view.messages.any { it.id == userBubbleId }
            if (!changed) return
            view.messages = view.messages.map { msg ->
                if (msg.id != userBubbleId) {
                    msg
                } else {
                    msg.copy(
                        attachments = refs,
                        attachmentNames = refs.map { it.name },
                    )
                }
            }
            if (viewKey == currentViewKey) projectLocked(epoch)
        }
    }

    private suspend fun createSessionForDraft(
        book: DraftBook,
        snapshot: SendSnapshot,
        run: SessionRun,
        viewKey: String,
        epoch: Long,
    ): Pair<String, SendSnapshot> {
        // 仅本地草稿首轮建会话带 bot_id；已有 preboundSession 走的是既有会话（后端 bot_id 只在建会话生效）。
        val creationBotId = if (snapshot.draft.key.sessionId == null) {
            frozenCreationBotId ?: normalizeBotId(_state.value.selectedBotId)
        } else {
            null
        }
        frozenCreationBotId = null
        val session = try {
            withContext(ioDispatcher) {
                api.createSession(
                    title = snapshot.text.take(30),
                    agentKind = snapshot.agents.firstOrNull()?.kind ?: "pi",
                    scope = snapshot.scope,
                    botId = creationBotId,
                )
            }
        } catch (e: ApiError) {
            // 建会话响应丢失不自动认领、不自动重发：creationUnknown → 刷新列表让用户核对
            if (epoch == accountEpoch) refreshSessions()
            throw e
        }
        if (epoch != accountEpoch) throw ApiError.Cancelled
        val localKey = snapshot.draft.key
        val realKey = book.bindLocal(localKey, session.sessionId, snapshot.scope, snapshot.id)
        val updatedSnapshot = if (realKey != null) {
            snapshot.copy(
                draft = snapshot.draft.copy(key = realKey),
                intent = snapshot.intent.copy(owner = snapshot.intent.owner.copy(key = realKey)),
            )
        } else {
            snapshot
        }
        // R12：bindLocal 把 outbox 快照 key 重绑为真实会话 key，run.snapshot 必须同步更新，否则停止/对账收尾
        // （finalizeReconciledRun）拿旧本地 key 调 book.finish/failedRunBubbles 会落空 → recoverable 残留。
        synchronized(runLock) { run.snapshot = updatedSnapshot }
        synchronized(viewLock) {
            if (epoch != accountEpoch) return session.sessionId to updatedSnapshot
            val targetKey = viewKeyForSession(session.sessionId)
            synchronized(runLock) {
                run.sessionId = session.sessionId
                runViews[run] = targetKey
            }
            if (viewKey != targetKey) {
                val old = views.remove(viewKey)
                if (old != null) {
                    val existing = views[targetKey]
                    if (existing == null || existing.messages.isEmpty()) {
                        views[targetKey] = old
                    } else {
                        val ids = existing.messages.map { it.id }.toSet()
                        existing.messages = existing.messages + old.messages.filterNot { it.id in ids }
                        val approvalIds = existing.approvals.map { it.approvalId }.toSet()
                        existing.approvals =
                            existing.approvals + old.approvals.filterNot { it.approvalId in approvalIds }
                        val questionIds = existing.questions.map { it.questionId }.toSet()
                        existing.questions =
                            existing.questions + old.questions.filterNot { it.questionId in questionIds }
                        existing.errorMessage = existing.errorMessage ?: old.errorMessage
                    }
                }
                if (currentViewKey == viewKey) currentViewKey = targetKey
            }
            val isCurrent = currentViewKey == targetKey
            val view = views.getOrPut(targetKey) { SessionRuntimeView() }
            val next = _state.value.copy(
                sessions = listOf(session) + _state.value.sessions.filterNot { it.sessionId == session.sessionId },
                currentSessionId = if (isCurrent) session.sessionId else _state.value.currentSessionId,
                scope = if (isCurrent) snapshot.scope else _state.value.scope,
                draft = if (isCurrent) book.current else _state.value.draft,
                recoverableSends = book.recoverable,
                messages = if (isCurrent) view.messages else _state.value.messages,
                approvals = if (isCurrent) view.approvals else _state.value.approvals,
                questions = if (isCurrent) view.questions else _state.value.questions,
                streaming = isStreamingViewLocked(currentViewKey),
                // 服务端权威回填：会话回执带非空 bot_id 时以回执为准（服务端可能规范化）。
                selectedBotId = if (isCurrent) {
                    normalizeBotId(session.botId) ?: _state.value.selectedBotId
                } else {
                    _state.value.selectedBotId
                },
            )
            _state.update { next }
        }
        return session.sessionId to updatedSnapshot
    }

    private fun onSseFrame(sessionId: String, run: SessionRun, bubbleId: String, frame: SSEFrame) {
        val event: AgentStreamEvent = frame.event
        val doneMessageId = event.messageId
        if (event.type == "done" && doneMessageId != null && doneMessageId <= 0) {
            consume(sessionId, run, bubbleId, event.copy(messageId = null), frame.id)
            return
        }
        consume(sessionId, run, bubbleId, event, frame.id)
    }

    private fun consume(sessionId: String, run: SessionRun, bubbleId: String, event: AgentStreamEvent, cursor: Long?) {
        if (!event.sessionId.isNullOrEmpty() && event.sessionId != sessionId) return
        val epoch: Long
        val viewKey: String
        val lastEventId: Long
        var skipApply = false
        synchronized(runLock) {
            epoch = runEpochs[run] ?: return
            if (epoch != accountEpoch) return
            if (!run.accept(event, cursor, replay = false)) return
            if (event.type == "approval_request") {
                val id = event.approvalId
                if (id != null && pendingIndex.isHandled(sessionId, "approval", id)) skipApply = true
            }
            if (event.type == "question_request") {
                val id = event.questionId
                if (id != null && pendingIndex.isHandled(sessionId, "question", id)) skipApply = true
            }
            if (!skipApply) applyRunControlFrameLocked(run, event)
            lastEventId = run.lastEventId
            viewKey = runViews[run] ?: viewKeyForSession(sessionId)
        }
        if (skipApply) return
        if (epoch != accountEpoch) return
        val laneBubbleId = if (run.multi) {
            synchronized(runLock) { run.bubbles[event.agent.orEmpty()] }
        } else {
            bubbleId
        }
        // D-21：实时流里的 ui_action / ui_snapshot_request 发回执（replay 路径走 consumeReplayEvent，不重复回执）。
        if (event.type == "ui_action") handleUiActionFrame(run, event, epoch)
        if (event.type == "ui_snapshot_request") handleUiSnapshotFrame(run, event, epoch)
        // 多栏：带栏名且无占位的帧已被 `run.accept` 拒绝；能到这里的匿名帧（approval/question/meta 等）
        // 不写单栏正文，回落到主栏占位（bubbleId）。
        val targetBubbleId = laneBubbleId ?: bubbleId
        synchronized(viewLock) {
            if (epoch != accountEpoch) return
            val view = views.getOrPut(viewKey) { SessionRuntimeView() }
            val beforeSize = view.messages.size
            val applied = StreamAccumulator.applyBound(
                event = event,
                bubbleId = targetBubbleId,
                messages = view.messages,
                approvals = view.approvals,
                questions = view.questions,
            )
            // 新追加的工具行归本轮，便于失败回滚/取消结算按轮次定位；多栏工具行补所属栏标签。
            view.messages = if (applied.messages.size > beforeSize) {
                applied.messages.mapIndexed { index, msg ->
                    if (index >= beforeSize) {
                        val laneKind = if (run.multi) event.agent?.takeIf { it.isNotEmpty() } else null
                        if (msg.agentKind == null && laneKind != null) {
                            msg.copy(localTurn = run.id, agentKind = laneKind)
                        } else {
                            msg.copy(localTurn = run.id)
                        }
                    } else {
                        msg
                    }
                }
            } else {
                applied.messages
            }
            view.approvals = applied.approvals
            view.questions = applied.questions
            view.lastEventId = maxOf(view.lastEventId, lastEventId)
            lastEventIds[sessionId] = maxOf(lastEventIds[sessionId] ?: 0L, lastEventId)
            if (event.type == "error" && !run.multi) {
                // 多专家合议（L1）：某栏失败不应把整轮横幅拉黑（其余栏照常出答），只在单栏时给全局错误。
                view.errorMessage = errorText(event) ?: view.errorMessage
            }
            if (event.type == "done" &&
                (event.contextUsedTokens != null || event.contextTotalTokens != null)
            ) {
                val prev = view.contextUsage
                view.contextUsage = ContextUsage(
                    used = event.contextUsedTokens ?: prev?.used,
                    total = event.contextTotalTokens ?: prev?.total,
                )
            }
            if (viewKey == currentViewKey) projectLocked(epoch)
        }
    }

    /** 必须在 runLock 内调用：按栏/错误/finish_reason 结算 run 的确认与失败集合（D-06）。 */
    private fun applyRunControlFrameLocked(run: SessionRun, event: AgentStreamEvent) {
        val lane = if (run.multi) event.agent.orEmpty() else ""
        if (event.type == "error") {
            run.recordError(event.code, StreamAccumulator.retryAfterSeconds(event))
            run.failed.add(lane)
            errorText(event)?.let { run.lastErrorText = it }
        }
        if (event.type == "done") {
            run.closed.add(lane)
            val reason = event.finishReason ?: "ok"
            val mid = event.messageId
            if (mid != null && mid > 0 && (reason == "ok" || reason == "degraded") && !run.failed.contains(lane)) {
                run.confirmed[lane] = mid
                run.phase = if (reason == "degraded") RunPhase.Degraded else RunPhase.Completed
            } else {
                run.failed.add(lane)
                run.phase = when (reason) {
                    "error" -> RunPhase.Failed

                    "ok", "degraded" -> if (run.phase == RunPhase.Completed || run.phase == RunPhase.Degraded) {
                        run.phase
                    } else {
                        RunPhase.NeedsSync
                    }

                    else -> RunPhase.Failed
                }
            }
        }
    }

    private fun finalizeRun(
        book: DraftBook,
        snapshot: SendSnapshot,
        run: SessionRun,
        sessionId: String,
        viewKey: String,
        epoch: Long,
    ) {
        if (epoch != accountEpoch) {
            unregisterRun(run, epoch)
            return
        }
        val confirmed: Boolean
        val failed: Boolean
        val needsSync: Boolean
        synchronized(runLock) {
            // 多栏：任一条栏确认即说明本轮已落库（局部失败算 degraded，不算整轮失败）；
            // 单栏沿用「确认且无失败」旧口径。
            confirmed = if (run.multi) {
                run.confirmed.isNotEmpty()
            } else {
                run.confirmed.isNotEmpty() && run.failed.isEmpty()
            }
            failed = if (run.multi) run.confirmed.isEmpty() else run.failed.isNotEmpty()
            needsSync = !confirmed && !failed &&
                (run.phase == RunPhase.Streaming || run.phase == RunPhase.Submitting)
            if (failed && run.phase != RunPhase.Failed) run.phase = RunPhase.Failed
            if (confirmed && run.multi && run.failed.isNotEmpty()) run.phase = RunPhase.Degraded
            if (needsSync) run.phase = RunPhase.NeedsSync
        }
        if (confirmed) {
            if (draftBook === book) {
                runCatching { book.finish(snapshot, confirmed = true) }.let { _ -> }
                runLocked { sentWireBodies.remove(snapshot.id) }
                runLocked { sentAttachmentRefs.remove(snapshot.id) }
                runLocked { failedRunBubbles.remove(snapshot.id) }
            }
            // 新会话首轮发送时 createSessionForDraft 已把视图重绑到真实 session key；收尾/刷 stats 必须用新 key。
            val settledViewKey = synchronized(runLock) { runViews[run] } ?: viewKey
            synchronized(viewLock) {
                if (epoch != accountEpoch) return
                val view = views.getOrPut(settledViewKey) { SessionRuntimeView() }
                settleRunBubblesLocked(view, run, streaming = false)
                syncDraftStateLocked(epoch, book)
                if (settledViewKey == currentViewKey) projectLocked(epoch)
            }
            unregisterRun(run, epoch)
            refreshSessions()
            // R15：发送确认后自动刷新 stats，上下文弹窗才能显示四类 token 明细（done 帧本身只带 used/total）。
            if (epoch == accountEpoch) {
                storeScope.launch { refreshStatsFor(sessionId, settledViewKey, epoch) }
            }
            return
        }
        if (draftBook === book) {
            runCatching { book.hold(snapshot.id) }
            recordFailedBubblesLocked(run, snapshot.id, viewKey)
            synchronized(viewLock) {
                if (epoch == accountEpoch) syncDraftStateLocked(epoch, book)
            }
        }
        val message = when {
            failed -> run.lastErrorText?.takeIf { it.isNotBlank() } ?: "本轮未完成，请重试或核对结果"
            needsSync -> "本轮未确认完成，正在核对结果"
            else -> "本轮未确认完成，正在核对结果"
        }
        synchronized(viewLock) {
            if (epoch != accountEpoch) return
            val view = views.getOrPut(viewKey) { SessionRuntimeView() }
            settleRunBubblesLocked(view, run, streaming = false, failed = if (failed) true else null)
            if (failed || view.errorMessage.isNullOrBlank()) view.errorMessage = message
            if (viewKey == currentViewKey) projectLocked(epoch)
        }
        synchronized(runLock) { activeRuns.remove(run) }
        if (viewKey == currentViewKey) {
            synchronized(viewLock) { if (epoch == accountEpoch) projectLocked(epoch) }
        }
        reconcile(sessionId, run.lastEventId, run)
        refreshSessions()
    }

    private fun handleSendException(
        book: DraftBook,
        snapshot: SendSnapshot,
        run: SessionRun,
        sessionId: String?,
        viewKey: String,
        epoch: Long,
        message: String,
        networkFailure: Boolean = false,
    ) {
        if (epoch != accountEpoch) return
        val submitted = synchronized(runLock) { run.submitted }
        if (!submitted) {
            val phaseBefore = synchronized(runLock) { run.phase }
            val creatingBeforeBind = phaseBefore == RunPhase.Creating && run.sessionId == null
            // N-R3-02：Creating 阶段断网/超时是网络原因，不能误导成「未确认会话是否已创建」（留给响应丢失）。
            val errorMessage = if (creatingBeforeBind) {
                if (networkFailure) {
                    ErrorCopy.NETWORK_FAILED_DRAFT_KEPT
                } else {
                    "未确认会话是否已创建。已保留草稿，请先核对会话列表。"
                }
            } else {
                message
            }
            failBeforeSubmission(
                book,
                snapshot,
                run,
                viewKey,
                epoch,
                errorMessage = errorMessage,
                phase = if (creatingBeforeBind) RunPhase.CreationUnknown else RunPhase.Failed,
            )
            if (creatingBeforeBind) refreshSessions()
            return
        }
        handlePostSubmitFailure(book, snapshot, run, sessionId, viewKey, epoch, message, reconcileOnFailure = true)
    }

    private fun handlePostSubmitFailure(
        book: DraftBook,
        snapshot: SendSnapshot,
        run: SessionRun,
        sessionId: String?,
        viewKey: String,
        epoch: Long,
        message: String,
        reconcileOnFailure: Boolean,
    ) {
        if (epoch != accountEpoch) return
        if (draftBook === book) {
            runCatching { book.hold(snapshot.id) }
            recordFailedBubblesLocked(run, snapshot.id, viewKey)
        }
        synchronized(runLock) {
            if (run.phase != RunPhase.Failed) run.phase = RunPhase.Failed
            activeRuns.remove(run)
            if (currentRun === run) currentRun = null
            // 运行槽随失败释放（对账仍用 run 引用继续收尾），避免同键重试被旧槽阻塞。
            sessionId?.let { runRegistry.release(it, run) }
        }
        synchronized(viewLock) {
            if (epoch != accountEpoch) return
            val view = views.getOrPut(viewKey) { SessionRuntimeView() }
            settleRunBubblesLocked(view, run, streaming = false, failed = true)
            view.errorMessage = message
            if (draftBook === book) syncDraftStateLocked(epoch, book)
            if (viewKey == currentViewKey) projectLocked(epoch)
        }
        if (sessionId != null && reconcileOnFailure) {
            reconcile(sessionId, run.lastEventId, run)
        } else {
            unregisterRun(run, epoch)
        }
    }

    /** 预提交失败：回滚原稿（finish(false) 仅在编辑区仍为刚 stage 的空稿时恢复）、移除本轮气泡、释放运行槽。 */
    private fun failBeforeSubmission(
        book: DraftBook,
        snapshot: SendSnapshot,
        run: SessionRun,
        viewKey: String,
        epoch: Long,
        errorMessage: String?,
        phase: RunPhase,
    ) {
        if (epoch != accountEpoch) return
        if (!finishRunOnce(run)) return
        if (draftBook === book) {
            runCatching { book.finish(snapshot, confirmed = false) }
            runLocked { sentWireBodies.remove(snapshot.id) }
            runLocked { sentAttachmentRefs.remove(snapshot.id) }
        }
        synchronized(runLock) {
            if (run.phase != RunPhase.CreationUnknown) run.phase = phase
            activeRuns.remove(run)
            if (currentRun === run) currentRun = null
        }
        synchronized(viewLock) {
            if (epoch != accountEpoch) return
            val view = views.getOrPut(viewKey) { SessionRuntimeView() }
            val ids = runBubbleIdsLocked(run)
            view.messages = view.messages.filterNot { it.localTurn == run.id || it.id in ids }
            if (errorMessage != null) view.errorMessage = errorMessage
            if (draftBook === book) syncDraftStateLocked(epoch, book)
            if (viewKey == currentViewKey) projectLocked(epoch)
        }
        unregisterRun(run, epoch)
    }

    /**
     * 实时 `ui_action`：按 [UiActionPolicy] 裁决（仅 `ui_copilot_open` 合法），命中站内路径时经
     * [openWebPath] 让 ShellScreen 切 Web 标签；无论支持与否都异步发回执（失败静默，401 走登录失效）。
     * 同一 run 内同一 `callId` 只处理一次；epoch 变化/登出后不再发出或回写。
     */
    private fun handleUiActionFrame(run: SessionRun, event: AgentStreamEvent, epoch: Long) {
        val callId = event.callId?.takeIf { it.isNotBlank() } ?: return
        val fresh = synchronized(runLock) {
            if (runEpochs[run] == null || epoch != accountEpoch) return
            uiReceiptMarks.getOrPut(run) { HashSet() }.add("action:$callId")
        }
        if (!fresh) return
        val action = event.action.orEmpty()
        val decision = UiActionPolicy.decideUiAction(action, event.arguments)
        val webPath = decision.webPath
        // 反馈条：收到动作先亮 running（对齐 Apple `session.uiActionBanner = (action, "running")`）。
        if (epoch == accountEpoch) {
            _state.update {
                it.copy(uiActionBanner = UiActionBanner(action, UiActionPolicy.BANNER_RUNNING, webPath = webPath))
            }
        }
        if (webPath != null && epoch == accountEpoch) openWebPath(webPath)
        storeScope.launch {
            if (epoch != accountEpoch) return@launch
            var receiptDelivered = false
            try {
                withContext(ioDispatcher) {
                    api.submitUiActionResult(
                        callId = callId,
                        outcome = decision.outcome,
                        code = decision.code,
                        detail = decision.detail,
                        observedLocation = decision.observedLocation,
                    )
                }
                receiptDelivered = true
            } catch (e: CancellationException) {
                throw e
            } catch (e: ApiError.Unauthorized) {
                handleAuthExpired(epoch)
            } catch (_: Exception) {
                // 回执失败不影响聊天（等待方可能已超时，且下一次对账/重发都不应打断本轮）。
            }
            if (epoch != accountEpoch) return@launch
            // 回执后按裁决收尾：成功打开 → ok（1.2s 消失）；不支持/取消 → error（8s 留出「在 Web 标签打开」）。
            // 回执未送达也落到 error，让用户仍能点「在 Web 标签打开」兜底（不静默消失）。
            val terminalState = if (webPath != null && receiptDelivered) {
                UiActionPolicy.BANNER_OK
            } else {
                UiActionPolicy.BANNER_ERROR
            }
            _state.update { st ->
                // 仅当当前仍是同一条 running 反馈条时收尾；期间被切会话/新草稿/登出清掉的不复活。
                val current = st.uiActionBanner
                if (current == null || current.action != action) {
                    st
                } else {
                    st.copy(
                        uiActionBanner = UiActionBanner(
                            action = action,
                            state = terminalState,
                            detail = if (terminalState == UiActionPolicy.BANNER_ERROR) decision.detail else "",
                            webPath = webPath,
                        ),
                    )
                }
            }
            delay(UiActionPolicy.bannerDurationMs(terminalState))
            if (epoch != accountEpoch) return@launch
            _state.update { st ->
                val current = st.uiActionBanner
                if (current != null && current.action == action && current.state == terminalState) {
                    st.copy(uiActionBanner = null)
                } else {
                    st
                }
            }
        }
    }

    /** 手动收起 `ui_action` 反馈条（用户点关闭 / 切换会话 / 新草稿时清）。 */
    fun clearUiActionBanner() {
        _state.update { if (it.uiActionBanner == null) it else it.copy(uiActionBanner = null) }
    }

    /** 实时 `ui_snapshot_request`：原生端无页面状态，固定回空快照（同口径 [UiActionPolicy.emptyUiSnapshot]）。 */
    private fun handleUiSnapshotFrame(run: SessionRun, event: AgentStreamEvent, epoch: Long) {
        val requestId = event.requestId?.takeIf { it.isNotBlank() } ?: return
        val fresh = synchronized(runLock) {
            if (runEpochs[run] == null || epoch != accountEpoch) return
            uiReceiptMarks.getOrPut(run) { HashSet() }.add("snapshot:$requestId")
        }
        if (!fresh) return
        val payload = UiActionPolicy.emptyUiSnapshot()
        storeScope.launch {
            if (epoch != accountEpoch) return@launch
            try {
                withContext(ioDispatcher) {
                    api.submitUiSnapshot(
                        requestId = requestId,
                        state = payload.state,
                        route = payload.route,
                        note = payload.note.orEmpty(),
                        availableActions = payload.availableActions,
                        blockedActions = payload.blockedActions,
                        privateState = payload.privateState,
                    )
                }
            } catch (e: CancellationException) {
                throw e
            } catch (e: ApiError.Unauthorized) {
                handleAuthExpired(epoch)
            } catch (_: Exception) {
                // 同上：回执失败静默。
            }
        }
    }

    private fun unregisterRun(run: SessionRun, epoch: Long) {
        val runViewKey: String?
        val runFailed: Boolean
        synchronized(runLock) {
            runViewKey = runViews[run]
            // N-R6-03：本轮未确认/失败结束（error 帧、HTTP 抛错、needs sync、停止未确认）时，
            // 已排队（disposition=queued）的插话/追问不会被后端消费 → 必须明确提示且放回草稿，
            // 不能再像成功结束那样静默清空。Cancelled（用户主动停止）/Completed/Degraded 不算失败。
            runFailed = run.phase == RunPhase.Failed ||
                run.phase == RunPhase.NeedsSync ||
                run.phase == RunPhase.Retryable ||
                run.phase == RunPhase.StopUnknown ||
                run.phase == RunPhase.CreationUnknown ||
                (run.failed.isNotEmpty() && run.confirmed.isEmpty() && run.phase != RunPhase.Cancelled)
            activeRuns.remove(run)
            uiReceiptMarks.remove(run)
            val sid = run.sessionId
            if (sid != null) runRegistry.release(sid, run)
            if (currentRun === run) currentRun = null
            runViews.remove(run)
            runBooks.remove(run)
            runEpochs.remove(run)
            runUserBubbles.remove(run)
        }
        var unsent: List<String> = emptyList()
        synchronized(viewLock) {
            if (epoch == accountEpoch) {
                val sameView = runViewKey == null || runViewKey == currentViewKey
                val queued = _state.value.queuedSteers
                // N-R6-03：失败结算时把当前排队条记为未送达（先取出，再清空）。
                if (runFailed && sameView && queued.isNotEmpty()) unsent = queued
                // L2：本轮结束后清空排队条（对齐 Apple settleBubbles: session.queuedSteers = []）。
                if (_state.value.queuedSteers.isNotEmpty() || _state.value.isSteering) {
                    _state.update { st -> st.copy(queuedSteers = emptyList(), isSteering = false) }
                }
                projectLocked(epoch)
            }
        }
        if (unsent.isNotEmpty() && epoch == accountEpoch) {
            // N-R6-03：给出明确提示（snackbar + statusNotice），草稿为空时把未送达文本放回编辑区。
            val notice = unsentQueuedSteersNotice(unsent)
            emitNotice(notice)
            restoreUnsentQueuedSteersToDraft(unsent, epoch)
        }
    }

    /** N-R6-03：失败结算后把未送达的排队文本放回当前草稿（仅当编辑区为空，不覆盖用户新输入）。 */
    private fun restoreUnsentQueuedSteersToDraft(unsent: List<String>, epoch: Long) {
        val book = draftBook ?: return
        val text = unsent.joinToString(separator = "\n")
        val restored = runCatching {
            if (book.current.text.isBlank()) {
                book.edit(book.owner) { draft -> draft.copy(text = text) }
            } else {
                false
            }
        }.getOrDefault(false)
        if (restored && epoch == accountEpoch) {
            synchronized(viewLock) {
                if (epoch == accountEpoch) syncDraftStateLocked(epoch, book)
            }
        }
    }

    private fun registerRunLocked(run: SessionRun, viewKey: String, book: DraftBook, epoch: Long) {
        runViews[run] = viewKey
        runBooks[run] = book
        runEpochs[run] = epoch
    }

    private fun finishRunOnce(run: SessionRun): Boolean = synchronized(runLock) { finishRunOnceLocked(run) }

    private fun finishRunOnceLocked(run: SessionRun): Boolean = finishedRuns.add(run)

    private fun runBubbleIdsLocked(run: SessionRun): Set<String> {
        val ids = HashSet<String>()
        ids.addAll(run.bubbles.values)
        runUserBubbles[run]?.let { ids.add(it) }
        return ids
    }

    private fun recordFailedBubblesLocked(run: SessionRun, snapshotId: String, viewKey: String) {
        // 锁顺序约定：先取视图快照（viewLock）再进 runLock，禁止在 runLock 内取 viewLock。
        val turnIds = synchronized(viewLock) {
            views[viewKey]?.messages?.filter { it.localTurn == run.id }?.map { it.id }.orEmpty()
        }
        synchronized(runLock) {
            val ids = HashSet<String>(runBubbleIdsLocked(run))
            ids.addAll(turnIds)
            failedRunBubbles[snapshotId] = ids
        }
    }

    private fun settleRunBubblesLocked(
        view: SessionRuntimeView,
        run: SessionRun,
        streaming: Boolean,
        failed: Boolean? = null,
        finishReason: String? = null,
    ) {
        val bubbleIds = synchronized(runLock) { runBubbleIdsLocked(run) }
        val changed = view.messages.map { msg ->
            val belongs = msg.id in bubbleIds || (msg.localTurn == run.id && msg.role != ChatRole.User)
            if (!belongs) {
                msg
            } else {
                var next = msg.copy(streaming = streaming)
                if (failed != null && msg.role == ChatRole.Assistant) next = next.copy(failed = failed)
                if (finishReason != null && msg.role == ChatRole.Assistant) {
                    next = next.copy(finishReason = msg.finishReason ?: finishReason)
                }
                // 真机 F-01：流结束（失败/停止/完成）后思考块不得停在「正在思考…」。
                if (!streaming && msg.role == ChatRole.Assistant) {
                    next = next.copy(thinkingDone = true)
                }
                next
            }
        }
        view.messages = settleToolRowsLocked(changed, run, streaming)
    }

    /**
     * 结束本轮时把仍在 Running/Paused/Preparing 的工具卡置终态（真机 F-02）：
     * 用户停止 / 本轮已确认 → Stopped；失败/未确认 → Error。否则工具卡永久「执行中」。
     */
    private fun settleToolRowsLocked(
        messages: List<CopilotMessage>,
        run: SessionRun,
        streaming: Boolean,
    ): List<CopilotMessage> {
        if (streaming) return messages
        val stopped = synchronized(runLock) { run.stopRequested || run.confirmed.isNotEmpty() }
        val now = System.currentTimeMillis()
        return messages.map { msg ->
            val openTool = msg.toolState == null ||
                msg.toolState == ToolState.Running || msg.toolState == ToolState.Paused ||
                msg.toolState == ToolState.Preparing
            if (msg.role == ChatRole.Tool && msg.localTurn == run.id && (msg.streaming || openTool)) {
                msg.copy(
                    streaming = false,
                    toolState = if (stopped) ToolState.Stopped else ToolState.Error,
                    toolEndedAt = msg.toolEndedAt ?: now,
                )
            } else {
                msg
            }
        }
    }

    private fun isStreamingViewLocked(viewKey: String): Boolean = synchronized(runLock) {
        activeRuns.any { runViews[it] == viewKey }
    }

    // ── 停止与只读对账（CONTRACT §3 不变量 8） ────────────────────────────

    fun stop() {
        val currentSession = _state.value.currentSessionId
        val run = synchronized(runLock) {
            val direct = currentSession?.let { runRegistry.get(it) }
            val candidate = direct
                ?: currentRun
                ?: activeRuns.firstOrNull { it.stopRequested && it.phase == RunPhase.StopUnknown }
            candidate?.takeIf { !it.stopRequested || it.phase == RunPhase.StopUnknown }
        } ?: return
        val epoch: Long
        val sessionId: String?
        val submitted: Boolean
        val phaseBefore: RunPhase
        val viewKey: String
        val book: DraftBook?
        val snapshot: SendSnapshot?
        synchronized(runLock) {
            epoch = runEpochs[run] ?: return
            if (epoch != accountEpoch) return
            sessionId = run.sessionId
            submitted = run.submitted
            phaseBefore = run.phase
            viewKey = runViews[run] ?: viewKeyForSession(sessionId.orEmpty())
            book = runBooks[run] ?: draftBook
            snapshot = run.snapshot
            run.stopRequested = true
            run.phase = if (submitted) RunPhase.Stopping else RunPhase.Cancelled
            if (!submitted) run.stopAcknowledged = true
        }
        if (!submitted) {
            // 创建中/上传中取消：不发 abort，直接回滚/清理（若创建请求已在飞则标 CreationUnknown 并刷新列表）。
            activeSseCall?.cancel()
            val job = activeSendJob
            activeSendJob = null
            job?.cancel()
            if (book != null && snapshot != null) {
                failBeforeSubmission(
                    book,
                    snapshot,
                    run,
                    viewKey,
                    epoch,
                    errorMessage = if (phaseBefore == RunPhase.Creating && sessionId == null) {
                        "未确认会话是否已创建。已保留草稿，请先核对会话列表。"
                    } else {
                        null
                    },
                    phase = if (phaseBefore == RunPhase.Creating && sessionId == null) {
                        RunPhase.CreationUnknown
                    } else {
                        RunPhase.Cancelled
                    },
                )
            } else {
                unregisterRun(run, epoch)
            }
            if (phaseBefore == RunPhase.Creating && sessionId == null) refreshSessions()
            return
        }
        // 先乐观断流：立即 settle 气泡、hold 原稿（可 recover/同键重试），再发 abort。
        if (book != null && snapshot != null && draftBook === book) {
            runCatching { book.hold(snapshot.id) }
            recordFailedBubblesLocked(run, snapshot.id, viewKey)
        }
        synchronized(runLock) { activeRuns.remove(run) }
        synchronized(viewLock) {
            if (epoch != accountEpoch) return
            val view = views.getOrPut(viewKey) { SessionRuntimeView() }
            // 重生成被用户停止：立即恢复旧回答可见并清掉空占位（用户没确认替换，不藏原答）。
            if (run.isRegenerate) settleRegenerateLocked(view, run, RegenerateOutcome.Restored)
            settleRunBubblesLocked(view, run, streaming = false)
            if (book != null && draftBook === book) syncDraftStateLocked(epoch, book)
            if (viewKey == currentViewKey) projectLocked(epoch)
        }
        val call = activeSseCall
        call?.cancel()
        if (sessionId == null) {
            // 已提交却无会话 ID（理论上不可达）：释放槽，交由用户核对。
            unregisterRun(run, epoch)
            return
        }
        val abortJob = storeScope.launch(start = CoroutineStart.LAZY) {
            val acknowledged: Boolean = try {
                val receipt = withContext(ioDispatcher) { api.abort(sessionId) }
                (receipt.success && receipt.disposition == "aborted") || receipt.disposition == "not_running"
            } catch (e: ApiError.Http) {
                e.status == 409
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                false
            }
            if (epoch != accountEpoch) return@launch
            synchronized(runLock) {
                run.stopAcknowledged = acknowledged
                run.phase = if (acknowledged) RunPhase.Reconciling else RunPhase.StopUnknown
            }
            if (acknowledged) {
                reconcile(sessionId, run.lastEventId, run)
            } else {
                // StopUnknown：保留运行槽阻止新发送（UI 可再次点停止重试），并给出可读提示。
                synchronized(runLock) {
                    activeRuns.add(run)
                    currentRun = run
                }
                setViewError(viewKey, epoch, "停止未确认，请稍后重试")
                synchronized(viewLock) {
                    if (epoch == accountEpoch && viewKey == currentViewKey) projectLocked(epoch)
                }
            }
        }
        abortJob.start()
    }

    /**
     * 只读对账：replay 控制帧 + 历史拉取 + 待办补拉 + 上下文水位。
     * [lastEventId] 为空时使用该会话自己的游标（不再用全局 `_state.lastEventId`，D-04/D-12）。
     * [run] 非空时把 replay 控制帧按 `REPLAY_ACCEPTED` 应用，并完成 outbox 收尾（confirmed → finish(true)）。
     */
    fun reconcile(sessionId: String, lastEventId: Long? = null, run: SessionRun? = null) {
        val epoch = accountEpoch
        val cacheAccount = _state.value.accountId?.takeIf { it.isNotBlank() }
        val viewKey = synchronized(runLock) { run?.let { runViews[it] } } ?: viewKeyForSession(sessionId)
        reconcileJobs.remove(sessionId)?.cancel()
        val seq = synchronized(viewLock) {
            val next = (reconcileSeq[sessionId] ?: 0L) + 1
            reconcileSeq[sessionId] = next
            next
        }
        var finalized = false
        val job = storeScope.launch(start = CoroutineStart.LAZY) {
            try {
                val cursor = lastEventId
                    ?: run?.lastEventId?.takeIf { it > 0 }
                    ?: lastEventIds[sessionId]
                    ?: 0L
                val replay = withContext(ioDispatcher) {
                    runCatching { api.replayEvents(sessionId, cursor) }.getOrNull()
                }
                if (epoch != accountEpoch) return@launch
                if (!replay.isNullOrEmpty()) {
                    for (event in replay) {
                        if (epoch != accountEpoch) return@launch
                        if (run != null && runClosedAll(run)) break
                        consumeReplayEvent(sessionId, viewKey, run, event, epoch)
                    }
                }
                var rows: List<AgentHistoryMessage>? = null
                try {
                    rows = withContext(ioDispatcher) { api.fetchHistory(sessionId, HISTORY_PAGE_SIZE) }
                } catch (e: ApiError.Unauthorized) {
                    handleAuthExpired(epoch)
                    return@launch
                } catch (e: CancellationException) {
                    throw e
                } catch (_: Exception) {
                    rows = null
                }
                if (epoch != accountEpoch) return@launch
                if (rows != null) {
                    if (cacheAccount != null) {
                        withContext(ioDispatcher) {
                            runCatching { sessionCache?.saveHistory(cacheAccount, sessionId, rows) }
                        }
                    }
                    if (epoch != accountEpoch) return@launch
                    synchronized(viewLock) {
                        if (epoch != accountEpoch) return@launch
                        val view = views.getOrPut(viewKey) { SessionRuntimeView() }
                        view.messages = TranscriptReconciler.merge(view.messages, rows)
                        view.hasMoreHistory = maxOf(view.hasMoreHistory, rows.size >= HISTORY_PAGE_SIZE)
                        view.loadingHistory = false
                        if (viewKey == currentViewKey) projectLocked(epoch)
                    }
                }
                refreshPendingFor(sessionId, epoch)
                refreshStatsFor(sessionId, viewKey, epoch)
                if (run != null && epoch == accountEpoch) {
                    finalized = true
                    finalizeReconciledRun(run, sessionId, viewKey, epoch)
                }
                refreshSessions()
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                // 只读对账失败不静默丢弃 run：仍按现状结算（保留原稿/标记待核对）。
                if (run != null && epoch == accountEpoch && !finalized) {
                    finalized = true
                    finalizeReconciledRun(run, sessionId, viewKey, epoch)
                }
            } finally {
                if (run != null && epoch == accountEpoch && !finalized) {
                    finalized = true
                    finalizeReconciledRun(run, sessionId, viewKey, epoch)
                }
                synchronized(viewLock) {
                    if (reconcileSeq[sessionId] == seq) reconcileJobs.remove(sessionId)
                }
            }
        }
        reconcileJobs[sessionId] = job
        job.start()
    }

    private fun runStopped(run: SessionRun): Boolean = synchronized(runLock) { run.stopRequested }

    private fun runClosedAll(run: SessionRun): Boolean = synchronized(runLock) {
        run.bubbles.keys.isNotEmpty() && run.bubbles.keys.all { run.closed.contains(it) }
    }

    /** 回放控制帧（`run.accept(replay=true)` 只接受 approval/question/citations/error/done）。 */
    private fun consumeReplayEvent(
        sessionId: String,
        viewKey: String,
        run: SessionRun?,
        event: AgentStreamEvent,
        epoch: Long,
    ) {
        if (epoch != accountEpoch) return
        if (!event.sessionId.isNullOrEmpty() && event.sessionId != sessionId) return
        var skipApply = false
        var bubbleId: String? = null
        synchronized(runLock) {
            if (run != null) {
                if (!run.accept(event, cursor = null, replay = true)) return
                applyRunControlFrameLocked(run, event)
                val lane = if (run.multi) event.agent.orEmpty() else ""
                bubbleId = run.bubbles[lane]
            }
            if (event.type == "approval_request") {
                val id = event.approvalId
                if (id != null && pendingIndex.isHandled(sessionId, "approval", id)) skipApply = true
            }
            if (event.type == "question_request") {
                val id = event.questionId
                if (id != null && pendingIndex.isHandled(sessionId, "question", id)) skipApply = true
            }
        }
        if (skipApply) return
        synchronized(viewLock) {
            if (epoch != accountEpoch) return
            val view = views.getOrPut(viewKey) { SessionRuntimeView() }
            val targetBubble = bubbleId
                ?: view.messages.lastOrNull { it.role == ChatRole.Assistant }?.id
            val applied = StreamAccumulator.applyBound(
                event = event,
                bubbleId = targetBubble,
                messages = view.messages,
                approvals = view.approvals,
                questions = view.questions,
            )
            view.messages = applied.messages
            view.approvals = applied.approvals
            view.questions = applied.questions
            if (event.type == "error") {
                view.errorMessage = errorText(event) ?: view.errorMessage
            }
            if (event.type == "done" && (event.contextUsedTokens != null || event.contextTotalTokens != null)) {
                val prev = view.contextUsage
                view.contextUsage = ContextUsage(
                    used = event.contextUsedTokens ?: prev?.used,
                    total = event.contextTotalTokens ?: prev?.total,
                )
            }
            if (viewKey == currentViewKey) projectLocked(epoch)
        }
    }

    /** 对账完成后的 run/outbox 收尾：确认 → finish(true)；否则 hold + 落最终 phase。 */
    private fun finalizeReconciledRun(run: SessionRun, sessionId: String, viewKey: String, epoch: Long) {
        if (epoch != accountEpoch) return
        val confirmed: Boolean
        val failed: Boolean
        val stopRequested: Boolean
        val stopAcknowledged: Boolean
        val duplicate: Boolean
        val mayHaveRun: Boolean
        val receivedFrame: Boolean
        val degraded: Boolean
        val snapshot: SendSnapshot?
        synchronized(runLock) {
            // R12：stop 已请求但 abort 回执未到（如取消 SSE 触发的异常分支先跑了对账）时不得消费
            // finishRunOnce 锁死 run —— 否则 abortJob 拿到 409/确认后的 Cancelled 清理永远不执行。
            if (run.stopRequested && !run.stopAcknowledged) return
            if (!finishRunOnceLocked(run)) return
            confirmed = run.confirmed.isNotEmpty() && run.failed.isEmpty()
            failed = run.failed.isNotEmpty()
            stopRequested = run.stopRequested
            stopAcknowledged = run.stopAcknowledged
            duplicate = run.duplicate
            mayHaveRun = run.mayHaveRun
            receivedFrame = run.receivedFrame
            degraded = run.degraded
            snapshot = run.snapshot
        }
        val book = synchronized(runLock) { runBooks[run] }
        if (confirmed) {
            if (book != null && draftBook === book && snapshot != null) {
                runCatching { book.finish(snapshot, confirmed = true) }.let { _ -> }
                runLocked { sentWireBodies.remove(snapshot.id) }
                runLocked { sentAttachmentRefs.remove(snapshot.id) }
                runLocked { failedRunBubbles.remove(snapshot.id) }
            }
            synchronized(runLock) { run.phase = if (degraded) RunPhase.Degraded else RunPhase.Completed }
            synchronized(viewLock) {
                if (epoch == accountEpoch) {
                    val view = views.getOrPut(viewKey) { SessionRuntimeView() }
                    if (run.isRegenerate) {
                        settleRegenerateLocked(view, run, RegenerateOutcome.Replaced)
                    }
                    settleRunBubblesLocked(view, run, streaming = false)
                    view.errorMessage = null
                    if (book != null && draftBook === book) syncDraftStateLocked(epoch, book)
                    if (viewKey == currentViewKey) projectLocked(epoch)
                }
            }
            unregisterRun(run, epoch)
            return
        }
        val nextPhase = when {
            stopRequested -> if (!stopAcknowledged) RunPhase.StopUnknown else RunPhase.Cancelled

            // N-04：duplicate_message 说明该幂等键的用户消息**已落库**（上一轮已提交），
            // 归 NeedsSync 走「核对历史」而不是 Failed（不得再留可重试的失败气泡）。
            duplicate -> RunPhase.NeedsSync

            failed -> RunPhase.Failed

            snapshot != null && !mayHaveRun && !receivedFrame -> RunPhase.Retryable

            else -> RunPhase.NeedsSync
        }
        synchronized(runLock) { run.phase = nextPhase }
        // N-02：abort 已确认/对账确认「已取消」→ 发送本身已被服务端确认（提问已落库、该轮 cancelled），
        // 不应再算「未确认发送」：清 outbox/失败登记（recoverable 条与失败气泡随之消失）。
        // N-04：duplicate 同理（提问已落库）→ 清 outbox/失败登记，后面把无落库对应的本地失败占位移除。
        val duplicateConfirmed = nextPhase == RunPhase.NeedsSync && duplicate
        val duplicateMessage = run.lastErrorText?.takeIf { it.isNotBlank() }
            ?: "该提问已提交。请核对已有结果，不要重复发送。"
        // N-R3-01：duplicate 是否已有同轮服务端回答，决定 outbox 是彻底收尾（有回答）还是保留可取回（无回答）。
        val duplicateHasServerAnswer = duplicateConfirmed && synchronized(viewLock) {
            views[viewKey]?.messages.orEmpty().any {
                it.localTurn == run.id && it.role == ChatRole.Assistant &&
                    it.serverId != null && !it.superseded && it.content.isNotBlank()
            }
        }
        if (book != null && draftBook === book && snapshot != null) {
            if (nextPhase == RunPhase.Cancelled || duplicateHasServerAnswer) {
                runCatching { book.finish(snapshot, confirmed = true) }.let { _ -> }
                runLocked { sentWireBodies.remove(snapshot.id) }
                runLocked { sentAttachmentRefs.remove(snapshot.id) }
                runLocked { failedRunBubbles.remove(snapshot.id) }
            } else {
                runCatching { book.hold(snapshot.id) }
                recordFailedBubblesLocked(run, snapshot.id, viewKey)
            }
        }
        val errorMessage: String? = when (nextPhase) {
            RunPhase.StopUnknown -> "停止未确认，请稍后重试"

            RunPhase.Cancelled -> null

            RunPhase.Failed -> run.lastErrorText?.takeIf { it.isNotBlank() }
                ?: if (run.isRegenerate) "新回答未确认，已保留原答" else "本轮未完成，请重试或核对结果"

            RunPhase.NeedsSync -> if (duplicate) {
                duplicateMessage
            } else if (run.isRegenerate) {
                "新回答未确认，已保留原答"
            } else {
                "本轮未确认完成，已核对历史，原稿已保留"
            }

            RunPhase.Retryable -> "发送失败，原稿已保留，可重试或取回"

            else -> null
        }
        synchronized(viewLock) {
            if (epoch == accountEpoch) {
                val view = views.getOrPut(viewKey) { SessionRuntimeView() }
                if (run.isRegenerate) {
                    // 用户停止/未确认都恢复旧回答可见（「新回答未确认，已保留原答」），
                    // 免得一次误点把原回答永久藏掉。
                    settleRegenerateLocked(view, run, RegenerateOutcome.Restored)
                }
                if (duplicateConfirmed) {
                    // N-04 核清：duplicate_message 说明该幂等键的提问已落库（本轮未跑）。
                    // N-R3-01：历史已有同轮落库回答 → 去掉本地重复占位并清错误横幅；
                    // 历史没有回答（如 cline 该轮未产出）→ 保留本地助手占位作持久提示（failed=true + 可读文案），
                    // outbox 已 hold 在 recoverable 里，用户可「取回编辑」原稿重新发送，不再静默清光。
                    if (duplicateHasServerAnswer) {
                        view.messages = view.messages.filterNot {
                            it.localTurn == run.id && it.role == ChatRole.Assistant && it.serverId == null
                        }
                        settleRunBubblesLocked(view, run, streaming = false)
                        view.errorMessage = null
                    } else {
                        settleRunBubblesLocked(view, run, streaming = false, failed = true)
                        val localAssistants = view.messages.filter {
                            it.localTurn == run.id && it.role == ChatRole.Assistant && it.serverId == null
                        }
                        if (localAssistants.isEmpty()) {
                            view.messages = view.messages + CopilotMessage(
                                id = UUID.randomUUID().toString(),
                                role = ChatRole.Assistant,
                                content = DUPLICATE_NO_ANSWER_TEXT,
                                failed = true,
                                localTurn = run.id,
                                sendSnapshotId = snapshot?.id,
                            )
                        } else {
                            val keepId = localAssistants.first().id
                            view.messages = view.messages.mapNotNull { msg ->
                                val localAssistant = msg.localTurn == run.id &&
                                    msg.role == ChatRole.Assistant && msg.serverId == null
                                when {
                                    !localAssistant -> msg

                                    msg.id != keepId -> null

                                    else -> msg.copy(
                                        content = DUPLICATE_NO_ANSWER_TEXT,
                                        failed = true,
                                        streaming = false,
                                    )
                                }
                            }
                        }
                        view.errorMessage = errorMessage
                    }
                } else {
                    // R12：用户主动停止已确认（Cancelled）必须显式清掉气泡可能残留的 failed 标记，
                    // 不能因 failed=false 传 null 而保留旧的失败态/「本轮未完成」重试死路。
                    settleRunBubblesLocked(
                        view,
                        run,
                        streaming = false,
                        failed = if (nextPhase == RunPhase.Cancelled) {
                            false
                        } else if (failed) {
                            true
                        } else {
                            null
                        },
                    )
                    if (nextPhase == RunPhase.Cancelled) {
                        view.errorMessage = null
                    } else if (errorMessage != null) {
                        view.errorMessage = errorMessage
                    }
                }
                if (book != null && draftBook === book) syncDraftStateLocked(epoch, book)
                if (viewKey == currentViewKey) projectLocked(epoch)
            }
        }
        if (duplicateConfirmed && !duplicateHasServerAnswer && book != null && draftBook === book && snapshot != null) {
            // 兜底：极少数没有本地占位时上面会补一条提示气泡，这里把它也登记进失败轮气泡，重试时一并清理。
            recordFailedBubblesLocked(run, snapshot.id, viewKey)
        }
        // StopUnknown 保留运行槽（阻止新发送）直到用户重试 stop()；其余释放。
        if (nextPhase != RunPhase.StopUnknown) unregisterRun(run, epoch)
        if (nextPhase == RunPhase.StopUnknown) {
            synchronized(viewLock) { if (epoch == accountEpoch) projectLocked(epoch) }
        }
    }

    // ── 审批 / 提问 / 评分 / 待办补拉 ───────────────────────────────────

    fun decideApproval(approvalId: String, approved: Boolean, reason: String = "") {
        val epoch = accountEpoch
        val state = _state.value
        val sessionId = state.currentSessionId
        val viewKey = currentViewKey
        val cardSessionId = state.approvals.firstOrNull { it.approvalId == approvalId }?.sessionId
        if (approvalId in state.submittingApprovalIds) return
        _state.update {
            if (epoch != accountEpoch) it else it.copy(submittingApprovalIds = it.submittingApprovalIds + approvalId)
        }
        storeScope.launch {
            try {
                val result = withContext(ioDispatcher) { api.decideApproval(approvalId, approved, reason) }
                if (epoch != accountEpoch) return@launch
                if (!result.success) {
                    setViewError(viewKey, epoch, result.error?.takeIf { it.isNotBlank() } ?: "审批提交失败")
                    return@launch
                }
                val tombstoneSession = sessionId ?: cardSessionId
                synchronized(runLock) {
                    pendingIndex.markHandled(tombstoneSession, "approval", approvalId)
                }
                if (sessionId == null && cardSessionId != null && cardSessionId != "") {
                    // 卡片带真实 sessionId 时把墓碑也记到视图对应会话，迟到帧/回放不复活。
                    synchronized(runLock) {
                        if (cardSessionId != tombstoneSession) {
                            pendingIndex.markHandled(cardSessionId, "approval", approvalId)
                        }
                    }
                }
                synchronized(viewLock) {
                    if (epoch != accountEpoch) return@launch
                    val view = views.getOrPut(viewKey) { SessionRuntimeView() }
                    view.approvals = view.approvals.filterNot { it.approvalId == approvalId }
                    if (viewKey == currentViewKey) projectLocked(epoch)
                }
                // 全局待办同步移除（X2）：通知观察据此撤回对应通知。
                _state.update { st ->
                    st.copy(globalApprovals = st.globalApprovals.filterNot { it.approvalId == approvalId })
                }
            } catch (e: ApiError.Unauthorized) {
                handleAuthExpired(epoch)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                if (epoch == accountEpoch) setViewError(viewKey, epoch, friendlyError(e))
            } finally {
                _state.update {
                    if (epoch != accountEpoch) {
                        it
                    } else {
                        it.copy(submittingApprovalIds = it.submittingApprovalIds - approvalId)
                    }
                }
            }
        }
    }

    fun answerQuestion(questionId: String, answers: List<QuestionAnswerItem>, skipped: Boolean = false) {
        val epoch = accountEpoch
        val state = _state.value
        val sessionId = state.currentSessionId
        val viewKey = currentViewKey
        val cardSessionId = state.questions.firstOrNull { it.questionId == questionId }?.sessionId
        if (questionId in state.submittingQuestionIds) return
        _state.update {
            if (epoch != accountEpoch) it else it.copy(submittingQuestionIds = it.submittingQuestionIds + questionId)
        }
        storeScope.launch {
            try {
                val receipt = withContext(ioDispatcher) { api.answerQuestion(questionId, answers, skipped) }
                if (epoch != accountEpoch) return@launch
                val ok = receipt.success || receipt.accepted == true
                if (!ok) {
                    setViewError(
                        viewKey,
                        epoch,
                        receipt.error?.takeIf { it.isNotBlank() }
                            ?: receipt.note?.takeIf { it.isNotBlank() }
                            ?: "提交答案失败",
                    )
                    return@launch
                }
                val note = receipt.note?.takeIf { it.isNotBlank() }
                if (note != null) {
                    if (epoch == accountEpoch) _notices.tryEmit(note)
                    _state.update { if (epoch != accountEpoch) it else it.copy(statusNotice = note) }
                }
                val tombstoneSession = sessionId ?: cardSessionId
                synchronized(runLock) {
                    pendingIndex.markHandled(tombstoneSession, "question", questionId)
                    if (cardSessionId != null && cardSessionId != "" && cardSessionId != tombstoneSession) {
                        pendingIndex.markHandled(cardSessionId, "question", questionId)
                    }
                }
                synchronized(viewLock) {
                    if (epoch != accountEpoch) return@launch
                    val view = views.getOrPut(viewKey) { SessionRuntimeView() }
                    view.questions = view.questions.filterNot { it.questionId == questionId }
                    if (viewKey == currentViewKey) projectLocked(epoch)
                }
                _state.update { st ->
                    st.copy(globalQuestions = st.globalQuestions.filterNot { it.questionId == questionId })
                }
            } catch (e: ApiError.Unauthorized) {
                handleAuthExpired(epoch)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                if (epoch == accountEpoch) setViewError(viewKey, epoch, friendlyError(e))
            } finally {
                _state.update {
                    if (epoch != accountEpoch) {
                        it
                    } else {
                        it.copy(submittingQuestionIds = it.submittingQuestionIds - questionId)
                    }
                }
            }
        }
    }

    fun rateMessage(messageId: Int, rating: String) {
        val epoch = accountEpoch
        val viewKey = currentViewKey
        storeScope.launch {
            try {
                withContext(ioDispatcher) { api.rateMessage(messageId, rating) }
                if (epoch != accountEpoch) return@launch
                val storedRating = rating.takeIf { it == "up" || it == "down" }
                synchronized(viewLock) {
                    if (epoch != accountEpoch) return@launch
                    val view = views.getOrPut(viewKey) { SessionRuntimeView() }
                    view.messages = view.messages.map {
                        if (it.serverId == messageId) it.copy(rating = storedRating) else it
                    }
                    if (viewKey == currentViewKey) projectLocked(epoch)
                }
            } catch (e: ApiError.Unauthorized) {
                handleAuthExpired(epoch)
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
            }
        }
    }

    /**
     * 单点取消一个运行中的工具调用（N4，`POST /agent/sessions/{id}/tools/{tool_call_id}/cancel`）：
     * - `ok=true` → 对应工具卡就地置 `Stopped`（`toolEndedAt` 补齐），`reason` 进一次性提示；
     * - `ok=false` → 不弹全局错误，只在该工具卡写 `toolCancelReason` 并把 `reason` 进一次性提示；
     * - 同一 toolCallId 并发点击只发一次请求；其它异常走常规错误文案。
     */
    fun cancelTool(toolCallId: String): Boolean {
        val current = _state.value
        val sessionId = current.currentSessionId
        val epoch = accountEpoch
        val viewKey = currentViewKey
        if (sessionId == null) {
            setViewError(viewKey, epoch, "当前没有可取消的工具调用")
            return false
        }
        val trimmed = toolCallId.trim()
        if (trimmed.isEmpty()) return false
        if (!cancellingToolCallIds.add(trimmed)) return false
        storeScope.launch {
            try {
                val receipt = withContext(ioDispatcher) { api.cancelTool(sessionId, trimmed) }
                if (epoch != accountEpoch) return@launch
                val notice = receipt.reason.trim().ifBlank {
                    if (receipt.ok) "已请求取消该工具调用" else "该工具调用当前无法取消"
                }
                synchronized(viewLock) {
                    if (epoch != accountEpoch) return@launch
                    val view = views.getOrPut(viewKey) { SessionRuntimeView() }
                    val now = System.currentTimeMillis()
                    view.messages = view.messages.map { msg ->
                        if (msg.role == ChatRole.Tool && msg.toolCallId == trimmed) {
                            if (receipt.ok) {
                                val settled = msg.toolState == ToolState.Ok || msg.toolState == ToolState.Error
                                msg.copy(
                                    streaming = false,
                                    toolState = if (settled) msg.toolState else ToolState.Stopped,
                                    toolEndedAt = msg.toolEndedAt ?: now,
                                    toolCancelReason = null,
                                )
                            } else {
                                msg.copy(toolCancelReason = notice)
                            }
                        } else {
                            msg
                        }
                    }
                    if (viewKey == currentViewKey) projectLocked(epoch)
                }
                if (epoch == accountEpoch) {
                    _notices.tryEmit(notice)
                    _state.update { it.copy(statusNotice = notice) }
                }
            } catch (e: ApiError.Unauthorized) {
                handleAuthExpired(epoch)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                if (epoch == accountEpoch) setViewError(viewKey, epoch, friendlyError(e))
            } finally {
                cancellingToolCallIds.remove(trimmed)
            }
        }
        return true
    }

    // ── 运行中插话 / 追问 / 撤回排队（L2，对齐 Apple CopilotStore+Actions steer/followUp/revokeQueuedSteers）──

    /**
     * 运行中插话（`POST /agent/sessions/{id}/steer`）：当前 turn 的工具调用之后、下次模型调用前生效。
     * 仅当流式中 + 当前会话已绑定 + 单栏且当前后端 `capabilities.steer == true` 时允许；
     * 不写 DraftBook/outbox、不发 SSE、不建会话；成功后由 UI 清空输入框，失败保留草稿。
     */
    fun steer(text: String): Boolean = submitLiveControl(text, SteerPolicy.Kind.Steer)

    /** 追加一轮（`POST /agent/sessions/{id}/follow-up`）：agent 干完当前所有活后再跑这条。 */
    fun followUp(text: String): Boolean = submitLiveControl(text, SteerPolicy.Kind.FollowUp)

    private fun submitLiveControl(text: String, kind: SteerPolicy.Kind): Boolean {
        val current = _state.value
        val sessionId = current.currentSessionId ?: return false
        val epoch = accountEpoch
        val message = text.trim()
        if (message.isEmpty()) return false
        if (current.isSteering) return false
        if (!SteerPolicy.canSteer(
                streaming = current.streaming,
                currentSessionId = sessionId,
                selectedAgentKinds = current.selectedAgentKinds,
                selectedBackend = current.selectedBackend,
                backends = current.backends,
            )
        ) {
            return false
        }
        _state.update { it.copy(isSteering = true) }
        storeScope.launch {
            try {
                val receipt = withContext(ioDispatcher) {
                    if (kind == SteerPolicy.Kind.Steer) {
                        api.steer(sessionId, message)
                    } else {
                        api.followUp(sessionId, message)
                    }
                }
                if (epoch != accountEpoch) return@launch
                // 迟到回执（期间切了会话/新草稿）：丢弃，避免把排队条写到别的会话。
                if (_state.value.currentSessionId != sessionId) return@launch
                val outcome = SteerPolicy.outcome(receipt.success, receipt.disposition)
                when (outcome) {
                    SteerPolicy.Outcome.Queued -> {
                        _state.update { st ->
                            if (st.currentSessionId != sessionId) {
                                st.copy(isSteering = false)
                            } else {
                                st.copy(queuedSteers = st.queuedSteers + message, isSteering = false)
                            }
                        }
                        clearAcceptedDraftText(message)
                        SteerPolicy.successNotice(outcome)?.let { emitNotice(it) }
                    }

                    SteerPolicy.Outcome.Handled -> {
                        _state.update { it.copy(isSteering = false) }
                        clearAcceptedDraftText(message)
                        SteerPolicy.successNotice(outcome)?.let { emitNotice(it) }
                    }

                    SteerPolicy.Outcome.Rejected -> {
                        _state.update { it.copy(isSteering = false) }
                        emitNotice(SteerPolicy.rejectedNotice(kind))
                    }
                }
            } catch (e: ApiError.Http) {
                if (e.status == 409) {
                    if (epoch == accountEpoch) {
                        _state.update { it.copy(isSteering = false) }
                        emitNotice(SteerPolicy.conflictNotice(kind))
                    }
                } else {
                    handleLiveControlError(epoch, e)
                }
            } catch (e: ApiError.Unauthorized) {
                if (epoch == accountEpoch) _state.update { it.copy(isSteering = false) }
                handleAuthExpired(epoch)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                handleLiveControlError(epoch, e)
            } finally {
                if (epoch == accountEpoch && _state.value.isSteering) {
                    _state.update { it.copy(isSteering = false) }
                }
            }
        }
        return true
    }

    /** 插话/追问确认送达后清掉编辑区里那份已送出的文本（失败不调 → 草稿保留）。 */
    private fun clearAcceptedDraftText(message: String) {
        val book = draftBook ?: return
        if (book.current.text.trim() == message) {
            editDraft { it.copy(text = "") }
        }
    }

    private fun handleLiveControlError(epoch: Long, e: Exception) {
        if (epoch != accountEpoch) return
        _state.update { it.copy(isSteering = false) }
        emitNotice(friendlyError(e))
    }

    private fun emitNotice(message: String) {
        _notices.tryEmit(message)
        _state.update { it.copy(statusNotice = message) }
    }

    /**
     * 撤回已排队的插话/追问（`DELETE /agent/sessions/{id}/queue`）：
     * 回执 `success=true` 才清空 `queuedSteers`（后端没确认不假装撤回）；失败给一次性提示。
     */
    fun revokeQueuedSteers() {
        val current = _state.value
        val sessionId = current.currentSessionId ?: return
        if (current.queuedSteers.isEmpty() || current.isSteering) return
        val epoch = accountEpoch
        _state.update { it.copy(isSteering = true) }
        storeScope.launch {
            try {
                val receipt = withContext(ioDispatcher) { api.clearQueue(sessionId) }
                if (epoch != accountEpoch) return@launch
                if (_state.value.currentSessionId != sessionId) return@launch
                if (receipt.success) {
                    _state.update { it.copy(queuedSteers = emptyList(), isSteering = false) }
                    emitNotice(SteerPolicy.clearQueueNotice(receipt.messages.size))
                } else {
                    _state.update { it.copy(isSteering = false) }
                    emitNotice(SteerPolicy.NOTICE_REVOKE_FAILED)
                }
            } catch (e: ApiError.Unauthorized) {
                if (epoch == accountEpoch) _state.update { it.copy(isSteering = false) }
                handleAuthExpired(epoch)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                if (epoch == accountEpoch) {
                    _state.update { it.copy(isSteering = false) }
                    emitNotice(SteerPolicy.NOTICE_REVOKE_FAILED)
                }
            } finally {
                if (epoch == accountEpoch && _state.value.isSteering) {
                    _state.update { it.copy(isSteering = false) }
                }
            }
        }
    }

    fun refreshPending() {
        val sessionId = _state.value.currentSessionId ?: return
        val epoch = accountEpoch
        storeScope.launch { refreshPendingFor(sessionId, epoch) }
    }

    private suspend fun refreshPendingFor(sessionId: String, epoch: Long) {
        val seq = pendingFetchSeq.incrementAndGet()
        val (approvals, questions) = fetchPendingSnapshot()
        if (epoch != accountEpoch) return
        applyPendingSnapshot(epoch, approvals, questions, sessionId, seq)
    }

    /**
     * 全局待办补拉（X2 补全 / 审计 D-22）：不依赖当前会话也不要求先选会话，
     * 把 `GET /approvals/pending` 与 `GET /questions/pending` 的全量快照落进 `globalApprovals/globalQuestions`，
     * 同时把当前会话匹配的待办合并进会话视图（语义与 [refreshPending] 一致）。
     * 失败静默（待办是辅助信息，不能干扰主流程）；401 维持原有处理。
     */
    fun refreshGlobalPending() {
        val epoch = accountEpoch
        val seq = pendingFetchSeq.incrementAndGet()
        storeScope.launch {
            val sessionId = _state.value.currentSessionId
            val (approvals, questions) = try {
                fetchPendingSnapshot()
            } catch (e: CancellationException) {
                throw e
            } catch (e: ApiError.Unauthorized) {
                handleAuthExpired(epoch)
                return@launch
            } catch (_: Exception) {
                return@launch
            }
            if (epoch != accountEpoch) return@launch
            applyPendingSnapshot(epoch, approvals, questions, sessionId, seq)
        }
    }

    private suspend fun fetchPendingSnapshot(): Pair<List<PendingApproval>?, List<PendingQuestion>?> =
        withContext(ioDispatcher) {
            coroutineScope {
                val approvalsDeferred = async { bestEffort { api.pendingApprovals() } }
                val questionsDeferred = async { bestEffort { api.pendingQuestions() } }
                approvalsDeferred.await() to questionsDeferred.await()
            }
        }

    private suspend fun applyPendingSnapshot(
        epoch: Long,
        approvals: List<PendingApproval>?,
        questions: List<PendingQuestion>?,
        sessionId: String?,
        seq: Long = pendingFetchSeq.incrementAndGet(),
    ) {
        if (epoch != accountEpoch) return
        // 两个请求都失败（null/null）：不触碰任何旧快照（否则会把仍待处理的条目当成已消失而撤回通知）。
        if (approvals == null && questions == null) return
        // 乱序丢弃：较早发起的请求晚到，不得覆盖较新的权威快照（否则刚裁剪的已处理卡会短暂复活）。
        if (seq < pendingAppliedSeq.get()) return
        pendingAppliedSeq.set(seq)
        // 全局快照：不带会话过滤，但已处理（墓碑）的条目不复活。
        if (approvals != null || questions != null) {
            val nextGlobalApprovals = approvals?.filterNot { item ->
                synchronized(runLock) {
                    pendingIndex.isHandled(item.sessionId, "approval", item.approvalId) ||
                        pendingIndex.isHandled(null, "approval", item.approvalId)
                }
            }
            val nextGlobalQuestions = questions?.filterNot { item ->
                synchronized(runLock) {
                    pendingIndex.isHandled(item.sessionId, "question", item.questionId) ||
                        pendingIndex.isHandled(null, "question", item.questionId)
                }
            }
            if (epoch != accountEpoch) return
            _state.update { st ->
                if (epoch != accountEpoch) {
                    st
                } else {
                    st.copy(
                        globalApprovals = nextGlobalApprovals ?: st.globalApprovals,
                        globalQuestions = nextGlobalQuestions ?: st.globalQuestions,
                    )
                }
            }
        }
        if (sessionId == null) return
        val viewKey = viewKeyForSession(sessionId)
        val freshApprovals = approvals.orEmpty()
            .filter { it.sessionId.isNullOrEmpty() || it.sessionId == sessionId }
            .filterNot {
                synchronized(runLock) { pendingIndex.isHandled(sessionId, "approval", it.approvalId) }
            }
        val freshQuestions = questions.orEmpty()
            .filter { it.sessionId.isEmpty() || it.sessionId == sessionId }
            .filterNot {
                synchronized(runLock) { pendingIndex.isHandled(sessionId, "question", it.questionId) }
            }
        if (epoch != accountEpoch) return
        synchronized(viewLock) {
            if (epoch != accountEpoch) return
            val view = views.getOrPut(viewKey) { SessionRuntimeView() }
            val submittingA = _state.value.submittingApprovalIds
            val submittingQ = _state.value.submittingQuestionIds
            // N-R3-03 现象 A：成功拉回的快照是权威口径，按 fresh id 裁剪当前会话旧卡（只并集会让
            // 服务端已处理/删除的待办永久留在视图里）。拉取失败（null）保持旧快照不裁剪，避免闪没；
            // 调试台注入的 debug-mock-* 与正在提交中的 id 必须保留，避免点按钮瞬间卡消失/清掉模拟态。
            if (approvals != null) {
                val freshIds = freshApprovals.mapTo(HashSet()) { it.approvalId }
                val preserved = view.approvals.filter { item ->
                    item.approvalId !in freshIds &&
                        (item.approvalId.startsWith(DEBUG_MOCK_PREFIX) || item.approvalId in submittingA)
                }
                view.approvals = freshApprovals + preserved
            }
            if (questions != null) {
                val freshIds = freshQuestions.mapTo(HashSet()) { it.questionId }
                val preserved = view.questions.filter { item ->
                    item.questionId !in freshIds &&
                        (item.questionId.startsWith(DEBUG_MOCK_PREFIX) || item.questionId in submittingQ)
                }
                view.questions = freshQuestions + preserved
            }
            if (viewKey == currentViewKey) projectLocked(epoch)
        }
    }

    private suspend fun <T> bestEffort(block: suspend () -> T): T? = try {
        block()
    } catch (e: CancellationException) {
        throw e
    } catch (_: Exception) {
        null
    }

    // ── 任务中心（X1 / E4） ──────────────────────────────────────────

    /**
     * 刷新任务中心（X1）：拉 `origin=task` 会话列表 → 归一化为 [TaskItem]；
     * 仍在活动的任务（queued/running）再逐个用 [SessionApi.taskStatus] 补一次最新状态（列表口径可能滞后）。
     * 不依赖当前会话，切换会话/在前台时都可轮询；epoch 守卫旧账号结果丢弃。
     */
    fun refreshTaskCenter() {
        val epoch = accountEpoch
        storeScope.launch {
            if (epoch != accountEpoch) return@launch
            _state.update { if (epoch != accountEpoch) it else it.copy(taskLoading = true, taskError = null) }
            try {
                val sessions = withContext(ioDispatcher) { api.listSessions(limit = 200, origin = "task") }
                if (epoch != accountEpoch) return@launch
                var items = TaskCenterModel.fromSessions(sessions)
                items = items.map { item ->
                    if (!item.state.isActive) {
                        item
                    } else {
                        val fresh = withContext(ioDispatcher) { bestEffort { api.taskStatus(item.sessionId) } }
                        if (fresh == null) {
                            item
                        } else {
                            item.copy(
                                taskId = fresh.taskId.ifBlank { item.taskId },
                                state = if (fresh.taskState.isBlank()) {
                                    item.state
                                } else {
                                    TaskItem.TaskState.parse(
                                        fresh.taskState,
                                    )
                                },
                                title = item.title.ifBlank { fresh.title },
                            )
                        }
                    }
                }.sortedWith(compareBy<TaskItem> { TaskCenterModel.sortRank(it) }.thenByDescending { it.updatedAt })
                if (epoch != accountEpoch) return@launch
                _state.update { it.copy(taskItems = items, taskLoading = false, taskError = null) }
            } catch (e: ApiError.Unauthorized) {
                handleAuthExpired(epoch)
            } catch (e: ApiError.AccessVerificationRequired) {
                if (epoch == accountEpoch) {
                    _state.update {
                        it.copy(
                            taskLoading = false,
                            taskError = ErrorCopy.ACCESS_VERIFICATION_REQUIRED,
                            needsAccessVerification = true,
                        )
                    }
                }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                if (epoch == accountEpoch) {
                    _state.update { it.copy(taskLoading = false, taskError = friendlyError(e)) }
                }
            }
        }
    }

    /**
     * 取消后台任务（X1，`DELETE /agent/tasks/{session_id}`）：
     * - 仅排队中的任务后端允许出队；运行中/已结束后端返回 `success=false` + 说明 → 用一次性提示如实展示；
     * - 同一任务并发点击去重（`cancellingTaskIds`）；回执的 `task_state` 就地更新任务列表与对应会话行。
     */
    fun cancelTask(sessionId: String) {
        val trimmed = sessionId.trim()
        if (trimmed.isEmpty()) return
        val epoch = accountEpoch
        if (trimmed in _state.value.cancellingTaskIds) return
        _state.update {
            if (epoch != accountEpoch) it else it.copy(cancellingTaskIds = it.cancellingTaskIds + trimmed)
        }
        storeScope.launch {
            try {
                val receipt = withContext(ioDispatcher) { api.cancelTask(trimmed) }
                if (epoch != accountEpoch) return@launch
                val notice = TaskCenterModel.cancelFeedback(receipt)
                val nextState = TaskItem.TaskState.parse(receipt.taskState).takeIf { it != TaskItem.TaskState.Unknown }
                _state.update { st ->
                    st.copy(
                        taskItems = st.taskItems.map { item ->
                            if (item.sessionId != trimmed || nextState == null) item else item.copy(state = nextState)
                        },
                        sessions = st.sessions.map { row ->
                            if (row.sessionId != trimmed || nextState == null) {
                                row
                            } else {
                                row.copy(taskState = nextState.wire)
                            }
                        },
                        statusNotice = notice,
                    )
                }
                _notices.tryEmit(notice)
            } catch (e: ApiError.Unauthorized) {
                handleAuthExpired(epoch)
            } catch (e: ApiError.AccessVerificationRequired) {
                if (epoch == accountEpoch) {
                    _state.update {
                        it.copy(
                            taskError = ErrorCopy.ACCESS_VERIFICATION_REQUIRED,
                            needsAccessVerification = true,
                        )
                    }
                }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                if (epoch == accountEpoch) _state.update { it.copy(taskError = taskActionError(e)) }
            } finally {
                _state.update {
                    if (epoch != accountEpoch) it else it.copy(cancellingTaskIds = it.cancellingTaskIds - trimmed)
                }
            }
        }
    }

    /** 取消/提交任务失败的可读文案：优先取后端 `HttpError` 的 `detail`，否则通用映射。 */
    private fun taskActionError(e: Throwable): String {
        if (e is ApiError.Http) {
            val detail = runCatching {
                val root = FachuanJson.parseToJsonElement(e.body)
                if (root is JsonObject) (root["detail"] as? JsonPrimitive)?.content else null
            }.getOrNull()
            if (!detail.isNullOrBlank()) return detail
        }
        return friendlyError(e)
    }

    /**
     * 提交一个后台任务（X1，`POST /agent/tasks`）：立即返回受理回执，agent 在后台跑。
     * 只走任务式运行（无 SSE），高危工具挂起等离线审批（`GET /approvals/pending`）。
     */
    fun submitBackgroundTask(text: String, scope: SessionScope = _state.value.scope): Boolean {
        val message = text.trim()
        if (message.isEmpty()) return false
        val epoch = accountEpoch
        val caseId = scope.refId?.takeIf { scope.kind == SessionScope.Kind.Case && it > 0 }
        val contractId = scope.refId?.takeIf { scope.kind == SessionScope.Kind.Contract && it > 0 }
        storeScope.launch {
            try {
                val receipt = withContext(ioDispatcher) {
                    api.submitTask(
                        message = message,
                        title = message.take(30),
                        caseId = caseId,
                        contractId = contractId,
                        botId = null,
                    )
                }
                if (epoch != accountEpoch) return@launch
                val item = TaskItem(
                    sessionId = receipt.sessionId,
                    taskId = receipt.taskId,
                    title = receipt.title.ifBlank { message.take(30) },
                    state = TaskItem.TaskState.parse(receipt.taskState),
                    scopeName = scope.title,
                )
                if (item.sessionId.isNotBlank()) {
                    _state.update { st ->
                        st.copy(
                            taskItems = TaskCenterModel.merge(st.taskItems, item),
                            taskError = null,
                            statusNotice = "已提交后台任务",
                        )
                    }
                    _notices.tryEmit("已提交后台任务")
                }
            } catch (e: ApiError.Unauthorized) {
                handleAuthExpired(epoch)
            } catch (e: ApiError.AccessVerificationRequired) {
                if (epoch == accountEpoch) {
                    _state.update {
                        it.copy(taskError = ErrorCopy.ACCESS_VERIFICATION_REQUIRED, needsAccessVerification = true)
                    }
                }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                if (epoch == accountEpoch) {
                    _state.update { it.copy(taskError = taskActionError(e)) }
                    _notices.tryEmit(taskActionError(e))
                }
            }
        }
        return true
    }

    /** 加载某会话派出的子任务（X1，`GET /agent/sessions/{id}/subtasks`）。 */
    fun loadSubtasks(sessionId: String) {
        val id = sessionId.trim()
        if (id.isEmpty()) return
        val epoch = accountEpoch
        storeScope.launch {
            try {
                val subtasks = withContext(ioDispatcher) { api.listSubtasks(id) }
                if (epoch != accountEpoch) return@launch
                _state.update { it.copy(subtasksBySession = it.subtasksBySession + (id to subtasks)) }
            } catch (e: ApiError.Unauthorized) {
                handleAuthExpired(epoch)
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                // 子任务清单是辅助信息，失败不打断任务中心
            }
        }
    }

    /** 加载某会话「后台还有什么在跑」（X1，`GET /agent/sessions/{id}/background`）。 */
    fun loadSessionBackground(sessionId: String) {
        val id = sessionId.trim()
        if (id.isEmpty()) return
        val epoch = accountEpoch
        storeScope.launch {
            try {
                val background = withContext(ioDispatcher) { api.sessionBackground(id) }
                if (epoch != accountEpoch) return@launch
                _state.update { it.copy(backgroundBySession = it.backgroundBySession + (id to background)) }
            } catch (e: ApiError.Unauthorized) {
                handleAuthExpired(epoch)
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
            }
        }
    }

    /** 通知点击后请 Bot 待办区把首张审批/提问卡滚入视野（一次性信号，自增 nonce）。 */
    fun requestPendingFocus() {
        _state.update { it.copy(pendingFocusNonce = it.pendingFocusNonce + 1) }
    }

    // ── 用量（X5） ──────────────────────────────────────────────────

    /** 加载用量汇总 + 近 N 天趋势 + 按模型分布（X5，`/agent/usage*`）。 */
    fun loadUsageSummary(days: Int = 30) {
        val epoch = accountEpoch
        storeScope.launch {
            if (epoch != accountEpoch) return@launch
            _state.update { if (epoch != accountEpoch) it else it.copy(usageLoading = true, usageError = null) }
            try {
                val summary = withContext(ioDispatcher) { api.agentUsage(days) }
                if (epoch != accountEpoch) return@launch
                val daily = withContext(ioDispatcher) { bestEffort { api.usageDaily(days) } }.orEmpty()
                val byModel = withContext(ioDispatcher) { bestEffort { api.usageByModel(days) } }.orEmpty()
                if (epoch != accountEpoch) return@launch
                _state.update {
                    it.copy(
                        usageSummary = summary,
                        usageDaily = daily,
                        usageByModel = byModel,
                        usageLoading = false,
                        usageError = null,
                    )
                }
            } catch (e: ApiError.Unauthorized) {
                handleAuthExpired(epoch)
            } catch (e: ApiError.AccessVerificationRequired) {
                if (epoch == accountEpoch) {
                    _state.update {
                        it.copy(
                            usageLoading = false,
                            usageError = ErrorCopy.ACCESS_VERIFICATION_REQUIRED,
                            needsAccessVerification = true,
                        )
                    }
                }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                if (epoch ==
                    accountEpoch
                ) {
                    _state.update { it.copy(usageLoading = false, usageError = friendlyError(e)) }
                }
            }
        }
    }

    // ── @ 引用 / 技能数据面（X3） ─────────────────────────────────

    /**
     * 加载当前归属（案件 / 合同）绑定文件夹第一层条目，作为 `@` 引用候选（X3 数据面）。
     * 通用对话或还没选归属时清空候选；回包只在归属仍是同一案件/合同时才落状态。
     */
    fun loadScopeFolderEntries(scope: SessionScope = _state.value.scope, subpath: String = "") {
        val epoch = accountEpoch
        val kind = scope.kind
        val refId = scope.refId
        if (kind == SessionScope.Kind.Chat || refId == null || refId <= 0) {
            _state.update { if (epoch != accountEpoch) it else it.copy(folderEntries = emptyList()) }
            return
        }
        storeScope.launch {
            try {
                val page = withContext(ioDispatcher) {
                    if (kind == SessionScope.Kind.Case) {
                        api.caseFolderEntries(refId, subpath)
                    } else {
                        api.contractFolderEntries(refId, subpath)
                    }
                }
                if (epoch != accountEpoch) return@launch
                val current = _state.value.scope
                if (current.kind == kind && current.refId == refId) {
                    _state.update { it.copy(folderEntries = page.candidates()) }
                }
            } catch (e: ApiError.Unauthorized) {
                handleAuthExpired(epoch)
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                // 候选缺失不阻塞对话；UI 仍可用案件/合同自身作为引用目标
            }
        }
    }

    /** 加载 `/` 技能候选（X3 数据面，`GET /agent/skills`）：只留已启用且未被遮蔽的条目。 */
    fun loadSkills(scope: String = "all") {
        val epoch = accountEpoch
        storeScope.launch {
            try {
                val list = withContext(ioDispatcher) { api.listSkills(scope) }
                if (epoch != accountEpoch) return@launch
                _state.update { it.copy(skills = list.filter { skill -> skill.selectable }) }
            } catch (e: ApiError.Unauthorized) {
                handleAuthExpired(epoch)
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
            }
        }
    }

    // ── 后端/模型/思考档位 ──────────────────────────────────────────────

    /** 建会话在途冻结的专业 Bot 收件人槽（发送那一刻写入，`createSessionForDraft` 消费）。 */
    @Volatile
    private var frozenCreationBotId: String? = null

    private fun normalizeBotId(botId: String?): String? = botId?.trim()?.takeIf { it.isNotEmpty() }

    /** `GET /agent/bots`：拉专业 Bot 清单（失败静默保留旧值；epoch 变了丢弃迟到结果）。 */
    fun loadBots() {
        val epoch = accountEpoch
        storeScope.launch {
            try {
                val bots = withContext(ioDispatcher) { api.fetchBots() }
                if (epoch != accountEpoch) return@launch
                _state.update { it.copy(bots = bots) }
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
            }
        }
    }

    /**
     * 点选专业 Bot（对齐 Apple `CopilotScreen.onSelectBot` + `botSelectionPlan`）：
     * - 流式/有在飞回答 → 报错拒绝（不改状态）；
     * - 带范围 Bot → 切到该范围新草稿；全局 Bot 停在已建会话 → 按当前归属开新稿；新对话只写槽；
     * - 先同步 Bot 指定的后端/模型（不改收件人槽），再写 selectedBotId（newLocalDraft 会清槽）。
     */
    fun selectBot(bot: AgentBot) {
        val state = _state.value
        if (state.streaming || synchronized(runLock) { activeRuns.isNotEmpty() || currentRun != null }) {
            setViewError(currentViewKey, accountEpoch, "请等本轮结束再切换专业 Bot")
            return
        }
        val plan: BotSelectionPlan = botSelectionPlan(bot, state.currentSessionId, state.scope)
        val draftScope = plan.startDraftScope
        if (draftScope != null) {
            newLocalDraft(draftScope)
        }
        val kind = bot.agentKind.trim()
        if (kind.isNotEmpty()) selectBackend(kind)
        val model = bot.model.trim()
        if (model.isNotEmpty()) selectModel(model)
        _state.update { it.copy(selectedBotId = plan.botId) }
    }

    fun loadBackends() {
        val epoch = accountEpoch
        storeScope.launch {
            try {
                val backends = withContext(ioDispatcher) { api.fetchBackends() }
                if (epoch != accountEpoch) return@launch
                val selected = _state.value.selectedBackend ?: backends.firstOrNull { it.available }?.kind
                _state.update {
                    it.copy(
                        backends = backends,
                        selectedBackend = selected,
                        selectedModel =
                        it.selectedModel ?: backends.firstOrNull { b -> b.kind == selected }?.defaultModel,
                    )
                }
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
            }
        }
    }

    fun selectBackend(kind: String) {
        val backend = _state.value.backends.firstOrNull { it.kind == kind }
        _state.update {
            val levels = backend?.thinkingLevels.orEmpty()
            // 切后端时把不在新后端白名单里的思考档位清空（D-16；否则网关可能 400）。
            val thinking = if (levels.isNotEmpty() && it.selectedThinkingLevel.isNotEmpty() &&
                !levels.contains(it.selectedThinkingLevel)
            ) {
                ""
            } else {
                it.selectedThinkingLevel
            }
            it.copy(
                selectedBackend = kind,
                selectedModel = backend?.defaultModel,
                selectedThinkingLevel = thinking,
                // 单栏选定后端 → 退出多专家合议，避免「点了单选却仍发多栏」的歧义。
                selectedAgentKinds = emptyList(),
            )
        }
    }

    fun selectModel(model: String?) = _state.update { it.copy(selectedModel = model) }

    // ── 多专家合议（L1）：≤5 栏，首栏为主栏 ─────────────────────────────

    /** 切换某个后端是否加入合议（满 5 栏时拒绝并提示，不静默截断）。 */
    fun toggleAgentKind(kind: String): Boolean {
        val st = _state.value
        val cleaned = kind.trim()
        val seed = if (
            st.selectedAgentKinds.isEmpty() && cleaned.isNotEmpty() && cleaned != st.selectedBackend &&
            !st.selectedBackend.isNullOrBlank() &&
            st.backends.firstOrNull { it.kind == st.selectedBackend }?.available != false
        ) {
            listOf(st.selectedBackend!!)
        } else {
            st.selectedAgentKinds
        }
        val result = AgentCouncilPolicy.toggle(seed, kind)
        if (result.rejectedByLimit) {
            showNotice("多专家合议最多 ${AgentCouncilPolicy.MAX_LANES} 栏，请先取消一个")
            return false
        }
        if (result.changed) {
            _state.update { st ->
                // 首栏为主栏：主栏后端与 `selectedBackend` 对齐（模型/思考档跟随主栏）。
                val primary = result.kinds.firstOrNull()
                if (primary != null && primary != st.selectedBackend) {
                    val backend = st.backends.firstOrNull { it.kind == primary }
                    st.copy(
                        selectedAgentKinds = result.kinds,
                        selectedBackend = primary,
                        selectedModel = backend?.defaultModel,
                        selectedThinkingLevel = "",
                    )
                } else {
                    st.copy(selectedAgentKinds = result.kinds)
                }
            }
        }
        return result.changed
    }

    fun clearAgentKinds() = _state.update { it.copy(selectedAgentKinds = emptyList()) }

    /**
     * 打开历史用户消息附件（X4）：IO 下载 `GET /agent/sessions/{id}/attachments/{aid}/download`，
     * 按魔数/文件名判定预览类型后放 `historyAttachmentPreview` 供 UI 展示；失败给可读提示。
     */
    fun openHistoryAttachment(sessionId: String, attachmentId: String, filename: String = "") {
        if (sessionId.isBlank() || attachmentId.isBlank()) return
        val epoch = accountEpoch
        if (_state.value.historyAttachmentLoadingId != null) return
        _state.update { it.copy(historyAttachmentLoadingId = attachmentId) }
        storeScope.launch {
            try {
                val bytes = withContext(ioDispatcher) { api.downloadAttachment(sessionId, attachmentId) }
                if (epoch != accountEpoch) return@launch
                if (bytes.isEmpty()) {
                    _state.update { it.copy(historyAttachmentLoadingId = null) }
                    showNotice("附件为空或已失效")
                    return@launch
                }
                val name = filename.takeIf { it.isNotBlank() } ?: "附件"
                val kind = AttachmentIntakePolicy.previewKind(name, bytes)
                _state.update {
                    it.copy(
                        historyAttachmentLoadingId = null,
                        historyAttachmentPreview = HistoryAttachmentPreview(name, bytes, kind),
                    )
                }
            } catch (e: ApiError.Unauthorized) {
                _state.update { it.copy(historyAttachmentLoadingId = null) }
                handleAuthExpired(epoch)
            } catch (e: CancellationException) {
                _state.update { it.copy(historyAttachmentLoadingId = null) }
                throw e
            } catch (e: Exception) {
                if (epoch != accountEpoch) return@launch
                _state.update { it.copy(historyAttachmentLoadingId = null) }
                showNotice(if (e is ApiError.Http && e.status == 404) "附件不存在或已失效" else friendlyError(e))
            }
        }
    }

    fun clearHistoryAttachmentPreview() = _state.update { it.copy(historyAttachmentPreview = null) }

    /** 思考强度：若当前后端已返回显式白名单，忽略不在白名单内的档位（D-16，与 Apple 同口径）。 */
    fun selectThinkingLevel(level: String) {
        val backend = _state.value.backends.firstOrNull { it.kind == _state.value.selectedBackend }
        val levels = backend?.thinkingLevels.orEmpty()
        if (level.isNotEmpty() && levels.isNotEmpty() && !levels.contains(level)) return
        _state.update { it.copy(selectedThinkingLevel = level) }
    }

    // ── Web 桥与导航回调（REVIEW §5） ──────────────────────────────────

    fun currentAccessToken(): String? = auth.currentTokens()?.access
    fun currentRefreshToken(): String? = auth.currentTokens()?.refresh

    /**
     * Web 端更新 token：保存后必须经 `/organization/me` 校验账号；换号走 [bindAccount] 清旧状态，
     * 校验失败不再保留旧账号状态（D-01：Web 换 token 后跨账号泄漏）。
     */
    fun onWebTokenUpdate(access: String, refresh: String) {
        if (access.isBlank() || refresh.isBlank()) return
        if (access.length > MAX_TOKEN_LEN || refresh.length > MAX_TOKEN_LEN) return
        if (access.count { it == '.' } != 2) return
        val epoch = accountEpoch
        storeScope.launch(start = CoroutineStart.LAZY) {
            cleanupJob?.join()
            if (epoch != accountEpoch) return@launch
            val current = auth.currentTokens()
            if (current != null && current.access == access && current.refresh == refresh) return@launch
            withContext(ioDispatcher) { runCatching { auth.save(TokenPair(access, refresh)) } }
            if (epoch != accountEpoch) return@launch
            val validated = runCatching { auth.restoreSession() }.getOrNull()
            if (epoch != accountEpoch) return@launch
            if (validated == null) {
                handleAuthExpired(epoch)
                return@launch
            }
            val newRawIdentity = validated.id?.toString() ?: "u:${validated.username}"
            val newAccount = AccountNamespace.fromAccountId(newRawIdentity).value
            val sameAccount = _state.value.accountId == newAccount ||
                (
                    validated.id == null && _state.value.user?.id == null &&
                        _state.value.user?.username == validated.username &&
                        _state.value.accountId != null
                    )
            if (sameAccount) {
                _state.update { it.copy(user = validated, tokenVersion = it.tokenVersion + 1, loggedOutByAuth = false) }
            } else {
                bindAccount(validated)
            }
        }.also { it.start() }
    }

    fun onWebLogout() {
        beginLogout(expired = true)
    }

    fun onWebRefreshRequest(id: String) {
        val epoch = accountEpoch
        storeScope.launch {
            try {
                val pair = withContext(ioDispatcher) { auth.refreshTokens() }
                if (epoch == accountEpoch) {
                    _state.update { it.copy(tokenVersion = it.tokenVersion + 1) }
                }
                _webRefreshEvents.tryEmit(WebRefreshResult(id, pair.access, pair.refresh, null))
            } catch (e: ApiError.Unauthorized) {
                handleAuthExpired(epoch)
                _webRefreshEvents.tryEmit(WebRefreshResult(id, null, null, "refresh failed"))
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                _webRefreshEvents.tryEmit(WebRefreshResult(id, null, null, "refresh failed"))
            }
        }
    }

    fun onWebDownload(envelope: DownloadEnvelope) {
        _state.update { it.copy(pendingDownload = envelope) }
    }

    fun consumePendingDownload(): DownloadEnvelope? {
        val current = _state.value.pendingDownload
        if (current != null) _state.update { it.copy(pendingDownload = null) }
        return current
    }

    fun requestBotTab() {
        _state.update { it.copy(pendingTab = "bot") }
    }

    fun consumePendingTab(): String? {
        val tab = _state.value.pendingTab
        if (tab != null) _state.update { it.copy(pendingTab = null) }
        return tab
    }

    fun openWebPath(path: String) {
        _state.update { it.copy(pendingWebPath = path, pendingTab = "web") }
    }

    fun consumePendingWebPath(): String? {
        val path = _state.value.pendingWebPath
        if (path != null) _state.update { it.copy(pendingWebPath = null) }
        return path
    }

    fun openExternal(url: String) {
        _state.update { it.copy(pendingExternalUrl = url) }
    }

    fun consumeExternalUrl(): String? {
        val url = _state.value.pendingExternalUrl
        if (url != null) _state.update { it.copy(pendingExternalUrl = null) }
        return url
    }

    fun showNotice(message: String) {
        _notices.tryEmit(message)
        _state.update { it.copy(statusNotice = message) }
    }

    fun consumeNotice(): String? {
        val msg = _state.value.statusNotice
        if (msg != null) _state.update { it.copy(statusNotice = null) }
        return msg
    }

    fun clearError() {
        val epoch = accountEpoch
        synchronized(viewLock) {
            if (epoch != accountEpoch) return
            val view = views.getOrPut(currentViewKey) { SessionRuntimeView() }
            view.errorMessage = null
            _state.update { it.copy(errorMessage = null) }
        }
    }

    /** 同键重试提交后的失败发送：复用原冻结快照与原 idempotencyKey（不自动重试建会话/duplicate）。 */
    fun retryFailedSend(snapshotId: String): Boolean {
        val book = draftBook ?: return false
        val epoch = accountEpoch
        val state = _state.value
        if (state.streaming || synchronized(runLock) { activeRuns.isNotEmpty() || currentRun != null }) {
            setViewError(currentViewKey, epoch, "请等待当前回答结束")
            return false
        }
        val snapshot = book.outbox.firstOrNull { it.id == snapshotId && it.draft.key == book.currentKey }
        if (snapshot == null) {
            setViewError(currentViewKey, epoch, "找不到可重试的发送")
            return false
        }
        val sessionId = snapshot.draft.key.sessionId
        if (sessionId == null) {
            setViewError(currentViewKey, epoch, "未确认会话是否已创建，请先核对会话列表后再重新发送（不会自动重试新建）")
            return false
        }
        if (!snapshot.draft.key.matches(snapshot.scope)) {
            setViewError(currentViewKey, epoch, "快照归属与当前编辑区不一致，无法重试")
            return false
        }
        val body = synchronized(runLock) { sentWireBodies[snapshot.id] }
            ?: if (snapshot.draft.attachments.isEmpty()) {
                runCatching { OutgoingBuilder.message(snapshot, emptyMap()) }.getOrNull()
            } else {
                null
            }
        if (body == null) {
            setViewError(currentViewKey, epoch, "附件需重新选择后才能重试，请先取回原稿")
            return false
        }
        if (!book.resume(snapshot)) {
            setViewError(currentViewKey, epoch, "该发送不可重试")
            return false
        }
        val viewKey = viewKeyForSession(sessionId)
        val oldBubbles = synchronized(runLock) { failedRunBubbles.remove(snapshot.id) }.orEmpty()
        val run = SessionRun(
            id = UUID.randomUUID().toString(),
            agents = snapshot.agents.ifEmpty { listOf(AgentSpec("pi")) },
            multi = snapshot.agents.size > 1,
        )
        run.phase = RunPhase.Submitting
        run.sessionId = sessionId
        run.snapshot = snapshot
        val bubbleId = UUID.randomUUID().toString()
        val userBubbleId = UUID.randomUUID().toString()
        val laneBubbles = buildAssistantBubbles(run, run.agents, bubbleId, snapshot.id, state.selectedBackend)
        val userBubble = Transcript.userBubble(userBubbleId, OutgoingBuilder.base(snapshot)).copy(
            localTurn = run.id,
            sendSnapshotId = snapshot.id,
        )
        synchronized(runLock) {
            registerRunLocked(run, viewKey, book, epoch)
            runUserBubbles[run] = userBubbleId
            activeRuns.add(run)
            currentRun = run
        }
        synchronized(viewLock) {
            if (epoch != accountEpoch) return false
            val view = views.getOrPut(viewKey) { SessionRuntimeView() }
            view.messages = view.messages.filterNot { it.id in oldBubbles } + userBubble + laneBubbles
            view.errorMessage = null
            if (viewKey == currentViewKey) projectLocked(epoch)
            syncDraftStateLocked(epoch, book)
        }
        val job = storeScope.launch(start = CoroutineStart.LAZY) {
            executeSend(book, snapshot, run, bubbleId, sessionId, viewKey, prebuiltBody = body)
        }
        activeSendJob = job
        job.start()
        return true
    }

    /** 取回未确认/失败发送的原稿到当前编辑区（DraftBook.recover → 编辑区非空时拒绝）。 */
    fun recoverFailedSend(snapshotId: String): Boolean {
        val book = draftBook ?: return false
        val epoch = accountEpoch
        if (!book.current.isEmpty) {
            setViewError(currentViewKey, epoch, "输入框已有新稿，请先处理新稿再取回上一稿")
            return false
        }
        val ok = runCatching { book.recover(snapshotId) }.getOrDefault(false)
        if (!ok) {
            setViewError(currentViewKey, epoch, "无法取回原稿")
            return false
        }
        synchronized(viewLock) {
            if (epoch != accountEpoch) return false
            runLocked { sentWireBodies.remove(snapshotId) }
            runLocked { sentAttachmentRefs.remove(snapshotId) }
            synchronized(runLock) { failedRunBubbles.remove(snapshotId) }
            syncDraftStateLocked(epoch, book)
            val view = views.getOrPut(currentViewKey) { SessionRuntimeView() }
            view.errorMessage = null
            projectLocked(epoch)
        }
        return true
    }

    fun compactContext() {
        val current = _state.value
        val sessionId = current.currentSessionId ?: return
        val epoch = accountEpoch
        val viewKey = currentViewKey
        if (current.isCompacting || current.streaming) return
        synchronized(viewLock) {
            if (epoch != accountEpoch) return
            views.getOrPut(viewKey) { SessionRuntimeView() }.compacting = true
            projectLocked(epoch)
        }
        storeScope.launch {
            try {
                val receipt = withContext(ioDispatcher) { api.compact(sessionId) }
                if (epoch != accountEpoch) return@launch
                if (receipt.compacted) {
                    synchronized(viewLock) {
                        if (epoch != accountEpoch) return@launch
                        val view = views.getOrPut(viewKey) { SessionRuntimeView() }
                        view.contextUsage = ContextUsage(
                            used = receipt.contextUsedTokens ?: view.contextUsage?.used,
                            total = receipt.contextTotalTokens ?: view.contextUsage?.total,
                        )
                        if (viewKey == currentViewKey) projectLocked(epoch)
                    }
                    // N-R3-05：压缩成功也给 Snackbar（低水位时徽标变化太小，用户不确定是否成功）。
                    if (epoch == accountEpoch) {
                        val notice = receipt.contextUsedTokens?.let { "已压缩上下文，新上下文约 $it tokens" }
                            ?: "已压缩上下文"
                        _notices.tryEmit(notice)
                        _state.update { if (epoch != accountEpoch) it else it.copy(statusNotice = notice) }
                    }
                } else {
                    val notice = "会话还没有对话历史，无需压缩"
                    if (epoch == accountEpoch) _notices.tryEmit(notice)
                    _state.update {
                        if (epoch != accountEpoch) it else it.copy(statusNotice = notice)
                    }
                }
            } catch (e: ApiError.Unauthorized) {
                handleAuthExpired(epoch)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                if (epoch == accountEpoch) setViewError(viewKey, epoch, ErrorCopy.compactError(e))
            } finally {
                if (epoch == accountEpoch) {
                    synchronized(viewLock) {
                        views.getOrPut(viewKey) { SessionRuntimeView() }.compacting = false
                        if (viewKey == currentViewKey && epoch == accountEpoch) projectLocked(epoch)
                    }
                }
            }
        }
    }

    fun refreshStats() {
        val sessionId = _state.value.currentSessionId ?: return
        val viewKey = currentViewKey
        val epoch = accountEpoch
        storeScope.launch { refreshStatsFor(sessionId, viewKey, epoch) }
    }

    private suspend fun refreshStatsFor(sessionId: String, viewKey: String, epoch: Long) {
        val seq = synchronized(viewLock) {
            val next = (statsNonce[sessionId] ?: 0L) + 1
            statsNonce[sessionId] = next
            next
        }
        val stats: SessionStats = try {
            withContext(ioDispatcher) { api.sessionStats(sessionId) }
        } catch (e: ApiError.Unauthorized) {
            handleAuthExpired(epoch)
            return
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            return
        }
        if (epoch != accountEpoch) return
        synchronized(viewLock) {
            if (epoch != accountEpoch) return
            if (statsNonce[sessionId] != seq) return
            val view = views.getOrPut(viewKey) { SessionRuntimeView() }
            view.contextUsage = ContextUsage(
                used = stats.contextUsedTokens ?: view.contextUsage?.used,
                total = stats.contextTotalTokens ?: view.contextUsage?.total,
                inputTokens = stats.inputTokens,
                outputTokens = stats.outputTokens,
                cacheReadTokens = stats.cacheReadTokens,
                cacheWriteTokens = stats.cacheWriteTokens,
            )
            if (viewKey == currentViewKey) projectLocked(epoch)
        }
    }

    // ── 内部：视图投影与草稿同步 ─────────────────────────────────────────

    private fun viewKeyForSession(sessionId: String): String = "session:$sessionId"

    private fun viewKeyForDraft(key: DraftKey): String =
        "draft:${key.localId ?: "${key.kind?.wire}:${key.refId}:${key.sessionId.orEmpty()}"}"

    private fun projectLocked(epoch: Long, preserveMocks: Boolean = false) {
        if (epoch != accountEpoch) return
        val state = _state.value
        if (state.accountId == null || state.loggedOutByAuth) return
        val view = views.getOrPut(currentViewKey) { SessionRuntimeView() }
        val streaming = isStreamingViewLocked(currentViewKey)
        val projected = state.copy(
            messages = view.messages,
            approvals = view.approvals,
            questions = view.questions,
            contextUsage = view.contextUsage,
            loadingHistory = view.loadingHistory,
            hasMoreHistory = view.hasMoreHistory,
            loadingMoreHistory = view.loadingMoreHistory,
            streaming = streaming,
            errorMessage = view.errorMessage,
            offline = view.offline,
            isCompacting = view.compacting,
            lastEventId = view.lastEventId,
        )
        _state.update { prev ->
            if (epoch != accountEpoch) {
                prev
            } else if (preserveMocks) {
                appDebugBridge.preserveDebugMocks(prev, projected)
            } else {
                projected
            }
        }
    }

    private fun syncDraftStateLocked(epoch: Long, book: DraftBook) {
        if (epoch != accountEpoch) return
        if (draftBook !== book) return
        val recoverable = runCatching { book.recoverable }.getOrDefault(emptyList())
        _state.update { it.copy(draft = book.current, recoverableSends = recoverable) }
    }

    private fun setViewError(viewKey: String, epoch: Long, message: String?) {
        if (epoch != accountEpoch) return
        synchronized(viewLock) {
            if (epoch != accountEpoch) return
            val view = views.getOrPut(viewKey) { SessionRuntimeView() }
            view.errorMessage = message
            if (viewKey == currentViewKey) projectLocked(epoch)
        }
    }

    private inline fun runLocked(block: () -> Unit) {
        synchronized(runLock) { block() }
    }

    private inline fun <T> withRunLock(block: () -> T): T = synchronized(runLock) { block() }

    /** 仅限同模块 `src/debug/` 调试工具与单测使用：注入/清理本地界面状态。 */
    internal fun debugUpdateState(transform: (BotUiState) -> BotUiState) {
        synchronized(viewLock) {
            val before = _state.value
            val next = transform(before)
            val view = views.getOrPut(currentViewKey) { SessionRuntimeView() }
            if (next.messages != before.messages) view.messages = next.messages
            if (next.approvals != before.approvals) view.approvals = next.approvals
            if (next.questions != before.questions) view.questions = next.questions
            if (next.contextUsage != before.contextUsage) view.contextUsage = next.contextUsage
            if (next.errorMessage != before.errorMessage) view.errorMessage = next.errorMessage
            if (next.offline != before.offline) view.offline = next.offline
            _state.value = next
            if (!next.statusNotice.isNullOrBlank() && next.statusNotice != before.statusNotice) {
                _notices.tryEmit(next.statusNotice)
            }
        }
    }

    /** 仅限同模块 `src/debug/` 调试工具使用：按需清理 Room 缓存与当前账号草稿。 */
    internal suspend fun debugClearCaches(clearRoom: Boolean, clearDrafts: Boolean) {
        if (clearRoom) {
            runCatching { withContext(ioDispatcher) { sessionCache?.clearAll() } }
        }
        if (clearDrafts) {
            val account = bookAccount()
            runCatching {
                withContext(ioDispatcher) {
                    draftQueue.flushNow()
                    draftQueue.wipeNow(account)
                }
            }
        }
    }

    /**
     * 仅限同模块 `src/debug/` 调试工具使用：把当前 access token 替换为已过期占位 JWT
     * （保留真实 refresh token），使下一次 API / Web 刷新真实走通单飞刷新链路。
     */
    internal suspend fun debugExpireAccessToken(): Boolean {
        val current = auth.currentTokens() ?: return false
        auth.save(TokenPair(access = DEBUG_EXPIRED_JWT, refresh = current.refresh))
        _state.update { it.copy(tokenVersion = it.tokenVersion + 1) }
        return true
    }

    private fun BotUiState.selectedAgents(): List<AgentSpec> {
        val kinds = AgentCouncilPolicy.clamp(selectedAgentKinds)
        if (kinds.isNotEmpty()) {
            // 多专家合议（L1）：每栏一个 AgentSpec；首栏沿用当前单选模型/思考档（主栏），副栏走各自默认。
            return kinds.mapIndexed { index, kind ->
                if (index == 0) {
                    AgentSpec(
                        kind = kind,
                        model = selectedModel?.takeIf { it.isNotEmpty() },
                        thinkingLevel = selectedThinkingLevel.takeIf { it.isNotEmpty() },
                    )
                } else {
                    val backend = backends.firstOrNull { it.kind == kind }
                    AgentSpec(
                        kind = kind,
                        model = backend?.defaultModel?.takeIf { it.isNotEmpty() },
                        thinkingLevel = null,
                    )
                }
            }
        }
        val kind = selectedBackend ?: return emptyList()
        return listOf(
            AgentSpec(
                kind = kind,
                model = selectedModel?.takeIf { it.isNotEmpty() },
                thinkingLevel = selectedThinkingLevel.takeIf { it.isNotEmpty() },
            ),
        )
    }

    internal fun debugSelectedAgents(): List<AgentSpec> = _state.value.selectedAgents()

    private fun bookAccount(): String = _state.value.accountId ?: AccountNamespace.fromAccountId("anon").value

    /**
     * `error` 帧的用户可见文案。ErrorCopy 未覆盖的 code（含 `unknown`）或服务端把 code 直接当 message
     * 回传时给固定中文兜底，避免气泡停「正在思考…」且无任何提示（真机 F-01）。
     */
    private fun errorText(event: AgentStreamEvent): String? {
        val text = runCatching { ErrorCopy.streamErrorText(event) }.getOrNull()?.trim().orEmpty()
        return text.ifEmpty { ErrorCopy.STREAM_FAILED }
    }

    private fun friendlyError(e: Throwable): String = ErrorCopy.forSession(e)

    companion object {
        private const val HISTORY_PAGE_SIZE = 200
        private const val MAX_TOKEN_LEN = 8192
        private const val DEBUG_MOCK_PREFIX = "debug-mock-"
        internal const val DUPLICATE_NO_ANSWER_TEXT =
            "本轮此前已提交，但服务端未产出回答；请重新发送新问题"

        // 仅用于 Debug 触发 JwtExpiry.isExpired()：header={"alg":"HS256"}, payload={"exp":1}；占位串非真实凭证
        private const val DEBUG_EXPIRED_JWT = "eyJhbGciOiJIUzI1NiJ9.eyJleHAiOjF9.debug" // pragma: allowlist secret
    }
}

/**
 * 草稿存储写队列：`DraftBook.flush()` 在主线程只做内存状态变更 + 序列化，把加密/fsync
 * 交给单写者 IO 线程；同一账号的多次写合并为最新字节（后写覆盖先写）。读/清空先 drain
 * 队列，避免 `bindAccount` 读到旧档案或 `logout` 的 wipe 被迟到写重新建文件。
 */
internal class QueuedDraftStorage(private val delegate: DraftStorage) : DraftStorage {
    private val executor = Executors.newSingleThreadExecutor { runnable ->
        Thread(runnable, "fachuan-draft-writer").apply { isDaemon = true }
    }
    private val pending = ConcurrentHashMap<String, ByteArray>()
    private val scheduled = AtomicBoolean(false)

    override fun write(accountId: String, data: ByteArray) {
        pending[accountId] = data
        scheduleDrain()
    }

    private fun scheduleDrain() {
        if (!scheduled.compareAndSet(false, true)) return
        try {
            executor.execute(
                Runnable {
                    try {
                        while (true) {
                            val keys = pending.keys.toList()
                            if (keys.isEmpty()) break
                            for (key in keys) {
                                val bytes = pending.remove(key) ?: continue
                                runCatching { delegate.write(key, bytes) }
                            }
                        }
                    } finally {
                        scheduled.set(false)
                        if (pending.isNotEmpty()) scheduleDrain()
                    }
                },
            )
        } catch (_: Exception) {
            scheduled.set(false)
        }
    }

    override fun read(accountId: String): ByteArray? {
        drainNow()
        return delegate.read(accountId)
    }

    override fun wipe(accountId: String) {
        pending.remove(accountId)
        try {
            executor.execute(Runnable { runCatching { delegate.wipe(accountId) } })
        } catch (_: Exception) {
            runCatching { delegate.wipe(accountId) }
        }
    }

    fun flushNow() {
        drainNow()
    }

    fun wipeNow(accountId: String) {
        drainNow()
        pending.remove(accountId)
        try {
            executor.submit(Runnable { runCatching { delegate.wipe(accountId) } }).get()
        } catch (_: Exception) {
            runCatching { delegate.wipe(accountId) }
        }
    }

    private fun drainNow() {
        try {
            executor.submit(Runnable { }).get()
        } catch (_: Exception) {
        }
    }
}

/**
 * N-R6-03：本轮失败/未确认结束时，已排队（disposition=queued）的插话/追问未被后端消费时的
 * 用户提示。逐条列出未送达文本（单行化，超过 3 条给总数），并提示可重新发送。
 */
internal fun unsentQueuedSteersNotice(unsent: List<String>): String {
    val items = unsent.map { it.replace('\n', ' ').trim() }.filter { it.isNotEmpty() }
    val preview = if (items.size <= 3) {
        items.joinToString("；")
    } else {
        items.take(3).joinToString("；") + "；等共 ${items.size} 条"
    }
    return "本轮失败，已排队的插话/追问未送达：$preview（可重新发送）"
}
