package top.xlaw.fachuan.store

import androidx.datastore.preferences.core.edit
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.asCoroutineDispatcher
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestCoroutineScheduler
import mockwebserver3.Dispatcher
import mockwebserver3.MockResponse
import mockwebserver3.MockWebServer
import mockwebserver3.RecordedRequest
import okhttp3.Call
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import top.xlaw.fachuan.core.auth.AuthManager
import top.xlaw.fachuan.core.auth.InMemoryTokenStore
import top.xlaw.fachuan.core.auth.TokenStore
import top.xlaw.fachuan.core.model.AbortReceipt
import top.xlaw.fachuan.core.model.AgentBot
import top.xlaw.fachuan.core.model.AgentHistoryMessage
import top.xlaw.fachuan.core.model.AgentSession
import top.xlaw.fachuan.core.model.AgentSpec
import top.xlaw.fachuan.core.model.AgentStreamEvent
import top.xlaw.fachuan.core.model.ApprovalDecideResult
import top.xlaw.fachuan.core.model.AttachmentReceipt
import top.xlaw.fachuan.core.model.BackendCapabilities
import top.xlaw.fachuan.core.model.BackendOption
import top.xlaw.fachuan.core.model.BackgroundInfo
import top.xlaw.fachuan.core.model.ClearQueueReceipt
import top.xlaw.fachuan.core.model.CompactReceipt
import top.xlaw.fachuan.core.model.ContextUsage
import top.xlaw.fachuan.core.model.CopilotMessage
import top.xlaw.fachuan.core.model.FolderEntriesPage
import top.xlaw.fachuan.core.model.PendingApproval
import top.xlaw.fachuan.core.model.PendingQuestion
import top.xlaw.fachuan.core.model.QuestionAnswerItem
import top.xlaw.fachuan.core.model.QuestionAnswerReceipt
import top.xlaw.fachuan.core.model.QuestionSpec
import top.xlaw.fachuan.core.model.RatingReceipt
import top.xlaw.fachuan.core.model.RegenerateMode
import top.xlaw.fachuan.core.model.SSEFrame
import top.xlaw.fachuan.core.model.ScopeOption
import top.xlaw.fachuan.core.model.SendSnapshot
import top.xlaw.fachuan.core.model.SessionScope
import top.xlaw.fachuan.core.model.SessionStats
import top.xlaw.fachuan.core.model.SkillSummary
import top.xlaw.fachuan.core.model.SteerReceipt
import top.xlaw.fachuan.core.model.Subtask
import top.xlaw.fachuan.core.model.TaskCancelReceipt
import top.xlaw.fachuan.core.model.TaskItem
import top.xlaw.fachuan.core.model.TaskReceipt
import top.xlaw.fachuan.core.model.TaskStatus
import top.xlaw.fachuan.core.model.TokenPair
import top.xlaw.fachuan.core.model.ToolCancelReceipt
import top.xlaw.fachuan.core.model.UiActionReceipt
import top.xlaw.fachuan.core.model.UiActionRecord
import top.xlaw.fachuan.core.model.UiSnapshotReceipt
import top.xlaw.fachuan.core.model.UsageByModelRow
import top.xlaw.fachuan.core.model.UsageDailyRow
import top.xlaw.fachuan.core.model.UsageSummary
import top.xlaw.fachuan.core.net.ApiError
import top.xlaw.fachuan.core.net.ErrorCopy
import top.xlaw.fachuan.core.security.AesGcmCryptoProvider
import top.xlaw.fachuan.core.state.InMemoryDraftStorage
import top.xlaw.fachuan.core.state.RunRegistry
import top.xlaw.fachuan.data.cache.CachedMessageEntity
import top.xlaw.fachuan.data.cache.CachedSessionEntity
import top.xlaw.fachuan.data.cache.LEGACY_CACHE_ACCOUNT_ID
import top.xlaw.fachuan.data.cache.SessionCacheDao
import top.xlaw.fachuan.data.cache.SessionCacheRepository
import top.xlaw.fachuan.data.settings.SessionOrganization
import top.xlaw.fachuan.data.settings.SettingsStore
import top.xlaw.fachuan.data.settings.WebViewPlatformState
import top.xlaw.fachuan.ui.bot.BotShortcut
import top.xlaw.fachuan.ui.bot.botShortcutFor
import top.xlaw.fachuan.ui.bot.messageProcessLine
import java.io.IOException
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicReference

/** 确定性假 API：所有方法同步执行，测试通过 var 钩子注入返回/异常/阻塞门。 */
private class FakeApi : SessionApi {
    @Volatile
    var sessions: List<AgentSession> = emptyList()

    @Volatile
    var listSessionsImpl: (() -> List<AgentSession>)? = null

    @Volatile
    var createSessionImpl: ((String, String?, SessionScope) -> AgentSession)? = null

    @Volatile
    var createSession4Impl: ((String, String?, SessionScope, String?) -> AgentSession)? = null

    @Volatile
    var fetchBotsImpl: (() -> List<AgentBot>)? = null

    val createSessionBotCalls: MutableList<String?> = CopyOnWriteArrayList()
    val history: MutableMap<String, List<AgentHistoryMessage>> = java.util.concurrent.ConcurrentHashMap()

    @Volatile
    var historyImpl: ((String, Int, Int?) -> List<AgentHistoryMessage>)? = null
    val replay: MutableMap<String, List<AgentStreamEvent>> = java.util.concurrent.ConcurrentHashMap()

    @Volatile
    var replayImpl: ((String, Long) -> List<AgentStreamEvent>)? = null

    @Volatile
    var abortImpl: ((String) -> AbortReceipt)? = null
    var abortCalls: MutableList<String> = CopyOnWriteArrayList()

    @Volatile
    var deleteImpl: ((String) -> Boolean)? = null

    @Volatile
    var statsImpl: ((String) -> SessionStats)? = null

    @Volatile
    var compactImpl: ((String) -> CompactReceipt)? = null

    @Volatile
    var decideImpl: ((String, Boolean, String) -> ApprovalDecideResult)? = null

    @Volatile
    var answerImpl: ((String, List<QuestionAnswerItem>, Boolean) -> QuestionAnswerReceipt)? = null

    @Volatile
    var pendingApprovalsImpl: (() -> List<PendingApproval>)? = null

    @Volatile
    var pendingQuestionsImpl: (() -> List<PendingQuestion>)? = null

    @Volatile
    var uploadImpl: ((String, String, String, ByteArray) -> AttachmentReceipt)? = null

    @Volatile
    var sendImpl: ((String, String, List<AgentSpec>?, String?, (SSEFrame) -> Unit, ((Call) -> Unit)?) -> Unit)? = null

    @Volatile
    var failSend: Throwable? = null

    @Volatile
    var regenerateImpl: (
        (
            String,
            Int,
            RegenerateMode,
            List<String>?,
            (SSEFrame) -> Unit,
            ((Call) -> Unit)?,
        ) -> Unit
    )? = null

    @Volatile
    var failRegenerate: Throwable? = null

    val regenerated = CopyOnWriteArrayList<RegeneratedCall>()

    @Volatile
    var cancelToolImpl: ((String, String) -> ToolCancelReceipt)? = null

    val cancelToolCalls = CopyOnWriteArrayList<Pair<String, String>>()

    data class RegeneratedCall(
        val sessionId: String,
        val fromMessageId: Int,
        val mode: RegenerateMode,
        val agents: List<String>?,
    )

    val sentMessages = CopyOnWriteArrayList<SentMessage>()
    val deletedSessions = CopyOnWriteArrayList<String>()
    val renamed = CopyOnWriteArrayList<Pair<String, String>>()

    data class SentMessage(
        val sessionId: String,
        val message: String,
        val agents: List<AgentSpec>?,
        val idempotencyKey: String?,
    )

    override fun listSessions(limit: Int, origin: String?, caseId: Int?, contractId: Int?): List<AgentSession> =
        listSessionsByOriginImpl?.invoke(origin) ?: listSessionsImpl?.invoke() ?: sessions

    override fun createSession(title: String, agentKind: String?, scope: SessionScope): AgentSession =
        createSessionImpl?.invoke(title, agentKind, scope)
            ?: AgentSession(
                sessionId = "sess-new-${sessions.size + 1}",
                title = title,
                origin = scope.origin,
                caseId = scope.refId.takeIf { scope.kind == SessionScope.Kind.Case },
                contractId = scope.refId.takeIf { scope.kind == SessionScope.Kind.Contract },
                agentKind = agentKind ?: "pi",
            )

    override fun createSession(title: String, agentKind: String?, scope: SessionScope, botId: String?): AgentSession {
        createSessionBotCalls.add(botId)
        createSession4Impl?.let { return it(title, agentKind, scope, botId) }
        val created = createSession(title, agentKind, scope)
        return if (botId.isNullOrBlank()) created else created.copy(botId = botId)
    }

    override fun fetchBots(): List<AgentBot> = fetchBotsImpl?.invoke() ?: emptyList()

    override fun renameSession(sessionId: String, title: String): AgentSession {
        renamed.add(sessionId to title)
        return sessions.first { it.sessionId == sessionId }.copy(title = title, scopeName = "")
    }

    override fun deleteSession(sessionId: String): Boolean {
        deletedSessions.add(sessionId)
        val ok = deleteImpl?.invoke(sessionId) ?: true
        if (ok) sessions = sessions.filterNot { it.sessionId == sessionId }
        return ok
    }

    override fun fetchHistory(sessionId: String, limit: Int, beforeId: Int?): List<AgentHistoryMessage> =
        historyImpl?.invoke(sessionId, limit, beforeId) ?: history[sessionId].orEmpty()

    @Volatile
    var backends: List<BackendOption>? = null

    override fun fetchBackends(): List<BackendOption> =
        backends ?: listOf(BackendOption(kind = "pi", available = true, defaultModel = "m1"))

    override fun sessionStats(sessionId: String): SessionStats = statsImpl?.invoke(sessionId) ?: SessionStats()

    override fun compact(sessionId: String): CompactReceipt =
        compactImpl?.invoke(sessionId) ?: CompactReceipt(compacted = false)

    override fun fetchScopeOptions(): List<ScopeOption> = emptyList()

    override fun abort(sessionId: String): AbortReceipt {
        abortCalls.add(sessionId)
        return abortImpl?.invoke(sessionId) ?: AbortReceipt(success = true, disposition = "aborted")
    }

    override fun decideApproval(approvalId: String, approved: Boolean, reason: String): ApprovalDecideResult =
        decideImpl?.invoke(approvalId, approved, reason) ?: ApprovalDecideResult(success = true, approved = approved)

    override fun pendingApprovals(): List<PendingApproval> = pendingApprovalsImpl?.invoke() ?: emptyList()

    override fun answerQuestion(
        questionId: String,
        answers: List<QuestionAnswerItem>,
        skipped: Boolean,
    ): QuestionAnswerReceipt = answerImpl?.invoke(questionId, answers, skipped)
        ?: QuestionAnswerReceipt(success = true, accepted = true)

    override fun pendingQuestions(): List<PendingQuestion> = pendingQuestionsImpl?.invoke() ?: emptyList()

    override fun rateMessage(messageId: Int, rating: String): RatingReceipt = RatingReceipt(messageId, rating)

    override fun replayEvents(sessionId: String, lastEventId: Long): List<AgentStreamEvent> =
        replayImpl?.invoke(sessionId, lastEventId) ?: replay[sessionId].orEmpty()

    override fun uploadAttachment(
        sessionId: String,
        filename: String,
        mime: String,
        data: ByteArray,
    ): AttachmentReceipt = uploadImpl?.invoke(sessionId, filename, mime, data)
        ?: AttachmentReceipt(attachmentId = "att-1", filename = filename, size = data.size, mime = mime)

    override fun sendMessage(
        sessionId: String,
        message: String,
        agents: List<AgentSpec>?,
        idempotencyKey: String?,
        onFrame: (SSEFrame) -> Unit,
        onCall: ((Call) -> Unit)?,
    ) {
        sentMessages.add(SentMessage(sessionId, message, agents, idempotencyKey))
        failSend?.let { throw it }
        val impl = sendImpl ?: return
        impl(sessionId, message, agents, idempotencyKey, onFrame, onCall)
    }

    override fun regenerate(
        sessionId: String,
        fromMessageId: Int,
        mode: RegenerateMode,
        agents: List<String>?,
        onFrame: (SSEFrame) -> Unit,
        onCall: ((Call) -> Unit)?,
    ) {
        regenerated.add(RegeneratedCall(sessionId, fromMessageId, mode, agents))
        failRegenerate?.let { throw it }
        val impl = regenerateImpl ?: return
        impl(sessionId, fromMessageId, mode, agents, onFrame, onCall)
    }

    override fun cancelTool(sessionId: String, toolCallId: String): ToolCancelReceipt {
        cancelToolCalls.add(sessionId to toolCallId)
        return cancelToolImpl?.invoke(sessionId, toolCallId)
            ?: ToolCancelReceipt(ok = true, reason = "已请求取消", toolCallId = toolCallId)
    }

    // ── 批5：运行中插话 / 追问 / 撤回排队（L2）─────────────────────────

    @Volatile
    var steerImpl: ((String, String) -> SteerReceipt)? = null

    @Volatile
    var followUpImpl: ((String, String) -> SteerReceipt)? = null

    @Volatile
    var clearQueueImpl: ((String) -> ClearQueueReceipt)? = null

    val steerCalls = CopyOnWriteArrayList<Pair<String, String>>()
    val followUpCalls = CopyOnWriteArrayList<Pair<String, String>>()
    val clearQueueCalls = CopyOnWriteArrayList<String>()

    override fun steer(sessionId: String, message: String): SteerReceipt {
        steerCalls.add(sessionId to message)
        return steerImpl?.invoke(sessionId, message) ?: SteerReceipt(success = true, disposition = "queued")
    }

    override fun followUp(sessionId: String, message: String): SteerReceipt {
        followUpCalls.add(sessionId to message)
        return followUpImpl?.invoke(sessionId, message) ?: SteerReceipt(success = true, disposition = "queued")
    }

    override fun clearQueue(sessionId: String): ClearQueueReceipt {
        clearQueueCalls.add(sessionId)
        return clearQueueImpl?.invoke(sessionId) ?: ClearQueueReceipt(success = true, messages = listOf("x"))
    }

    // ── 批3：任务中心 / 用量 / @引用 / 技能 ─────────────────────────
    @Volatile
    var listSessionsByOriginImpl: ((String?) -> List<AgentSession>)? = null

    @Volatile
    var submitTaskImpl: ((String, String, Int?, Int?, String?) -> TaskReceipt)? = null

    @Volatile
    var taskStatusImpl: ((String) -> TaskStatus)? = null

    @Volatile
    var cancelTaskImpl: ((String) -> TaskCancelReceipt)? = null

    @Volatile
    var listSubtasksImpl: ((String) -> List<Subtask>)? = null

    @Volatile
    var sessionBackgroundImpl: ((String) -> BackgroundInfo)? = null

    val cancelTaskCalls = CopyOnWriteArrayList<String>()
    val submittedTasks = CopyOnWriteArrayList<List<Any?>>()

    @Volatile
    var agentUsageImpl: ((Int) -> UsageSummary)? = null

    @Volatile
    var usageDailyImpl: ((Int) -> List<UsageDailyRow>)? = null

    @Volatile
    var usageByModelImpl: ((Int) -> List<UsageByModelRow>)? = null

    @Volatile
    var caseFolderEntriesImpl: ((Int, String) -> FolderEntriesPage)? = null

    @Volatile
    var contractFolderEntriesImpl: ((Int, String) -> FolderEntriesPage)? = null

    @Volatile
    var listSkillsImpl: ((String) -> List<SkillSummary>)? = null

    val folderEntriesCalls = CopyOnWriteArrayList<Pair<String, Int>>()

    @Volatile
    var downloadAttachmentImpl: ((String, String) -> ByteArray)? = null

    val downloadAttachmentCalls = CopyOnWriteArrayList<Pair<String, String>>()

    override fun downloadAttachment(sessionId: String, attachmentId: String): ByteArray {
        downloadAttachmentCalls.add(sessionId to attachmentId)
        return downloadAttachmentImpl?.invoke(sessionId, attachmentId) ?: ByteArray(0)
    }

    override fun submitTask(
        message: String,
        title: String,
        caseId: Int?,
        contractId: Int?,
        botId: String?,
    ): TaskReceipt {
        submittedTasks.add(listOf(message, title, caseId, contractId, botId))
        return submitTaskImpl?.invoke(message, title, caseId, contractId, botId)
            ?: TaskReceipt(sessionId = "task-sess", taskId = "tq-1", taskState = "queued", title = title)
    }

    override fun taskStatus(sessionId: String): TaskStatus =
        taskStatusImpl?.invoke(sessionId) ?: TaskStatus(sessionId = sessionId, taskState = "running")

    override fun cancelTask(sessionId: String): TaskCancelReceipt {
        cancelTaskCalls.add(sessionId)
        return cancelTaskImpl?.invoke(sessionId)
            ?: TaskCancelReceipt(success = true, taskState = "cancelled", message = "已取消排队中的任务")
    }

    override fun listSubtasks(sessionId: String, limit: Int): List<Subtask> =
        listSubtasksImpl?.invoke(sessionId) ?: emptyList()

    override fun sessionBackground(sessionId: String): BackgroundInfo =
        sessionBackgroundImpl?.invoke(sessionId) ?: BackgroundInfo(sessionId = sessionId)

    override fun agentUsage(days: Int): UsageSummary = agentUsageImpl?.invoke(days) ?: UsageSummary()

    override fun usageDaily(days: Int): List<UsageDailyRow> = usageDailyImpl?.invoke(days) ?: emptyList()

    override fun usageByModel(days: Int): List<UsageByModelRow> = usageByModelImpl?.invoke(days) ?: emptyList()

    override fun caseFolderEntries(caseId: Int, subpath: String): FolderEntriesPage {
        folderEntriesCalls.add("case" to caseId)
        return caseFolderEntriesImpl?.invoke(caseId, subpath) ?: FolderEntriesPage()
    }

    override fun contractFolderEntries(contractId: Int, subpath: String): FolderEntriesPage {
        folderEntriesCalls.add("contract" to contractId)
        return contractFolderEntriesImpl?.invoke(contractId, subpath) ?: FolderEntriesPage()
    }

    override fun listSkills(scope: String): List<SkillSummary> = listSkillsImpl?.invoke(scope) ?: emptyList()

    // ── D-21：ui_action / ui_snapshot 回执 ─────────────────────────────

    data class UiActionCall(
        val callId: String,
        val outcome: String,
        val code: String,
        val detail: String,
        val observedLocation: String,
    )

    data class UiSnapshotCall(
        val requestId: String,
        val state: Map<String, kotlinx.serialization.json.JsonElement>,
        val route: String,
        val note: String,
        val availableActions: List<String>,
        val blockedActions: List<String>,
        val privateState: Map<String, kotlinx.serialization.json.JsonElement>,
    )

    val uiActionResultCalls = CopyOnWriteArrayList<UiActionCall>()
    val uiSnapshotCalls = CopyOnWriteArrayList<UiSnapshotCall>()

    @Volatile
    var uiActionResultImpl: ((UiActionCall) -> UiActionReceipt)? = null

    @Volatile
    var uiSnapshotImpl: ((UiSnapshotCall) -> UiSnapshotReceipt)? = null

    override fun submitUiActionResult(
        callId: String,
        outcome: String,
        code: String,
        detail: String,
        observedLocation: String,
    ): UiActionReceipt {
        val call = UiActionCall(callId, outcome, code, detail, observedLocation)
        uiActionResultCalls.add(call)
        return uiActionResultImpl?.invoke(call) ?: UiActionReceipt(accepted = true, success = true)
    }

    override fun submitUiSnapshot(
        requestId: String,
        state: Map<String, kotlinx.serialization.json.JsonElement>,
        route: String,
        note: String,
        availableActions: List<String>,
        blockedActions: List<String>,
        privateState: Map<String, kotlinx.serialization.json.JsonElement>,
    ): UiSnapshotReceipt {
        val call = UiSnapshotCall(requestId, state, route, note, availableActions, blockedActions, privateState)
        uiSnapshotCalls.add(call)
        return uiSnapshotImpl?.invoke(call) ?: UiSnapshotReceipt(accepted = true, success = true)
    }
}

/** 内存版 [SessionCacheDao]：语义与 Room 实现一致（按 account_id 过滤/清理/主键 (account, session[, message])）。 */
private class InMemorySessionCacheDao : SessionCacheDao {
    val sessions = LinkedHashMap<Pair<String, String>, CachedSessionEntity>()
    val messages = LinkedHashMap<Triple<String, String, Int>, CachedMessageEntity>()

    override suspend fun upsertSessions(rows: List<CachedSessionEntity>) {
        rows.forEach { sessions[it.accountId to it.sessionId] = it }
    }

    override suspend fun latestSessions(accountId: String, limit: Int): List<CachedSessionEntity> =
        sessions.values.filter { it.accountId == accountId }.sortedByDescending { it.updatedAt }.take(limit)

    override suspend fun sessionsByIds(accountId: String, sessionIds: List<String>): List<CachedSessionEntity> =
        sessionIds.mapNotNull { sessions[accountId to it] }

    override suspend fun upsertMessages(rows: List<CachedMessageEntity>) {
        rows.forEach { messages[Triple(it.accountId, it.sessionId, it.messageId)] = it }
    }

    override suspend fun latestMessages(accountId: String, sessionId: String, limit: Int): List<CachedMessageEntity> =
        messages.values
            .filter { it.accountId == accountId && it.sessionId == sessionId }
            .sortedByDescending { it.messageId }
            .take(limit)

    override suspend fun messagesByIds(
        accountId: String,
        sessionId: String,
        messageIds: List<Int>,
    ): List<CachedMessageEntity> = messageIds.mapNotNull { messages[Triple(accountId, sessionId, it)] }

    override suspend fun clearSessions(accountId: String) {
        sessions.keys.filter { it.first == accountId }.forEach { sessions.remove(it) }
    }

    override suspend fun clearMessages(accountId: String) {
        messages.keys.filter { it.first == accountId }.forEach { messages.remove(it) }
    }

    override suspend fun deleteSession(accountId: String, sessionId: String) {
        sessions.remove(accountId to sessionId)
    }

    override suspend fun deleteMessagesForSession(accountId: String, sessionId: String) {
        messages.keys.filter { it.first == accountId && it.second == sessionId }.forEach { messages.remove(it) }
    }

    override suspend fun clearAllSessions() {
        sessions.clear()
    }

    override suspend fun clearAllMessages() {
        messages.clear()
    }
}

private class RecordingDraftBookStorage : top.xlaw.fachuan.core.state.DraftStorage {
    private val delegate = InMemoryDraftStorage()
    val wiped = CopyOnWriteArrayList<String>()
    val writes = CopyOnWriteArrayList<String>()
    val readThreads = CopyOnWriteArrayList<String>()

    override fun read(accountId: String): ByteArray? {
        readThreads.add(Thread.currentThread().name)
        return delegate.read(accountId)
    }

    override fun write(accountId: String, data: ByteArray) {
        writes.add(accountId)
        delegate.write(accountId, data)
    }

    override fun wipe(accountId: String) {
        wiped.add(accountId)
        delegate.wipe(accountId)
    }
}

@OptIn(ExperimentalCoroutinesApi::class)
class StateAppSessionStoreTest {
    private lateinit var server: MockWebServer
    private lateinit var tokenStore: InMemoryTokenStore
    private lateinit var auth: AuthManager
    private lateinit var api: FakeApi
    private val executor = Executors.newCachedThreadPool { r -> Thread(r, "test-io").apply { isDaemon = true } }
    private val ioDispatcher by lazy { executor.asCoroutineDispatcher() }
    private val scheduler = TestCoroutineScheduler()
    private val mainDispatcher = StandardTestDispatcher(scheduler)
    private lateinit var draftStorage: RecordingDraftBookStorage
    private lateinit var store: AppSessionStore

    private val cleanupCalls = CopyOnWriteArrayList<Pair<String?, Long>>()

    @Before
    fun setUp() {
        server = MockWebServer()
        server.dispatcher =
            object : Dispatcher() {
                override fun dispatch(request: RecordedRequest): MockResponse {
                    val path = request.url.encodedPath
                    return when {
                        path.endsWith("/token/pair") -> {
                            val body = request.body?.utf8().orEmpty()
                            val username = Regex("\"username\"\\s*:\\s*\"([^\"]+)\"").find(body)
                                ?.groupValues?.get(1) ?: "alice"
                            val payload =
                                "{\"access\":\"access-$username\"," +
                                    "\"refresh\":\"refresh-$username\",\"username\":\"$username\"}"
                            MockResponse(code = 200, body = payload)
                        }

                        path.endsWith("/organization/me") -> {
                            val bearer = request.headers["Authorization"].orEmpty().removePrefix("Bearer ")
                            val username = when {
                                bearer.startsWith("access-") -> bearer.removePrefix("access-")
                                bearer.count { it == '.' } >= 2 -> bearer.split('.')[1]
                                else -> "alice"
                            }
                            val id = if (username == "alice") 1 else 2
                            MockResponse(code = 200, body = """{"id":$id,"username":"$username","real_name":"用户$id"}""")
                        }

                        else -> MockResponse(code = 404, body = "not found")
                    }
                }
            }
        server.start()
        tokenStore = InMemoryTokenStore()
        auth = AuthManager(store = tokenStore, baseUrl = server.url("/api/v1").toString().trimEnd('/'))
        api = FakeApi()
        draftStorage = RecordingDraftBookStorage()
        store = newStore()
    }

    private fun newStore(
        onCleanup: (() -> Unit)? = null,
        sessionCache: SessionCacheRepository? = null,
        settingsStore: SettingsStore? = null,
        onCleanupWebViewState: (() -> Unit)? = { WebViewPlatformState.clear() },
    ): AppSessionStore = AppSessionStore(
        auth = auth,
        api = api,
        draftStorage = draftStorage,
        sessionCache = sessionCache,
        pendingIndex = top.xlaw.fachuan.core.state.PendingIndex(),
        runRegistry = RunRegistry(maxConcurrent = 1),
        onAccountBound = { accountId -> cleanupCalls.add(accountId to System.nanoTime()) },
        onCleanupPlatformState = onCleanup,
        settingsStore = settingsStore,
        onCleanupWebViewState = onCleanupWebViewState,
        mainDispatcher = mainDispatcher,
        ioDispatcher = ioDispatcher,
    )

    private fun newCache(): Pair<InMemorySessionCacheDao, SessionCacheRepository> {
        val dao = InMemorySessionCacheDao()
        val crypto = AesGcmCryptoProvider(ByteArray(32) { (it + 7).toByte() })
        return dao to SessionCacheRepository(dao, crypto)
    }

    /** 轮询等待某账号的会话缓存为空（bindAccount 清理跑在 IO 线程）。 */
    private fun awaitAccountCacheEmpty(
        repo: SessionCacheRepository,
        accountId: String,
        message: String = "cache cleared for $accountId",
    ) {
        val deadline = System.currentTimeMillis() + 4000
        var sessions: List<AgentSession> = emptyList()
        var history: List<AgentHistoryMessage> = emptyList()
        while (System.currentTimeMillis() < deadline) {
            pump()
            sessions = kotlinx.coroutines.runBlocking { repo.loadSessions(accountId) }
            history = kotlinx.coroutines.runBlocking { repo.loadHistory(accountId, "s1") }
            if (sessions.isEmpty() && history.isEmpty()) return
            Thread.sleep(3)
        }
        pump()
        assertTrue("等待超时: $message (sessions=${sessions.map { it.sessionId }}, history=${history.size})", false)
    }

    @After
    fun tearDown() {
        runCatching { server.close() }
        runCatching { executor.shutdownNow() }
    }

    // ── helpers ─────────────────────────────────────────────────────────

    private fun pump() {
        scheduler.advanceUntilIdle()
    }

    private fun awaitUntil(timeoutMs: Long = 4000, message: String = "condition", cond: () -> Boolean) {
        val deadline = System.currentTimeMillis() + timeoutMs
        while (System.currentTimeMillis() < deadline) {
            pump()
            if (cond()) return
            Thread.sleep(3)
        }
        pump()
        assertTrue("等待超时: $message", cond())
    }

    private fun loginBlocking(username: String): String? {
        val deferred = kotlinx.coroutines.CompletableDeferred<String?>()
        val scope = kotlinx.coroutines.CoroutineScope(mainDispatcher)
        scope.launch { deferred.complete(store.login(username, "pw")) }
        pump()
        awaitUntil(message = "login $username") { deferred.isCompleted }
        pump()
        return deferred.getCompleted()
    }

    private fun seedSessions(vararg sessions: AgentSession) {
        api.sessions = sessions.toList()
        store.refreshSessions()
        awaitUntil(message = "sessions 加载") {
            val st = store.state.value
            st.sessionsLoaded && !st.loading && st.sessions.size == sessions.size
        }
        pump()
    }

    private fun session(id: String, origin: String? = "chat", caseId: Int? = null, scopeName: String? = null) =
        AgentSession(sessionId = id, title = "会话 $id", origin = origin, caseId = caseId, scopeName = scopeName)

    private fun sseFrame(id: Long?, event: AgentStreamEvent) = SSEFrame(id, event)

    /** 输入正文并触发发送。 */
    private fun sendText(text: String = "测试问题"): Boolean {
        store.editDraft { it.copy(text = text) }
        return store.send()
    }

    private fun doneEvent(messageId: Int, sessionId: String? = null, reason: String = "ok") = AgentStreamEvent(
        type = "done",
        sessionId = sessionId,
        messageId = messageId,
        finishReason = reason,
    )

    // ── D-01 换号清状态 / epoch ──────────────────────────────────────────

    @Test
    fun bindAccountSwitchClearsOldAccountState() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("s1"), session("s2"))
        store.selectSession("s1")
        pump()
        store.editDraft { it.copy(text = "旧账号草稿") }
        store.newLocalDraft()
        store.editDraft { it.copy(text = "旧账号新稿") }
        store.showNotice("旧提示")
        assertNotNull(store.state.value.accountId)
        val oldAccount = store.state.value.accountId
        assertNotNull(store.state.value.user)

        // 换号（bob）：旧 sessions / messages / draft / notice / 草稿档案全部清掉。
        assertNull(loginBlocking("bob"))
        pump()
        val after = store.state.value
        assertEquals("bob", after.user?.username)
        assertEquals(2, after.user?.id)
        assertTrue(after.accountId != oldAccount)
        assertNull(after.currentSessionId)
        assertTrue(after.sessions.isEmpty())
        assertTrue(after.messages.isEmpty())
        assertTrue(after.approvals.isEmpty())
        assertTrue(after.questions.isEmpty())
        assertNull(after.errorMessage)
        assertNull(after.statusNotice)
        assertTrue(after.recoverableSends.isEmpty())
        assertEquals("", after.draft?.text)
        assertEquals(SessionScope.chat, after.scope)
        assertEquals(0L, after.lastEventId)
        assertFalse(after.streaming)
    }

    @Test
    fun staleAccountResultsAreDroppedByEpoch() {
        assertNull(loginBlocking("alice"))
        val gate = java.util.concurrent.CountDownLatch(1)
        api.listSessionsImpl = {
            gate.await()
            listOf(session("alice-only"))
        }
        store.refreshSessions()
        pump()
        // 切到 bob（bob 的列表是空的）
        api.listSessionsImpl = null
        api.sessions = emptyList()
        assertNull(loginBlocking("bob"))
        pump()
        // 旧的 alice 列表请求此刻才返回
        gate.countDown()
        awaitUntil(message = "刷新结束") { !store.state.value.loading }
        pump()
        val state = store.state.value
        assertEquals("bob", state.user?.username)
        assertTrue("旧账号列表不得写入新账号状态: ${state.sessions}", state.sessions.isEmpty())
        assertFalse(state.loading)
    }

    // ── D-02 登出竞态 ────────────────────────────────────────────────────

    @Test
    fun logoutCleanupDoesNotPolluteNewAccount() {
        val slowGate = java.util.concurrent.CountDownLatch(1)
        val slowStore =
            object : TokenStore {
                override fun load(): TokenPair? = tokenStore.load()

                override fun save(tokens: TokenPair) = tokenStore.save(tokens)

                override fun clear() {
                    runCatching { slowGate.await(2, java.util.concurrent.TimeUnit.SECONDS) }
                    tokenStore.clear()
                }
            }
        val slowAuth = AuthManager(store = slowStore, baseUrl = server.url("/api/v1").toString().trimEnd('/'))
        val cleanedAccounts = CopyOnWriteArrayList<String>()
        lateinit var slowApp: AppSessionStore
        slowApp = AppSessionStore(
            auth = slowAuth,
            api = api,
            draftStorage = draftStorage,
            sessionCache = null,
            pendingIndex = top.xlaw.fachuan.core.state.PendingIndex(),
            runRegistry = RunRegistry(maxConcurrent = 1),
            onCleanupPlatformState = { cleanedAccounts.add(slowApp.state.value.accountId ?: "none") },
            mainDispatcher = mainDispatcher,
            ioDispatcher = ioDispatcher,
        )
        store = slowApp
        assertNull(loginBlocking("alice"))
        seedSessions(session("s1"))
        assertEquals("alice", slowApp.state.value.user?.username)

        // 点退出（清理卡在 auth.logout），立即登录 bob
        slowApp.logout()
        pump()
        val bobDeferred = kotlinx.coroutines.CompletableDeferred<String?>()
        kotlinx.coroutines.CoroutineScope(mainDispatcher).launch { bobDeferred.complete(slowApp.login("bob", "pw")) }
        pump()
        slowGate.countDown()
        awaitUntil(message = "bob 登录完成") { bobDeferred.isCompleted }
        pump()
        awaitUntil(message = "清理收尾") { draftStorage.wiped.isNotEmpty() }
        Thread.sleep(30)
        pump()
        val state = slowApp.state.value
        assertEquals("bob", state.user?.username)
        assertEquals(2, state.user?.id)
        assertNotNull(state.draft)
        assertFalse(state.loggedOutByAuth)
        // 旧 alice 的草稿档案被 wipe；bob 的命名空间不被动
        val aliceNs = "acct-${top.xlaw.fachuan.core.security.AccountNamespace.shortHash("1")}"
        val bobNs = "acct-${top.xlaw.fachuan.core.security.AccountNamespace.shortHash("2")}"
        assertTrue(draftStorage.wiped.contains(aliceNs))
        assertFalse(draftStorage.wiped.contains(bobNs))
        // 旧清理的 onCleanupPlatformState 不得在 bob 登录后执行（epoch 已变）
        awaitUntil(message = "等待清理完成") { state.user != null && !state.loggedOutByAuth }
        Thread.sleep(40)
        pump()
        assertFalse("旧清理不得清 bob 的 Cookie/推送", cleanedAccounts.contains("bob"))
    }

    @Test
    fun logoutAsyncResultFromOldAccountDoesNotOverwriteNewState() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("s1"))
        store.selectSession("s1")
        pump()
        val oldAccount = store.state.value.accountId
        assertNotNull(oldAccount)

        // 旧账号有一个阻塞的 stats 请求在途
        val gate = java.util.concurrent.CountDownLatch(1)
        api.statsImpl = {
            gate.await()
            SessionStats(contextUsedTokens = 111, contextTotalTokens = 222)
        }
        store.refreshStats()
        pump()

        store.logout()
        pump()
        api.statsImpl = null
        assertNull(loginBlocking("bob"))
        pump()
        gate.countDown()
        Thread.sleep(20)
        pump()
        Thread.sleep(20)
        pump()
        val state = store.state.value
        assertEquals("bob", state.user?.username)
        assertNull("旧账号 stats 不得污染新账号", state.contextUsage)
        assertTrue(state.messages.isEmpty())
    }

    // ── D-03 运行中切会话 / stop 目标 ────────────────────────────────────

    @Test
    fun streamingInSessionASwitchToBShowsNoAStateAndWritesFramesBackToA() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"), session("sB"))
        store.selectSession("sA")
        pump()

        val started = java.util.concurrent.CountDownLatch(1)
        val allowMore = java.util.concurrent.CountDownLatch(1)
        val finished = java.util.concurrent.CountDownLatch(1)
        api.sendImpl = { sid, _, _, _, onFrame, _ ->
            onFrame(sseFrame(null, AgentStreamEvent(type = "meta", sessionId = sid)))
            onFrame(sseFrame(null, AgentStreamEvent(type = "delta", sessionId = sid, agent = "pi", content = "你")))
            onFrame(sseFrame(null, AgentStreamEvent(type = "delta", sessionId = sid, agent = "pi", content = "好")))
            started.countDown()
            allowMore.await()
            onFrame(sseFrame(null, AgentStreamEvent(type = "thinking", sessionId = sid, agent = "pi", content = "想")))
            onFrame(sseFrame(null, AgentStreamEvent(type = "delta", sessionId = sid, agent = "pi", content = "！")))
            onFrame(sseFrame(7, doneEvent(55, sessionId = sid)))
            finished.countDown()
        }
        assertTrue(sendText())
        pump()
        awaitUntil(message = "流式开始") { started.count == 0L && store.state.value.streaming }

        // 切到 B（必须在流式中）
        store.selectSession("sB")
        pump()
        val inB = store.state.value
        assertEquals("sB", inB.currentSessionId)
        assertFalse("B 不应显示 A 的 streaming", inB.streaming)
        assertNull("B 不应显示 A 的 errorMessage", inB.errorMessage)
        assertTrue("B 不应显示 A 的 messages", inB.messages.isEmpty())

        // 放行 A 的后续帧（在 B 被选中时到达）
        allowMore.countDown()
        awaitUntil(message = "A 流式收尾") { finished.count == 0L && !store.state.value.loading }
        awaitUntil(message = "A 会话结束") {
            pump()
            // 重新切回 A 观测
            true
        }
        Thread.sleep(30)
        pump()
        // 仍在 B：不显示 A 的流式/报错
        assertEquals("sB", store.state.value.currentSessionId)
        assertFalse(store.state.value.streaming)
        assertTrue(store.state.value.messages.isEmpty())

        // 切回 A：A 的完整流式结果都在（帧未丢）
        store.selectSession("sA")
        pump()
        val inA = store.state.value
        val assistant = inA.messages.last { it.role == top.xlaw.fachuan.core.model.ChatRole.Assistant }
        assertEquals("你好！", assistant.content)
        assertEquals("想", assistant.thinking)
        assertEquals(55, assistant.serverId)
        assertEquals("ok", assistant.finishReason)
        assertFalse(assistant.streaming)
        assertTrue(store.state.value.recoverableSends.isEmpty())
    }

    @Test
    fun stopAfterSwitchingSessionAbortsRunOwnSession() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"), session("sB"))
        store.selectSession("sA")
        pump()

        val started = java.util.concurrent.CountDownLatch(1)
        val release = java.util.concurrent.CountDownLatch(1)
        api.sendImpl = { sid, _, _, _, onFrame, _ ->
            onFrame(sseFrame(null, AgentStreamEvent(type = "delta", sessionId = sid, agent = "pi", content = "半截")))
            started.countDown()
            release.await()
        }
        assertTrue(sendText())
        pump()
        awaitUntil(message = "开始流式") { started.count == 0L && store.state.value.streaming }

        store.selectSession("sB")
        pump()
        store.stop()
        pump()
        awaitUntil(message = "abort 已发出") { api.abortCalls.isNotEmpty() }
        assertEquals(listOf("sA"), api.abortCalls)
        // run 的会话收到 abort 后释放槽；B 视图不被污染
        awaitUntil(message = "停止收尾") { !store.state.value.streaming }
        release.countDown()
        Thread.sleep(30)
        pump()
        assertEquals("sB", store.state.value.currentSessionId)
        // A 的原稿被 hold 可恢复（切回 A 查看 recoverableSends）
        store.selectSession("sA")
        pump()
        assertEquals("半截", store.state.value.messages.last().content)
    }

    // ── D-04 reconcile 应用 replay 控制帧 ────────────────────────────────

    @Test
    fun reconcileAppliesReplayApprovalQuestionCitationsAndDoneAndFinishesOutbox() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"))
        store.selectSession("sA")
        pump()

        api.sendImpl = { _, _, _, _, onFrame, _ ->
            onFrame(sseFrame(null, AgentStreamEvent(type = "delta", agent = "pi", content = "部分")))
            throw ApiError.Transport(IOException("boom"))
        }
        api.replay["sA"] = listOf(
            AgentStreamEvent(
                type = "approval_request",
                sessionId = "sA",
                approvalId = "ap-1",
                toolName = "write_note",
                toolArgs = kotlinx.serialization.json.JsonObject(emptyMap()),
                message = "确认写入",
            ),
            AgentStreamEvent(
                type = "question_request",
                sessionId = "sA",
                questionId = "q-1",
                questions = listOf(QuestionSpec(id = "q-1", question = "选哪个")),
            ),
            AgentStreamEvent(
                type = "citations",
                sessionId = "sA",
                citations = listOf(top.xlaw.fachuan.core.model.Citation(citeNo = 1, kind = "case", name = "案例A")),
            ),
            doneEvent(messageId = 88, sessionId = "sA"),
        )
        api.history["sA"] = listOf(
            AgentHistoryMessage(messageId = 3, role = "user", content = "我的问题"),
            AgentHistoryMessage(messageId = 88, role = "assistant", content = "完整回答"),
        )
        // 服务端 pending 快照与 replay 控制帧一致；reconcile 末段 refreshPendingFor 会按快照裁剪视图
        api.pendingApprovalsImpl = {
            listOf(PendingApproval(approvalId = "ap-1", sessionId = "sA", toolName = "write_note"))
        }
        api.pendingQuestionsImpl = {
            listOf(
                PendingQuestion(questionId = "q-1", sessionId = "sA", questions = listOf(QuestionSpec("q-1", "选哪个"))),
            )
        }

        assertTrue(sendText("我的问题"))
        pump()
        awaitUntil(message = "reconcile 完成") {
            val s = store.state.value
            !s.streaming && s.recoverableSends.isEmpty() && s.approvals.isNotEmpty() &&
                s.messages.any { it.serverId == 88 }
        }
        pump()
        val state = store.state.value
        assertEquals(listOf("ap-1"), state.approvals.map { it.approvalId })
        assertEquals(listOf("q-1"), state.questions.map { it.questionId })
        val assistant = state.messages.last { it.role == top.xlaw.fachuan.core.model.ChatRole.Assistant }
        assertEquals(88, assistant.serverId)
        assertEquals("ok", assistant.finishReason)
        assertEquals(listOf(1), assistant.citations.map { it.citeNo })
        assertFalse(assistant.streaming)
        assertNull(state.errorMessage)
        assertTrue("done 已确认 → outbox 清空", state.recoverableSends.isEmpty())
        // 用户本地气泡被回填 serverId，不重复插入 db-3
        val userBubbles = state.messages.filter { it.role == top.xlaw.fachuan.core.model.ChatRole.User }
        assertEquals(1, userBubbles.size)
        assertEquals(3, userBubbles.single().serverId)
    }

    @Test
    fun reconcileWithErrorDoneMarksFailedAndKeepsOutboxRecoverable() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"))
        store.selectSession("sA")
        pump()
        api.sendImpl = { _, _, _, _, _, _ -> throw ApiError.Transport(IOException("lost")) }
        api.replay["sA"] = listOf(
            doneEvent(messageId = 90, sessionId = "sA", reason = "error"),
        )
        api.history["sA"] = listOf(
            AgentHistoryMessage(messageId = 4, role = "user", content = "问题"),
            AgentHistoryMessage(
                messageId = 90,
                role = "assistant",
                content = "失败回答",
                metadata = kotlinx.serialization.json.buildJsonObject {
                    put("finish_reason", kotlinx.serialization.json.JsonPrimitive("error"))
                },
            ),
        )
        assertTrue(sendText("问题"))
        pump()
        awaitUntil(message = "失败结算") {
            val s = store.state.value
            val last = s.messages.lastOrNull { it.role == top.xlaw.fachuan.core.model.ChatRole.Assistant }
            s.recoverableSends.isNotEmpty() && last?.finishReason == "error" && !s.streaming
        }
        pump()
        val state = store.state.value
        assertEquals(1, state.recoverableSends.size)
        val snapshot = state.recoverableSends.single()
        val assistant = state.messages.last { it.role == top.xlaw.fachuan.core.model.ChatRole.Assistant }
        assertTrue("finish_reason=error 的气泡必须标失败", assistant.failed)
        assertEquals("error", assistant.finishReason)
        assertEquals(snapshot.idempotencyKey, snapshot.idempotencyKey)
    }

    @Test
    fun loadHistoryCollapsesLocalFailedBubbleWhenServerHasThatTurnAndKeepsDraftRecoverable() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"))
        store.selectSession("sA")
        pump()
        api.sendImpl = { _, _, _, _, _, _ -> throw ApiError.Transport(IOException("lost")) }
        assertTrue(sendText("失败后落库的问题"))
        pump()
        awaitUntil(message = "失败保留") { store.state.value.recoverableSends.size == 1 && !store.state.value.streaming }
        pump()
        // 服务端其实已落库这一轮
        api.history["sA"] = listOf(
            AgentHistoryMessage(messageId = 11, role = "user", content = "失败后落库的问题"),
            AgentHistoryMessage(
                messageId = 12,
                role = "assistant",
                content = "服务端的完整答复",
                metadata = kotlinx.serialization.json.buildJsonObject {
                    put("finish_reason", kotlinx.serialization.json.JsonPrimitive("ok"))
                },
            ),
        )
        store.selectSession("sA")
        pump()
        awaitUntil(message = "历史返回") {
            !store.state.value.loadingHistory &&
                store.state.value.messages.any { it.serverId == 12 }
        }
        pump()
        val state = store.state.value
        val assistants = state.messages.filter { it.role == top.xlaw.fachuan.core.model.ChatRole.Assistant }
        assertEquals("同一轮不得显示两条助手气泡: ${assistants.map { it.id to it.content }}", 1, assistants.size)
        assertEquals("服务端的完整答复", assistants.single().content)
        assertEquals(12, assistants.single().serverId)
        assertFalse(assistants.single().failed)
        val users = state.messages.filter { it.role == top.xlaw.fachuan.core.model.ChatRole.User }
        assertEquals(1, users.size)
        assertEquals(11, users.single().serverId)
    }

    @Test
    fun loadHistoryKeepsLocalFailedBubbleWhenServerHasNoMatchingTurn() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"))
        store.selectSession("sA")
        pump()
        api.sendImpl = { _, _, _, _, _, _ -> throw ApiError.Transport(IOException("lost")) }
        assertTrue(sendText("没落库的问题"))
        pump()
        awaitUntil(message = "失败保留") { store.state.value.recoverableSends.size == 1 && !store.state.value.streaming }
        pump()
        api.history["sA"] = listOf(AgentHistoryMessage(messageId = 2, role = "assistant", content = "更早的回答"))
        store.selectSession("sA")
        pump()
        awaitUntil(message = "历史返回") {
            !store.state.value.loadingHistory &&
                store.state.value.messages.any { it.id == "db-2" }
        }
        pump()
        val state = store.state.value
        assertTrue("本地失败气泡必须保留", state.messages.any { it.failed && it.id != "db-2" })
        assertEquals(1, state.recoverableSends.size)
        // 幂等：再拉一次历史不重复
        store.selectSession("sA")
        pump()
        awaitUntil(message = "再拉历史") { !store.state.value.loadingHistory }
        pump()
        assertEquals(
            2,
            store.state.value.messages.count { it.id == "db-2" } +
                store.state.value.messages.count { it.failed && !it.id.startsWith("db-") },
        )
    }

    @Test
    fun newLocalDraftDuringStreamingKeepsRunWritingToOwnSessionAndStopFromDraftTargetsRun() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"))
        store.selectSession("sA")
        pump()
        val started = java.util.concurrent.CountDownLatch(1)
        val release = java.util.concurrent.CountDownLatch(1)
        api.sendImpl = { sid, _, _, _, onFrame, _ ->
            onFrame(sseFrame(null, AgentStreamEvent(type = "delta", sessionId = sid, agent = "pi", content = "A")))
            started.countDown()
            release.await()
            onFrame(sseFrame(null, AgentStreamEvent(type = "delta", sessionId = sid, agent = "pi", content = "B")))
            onFrame(sseFrame(4, doneEvent(70, sessionId = sid)))
        }
        assertTrue(sendText("A 的问题"))
        pump()
        awaitUntil(message = "开始流式") { started.count == 0L && store.state.value.streaming }

        // 流式中点“新对话”：新草稿不显示 A 的流式/报错，A 的 run 仍按 A 落帧
        store.newLocalDraft()
        pump()
        assertNull(store.state.value.currentSessionId)
        assertFalse(store.state.value.streaming)
        assertTrue(store.state.value.messages.isEmpty())
        // 新草稿里不能并发发送
        store.editDraft { it.copy(text = "另一问") }
        assertFalse(store.send())
        assertTrue(store.state.value.errorMessage!!.contains("正在回答"))

        // 在新草稿点停止：按 run 自己的 session A 发 abort
        val abortStarted = java.util.concurrent.CountDownLatch(1)
        api.abortImpl = {
            abortStarted.countDown()
            AbortReceipt(success = true, disposition = "aborted")
        }
        store.stop()
        pump()
        awaitUntil(message = "abort 发出") { abortStarted.count == 0L }
        assertEquals(listOf("sA"), api.abortCalls)
        release.countDown()
        Thread.sleep(30)
        pump()
        // 切回 A：停止前已收到的增量仍在（停止后到达的帧被丢弃，由 abort/reconcile 结算）
        store.selectSession("sA")
        pump()
        val assistant = store.state.value.messages.last { it.role == top.xlaw.fachuan.core.model.ChatRole.Assistant }
        assertEquals("A", assistant.content)
        assertFalse(assistant.streaming)
        assertFalse(assistant.failed)
    }

    @Test
    fun errorFrameWithoutDoneOrUnknownCodeEndsBubbleWithReadableFallback() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"))
        store.selectSession("sA")
        pump()
        api.sendImpl = { sid, _, _, _, onFrame, _ ->
            onFrame(sseFrame(null, AgentStreamEvent(type = "delta", sessionId = sid, agent = "pi", content = "半截")))
            onFrame(
                sseFrame(
                    5,
                    AgentStreamEvent(type = "error", sessionId = sid, code = "unknown", message = "unknown"),
                ),
            )
            // 无 done（EOF 就结束）
        }
        assertTrue(sendText())
        pump()
        awaitUntil(
            message = "error EOF 结算",
        ) {
            val s = store.state.value
            !s.streaming && s.messages.any { it.failed && !it.streaming } && !s.errorMessage.isNullOrBlank()
        }
        pump()
        val state = store.state.value
        val assistant = state.messages.last { it.role == top.xlaw.fachuan.core.model.ChatRole.Assistant }
        assertFalse("error 后不得停留在流式", assistant.streaming)
        assertTrue("error 后气泡必须标失败", assistant.failed)
        assertNotNull(
            "必须给出可读错误文案: msgs=${state.messages.map {
                "${it.role}:${it.failed}:${it.streaming}:${it.finishReason}"
            }} draf=${state.draft?.text}",
            state.errorMessage,
        )
        assertTrue(state.errorMessage!!.isNotBlank())
        assertFalse(state.errorMessage!!.uppercase().startsWith("UNKNOWN"))
        assertEquals(1, state.recoverableSends.size)
    }

    @Test
    fun stopMarksInFlightToolCardsStoppedAndMergeDedupesToolRowsByCallId() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"))
        store.selectSession("sA")
        pump()
        val started = java.util.concurrent.CountDownLatch(1)
        val release = java.util.concurrent.CountDownLatch(1)
        api.sendImpl = { sid, _, _, _, onFrame, _ ->
            onFrame(
                sseFrame(
                    null,
                    AgentStreamEvent(
                        type = "tool_call",
                        sessionId = sid,
                        agent = "pi",
                        toolCallId = "call-7",
                        name = "read_case",
                        status = "running",
                    ),
                ),
            )
            started.countDown()
            release.await()
        }
        api.abortImpl = { AbortReceipt(success = true, disposition = "aborted") }
        assertTrue(sendText("查案件"))
        pump()
        awaitUntil(message = "工具运行中") {
            store.state.value.streaming &&
                store.state.value.messages.any { it.role == top.xlaw.fachuan.core.model.ChatRole.Tool }
        }
        store.stop()
        pump()
        awaitUntil(message = "停止结算") {
            val tool = store.state.value.messages.firstOrNull { it.role == top.xlaw.fachuan.core.model.ChatRole.Tool }
            tool?.toolState == top.xlaw.fachuan.core.model.ToolState.Stopped && !tool.streaming
        }
        release.countDown()
        Thread.sleep(30)
        pump()
        // 重开会话：本地 tool 卡（serverId=null）与历史 tool 行（同 toolCallId）合并成一条
        api.history["sA"] = listOf(
            AgentHistoryMessage(messageId = 20, role = "user", content = "查案件"),
            AgentHistoryMessage(
                messageId = 21,
                role = "tool",
                content = "工具结果",
                toolName = "read_case",
                metadata = kotlinx.serialization.json.buildJsonObject {
                    put("tool_call_id", kotlinx.serialization.json.JsonPrimitive("call-7"))
                },
            ),
            AgentHistoryMessage(messageId = 22, role = "assistant", content = "答复"),
        )
        store.selectSession("sA")
        pump()
        awaitUntil(
            message = "历史合并 loading=${store.state.value.loadingHistory} " +
                "msgs=${store.state.value.messages.map { "${it.role}:${it.id}:${it.toolCallId}:${it.content}" }}",
        ) {
            !store.state.value.loadingHistory &&
                store.state.value.messages.any {
                    it.role == top.xlaw.fachuan.core.model.ChatRole.Tool &&
                        it.serverId == 21
                }
        }
        pump()
        val tools = store.state.value.messages.filter { it.role == top.xlaw.fachuan.core.model.ChatRole.Tool }
        assertEquals("同 toolCallId 只保留一条工具卡: ${tools.map { it.id to it.toolCallId }}", 1, tools.size)
        assertEquals("call-7", tools.single().toolCallId)
        assertEquals(
            "工具结果 (tool=${tools.single()} msgs=${store.state.value.messages.map {
                "${it.id}:${it.role}:${it.content}:${it.serverId}:${it.streaming}"
            }})",
            "工具结果",
            tools.single().content,
        )
        assertEquals(top.xlaw.fachuan.core.model.ToolState.Stopped, tools.single().toolState)
    }

    @Test
    fun noticesFlowCarriesShowNoticeEvenWhenStateIsConsumed() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"))
        val collected = CopyOnWriteArrayList<String>()
        val collectScope = kotlinx.coroutines.CoroutineScope(mainDispatcher)
        val job = collectScope.launch { store.notices.collect { collected.add(it) } }
        pump()
        store.showNotice("会话还没有对话历史，无需压缩")
        pump()
        assertEquals(listOf("会话还没有对话历史，无需压缩"), collected.toList())
        // 兼容旧 UI：statusNotice 仍在，consumeNotice 读一次后置空
        assertEquals("会话还没有对话历史，无需压缩", store.consumeNotice())
        assertNull(store.state.value.statusNotice)
        // 新 UI 收过的事件不会被 consume 影响
        assertEquals(1, collected.size)
        job.cancel()
    }

    // ── D-05 stop 回执 / 409 ─────────────────────────────────────────────

    @Test
    fun stopWithUnacknowledgedReceiptGoesStopUnknownThenRetriesWith409() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"))
        store.selectSession("sA")
        pump()
        val started = java.util.concurrent.CountDownLatch(1)
        val release = java.util.concurrent.CountDownLatch(1)
        api.sendImpl = { sid, _, _, _, onFrame, _ ->
            onFrame(sseFrame(null, AgentStreamEvent(type = "delta", sessionId = sid, agent = "pi", content = "x")))
            started.countDown()
            release.await()
        }
        api.abortImpl = { AbortReceipt(success = false, disposition = "") }
        assertTrue(sendText())
        pump()
        awaitUntil(message = "提交已进入流式") { api.sentMessages.isNotEmpty() && store.state.value.streaming }

        store.stop()
        pump()
        awaitUntil(message = "停止结果") { store.state.value.errorMessage?.contains("停止未确认") == true }
        pump()
        // StopUnknown：保留运行槽（阻断新发送）并提示可重试
        assertTrue("StopUnknown 期间仍占用运行槽", store.state.value.errorMessage!!.contains("停止未确认"))
        assertFalse("StopUnknown 期间禁止新发送", store.send())
        assertEquals(1, api.abortCalls.size)

        // 再次点停止：服务端 409 视为已结束
        api.abortImpl = { throw ApiError.Http(409, "no running") }
        store.stop()
        pump()
        awaitUntil(
            message = "409 收尾完成 err=${store.state.value.errorMessage} calls=${api.abortCalls.size} " +
                "streaming=${store.state.value.streaming} recoverable=${store.state.value.recoverableSends.size} " +
                "phase=${store.state.value.errorMessage}",
        ) {
            store.state.value.messages.none { it.streaming } &&
                store.state.value.errorMessage == null
        }
        assertEquals(listOf("sA", "sA"), api.abortCalls)
        // R2 N-02：abort 已确认（409 = 已结束）→ 不再留「未确认发送」；outbox 已清。
        assertTrue(
            "停止确认后不得残留 recoverable: ${store.state.value.recoverableSends}",
            store.state.value.recoverableSends.isEmpty(),
        )
        release.countDown()
        Thread.sleep(30)
        pump()
    }

    // ── R2 N-02：停止确认后不留「未确认发送」 ───────────────────────────

    @Test
    fun stopAcknowledgedClearsRecoverableAndFailedBubbles() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"))
        store.selectSession("sA")
        pump()
        val started = java.util.concurrent.CountDownLatch(1)
        val release = java.util.concurrent.CountDownLatch(1)
        api.sendImpl = { sid, _, _, _, onFrame, _ ->
            onFrame(sseFrame(null, AgentStreamEvent(type = "delta", sessionId = sid, agent = "pi", content = "半截")))
            started.countDown()
            release.await()
        }
        api.abortImpl = { AbortReceipt(success = true, disposition = "aborted") }
        assertTrue(sendText("长任务"))
        pump()
        awaitUntil(message = "流式开始") { started.count == 0L && store.state.value.streaming }

        store.stop()
        pump()
        awaitUntil(message = "停止收尾") {
            val s = store.state.value
            !s.streaming && s.recoverableSends.isEmpty() && s.messages.none { it.streaming }
        }
        pump()
        val state = store.state.value
        assertTrue("abort 确认后不得留未确认条", state.recoverableSends.isEmpty())
        assertTrue(
            "停止后的助手气泡不应标失败/留重试死路: ${state.messages.map { "${it.role}:${it.failed}:${it.serverId}" }}",
            state.messages.filter { it.role == top.xlaw.fachuan.core.model.ChatRole.Assistant }.none { it.failed },
        )
        assertNull("停止确认不弹错误横幅", state.errorMessage)
        // 切会话再切回仍不复活
        store.selectSession("sA")
        pump()
        awaitUntil { !store.state.value.loadingHistory }
        pump()
        assertTrue(store.state.value.recoverableSends.isEmpty())
        release.countDown()
        Thread.sleep(30)
        pump()
    }

    // ── R12：停止（先 cancel SSE → abort 409）后不得残留未确认发送/失败气泡 ──

    @Test
    fun stopOnNewLocalDraftAfterBindLocalClearsRecoverableAndFailedOn409() {
        assertNull(loginBlocking("alice"))
        seedSessions()
        store.newLocalDraft()
        pump()
        val started = java.util.concurrent.CountDownLatch(1)
        val release = java.util.concurrent.CountDownLatch(1)
        api.sendImpl = { sid, _, _, _, onFrame, _ ->
            onFrame(sseFrame(null, AgentStreamEvent(type = "delta", sessionId = sid, agent = "pi", content = "半截")))
            started.countDown()
            release.await()
        }
        // 真机路径：客户端先 cancel SSE → 后端按取消收尾释放 live handle → 紧接着 /abort 必然 409。
        api.abortImpl = { throw ApiError.Http(409, "会话当前没有运行中的对话") }
        store.editDraft { it.copy(text = "新对话长任务") }
        assertTrue(store.send())
        pump()
        awaitUntil(message = "新对话已建会话并进入流式") {
            started.count == 0L && store.state.value.streaming && store.state.value.currentSessionId != null
        }
        val sessionId = store.state.value.currentSessionId!!
        store.stop()
        pump()
        awaitUntil(message = "409 停止确认收尾") {
            val s = store.state.value
            !s.streaming && s.recoverableSends.isEmpty() && s.messages.none { it.streaming } && s.errorMessage == null
        }
        pump()
        val state = store.state.value
        assertTrue("新对话停止确认后不得残留 recoverable: ${state.recoverableSends}", state.recoverableSends.isEmpty())
        assertTrue(
            "停止后的助手气泡不得标失败/留重试死路: ${state.messages.map { "${it.role}:${it.failed}:${it.serverId}" }}",
            state.messages.filter { it.role == top.xlaw.fachuan.core.model.ChatRole.Assistant }.none { it.failed },
        )
        assertNull("停止确认不弹错误横幅", state.errorMessage)
        // 切走再切回不复活
        store.newLocalDraft()
        pump()
        store.selectSession(sessionId)
        pump()
        awaitUntil(message = "切回新会话") { !store.state.value.loadingHistory }
        pump()
        assertTrue(
            "切回会话后 recoverable 不得复活: ${store.state.value.recoverableSends}",
            store.state.value.recoverableSends.isEmpty(),
        )
        assertTrue(
            "切回会话后失败气泡不得复活",
            store.state.value.messages.filter {
                it.role == top.xlaw.fachuan.core.model.ChatRole.Assistant
            }.none { it.failed },
        )
        release.countDown()
        Thread.sleep(30)
        pump()
        assertTrue(store.state.value.recoverableSends.isEmpty())
    }

    @Test
    fun stopOnPreboundSessionWithAbort409ClearsRecoverableAndFailed() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"))
        store.selectSession("sA")
        pump()
        val started = java.util.concurrent.CountDownLatch(1)
        val release = java.util.concurrent.CountDownLatch(1)
        api.sendImpl = { sid, _, _, _, onFrame, _ ->
            onFrame(sseFrame(null, AgentStreamEvent(type = "delta", sessionId = sid, agent = "pi", content = "长文")))
            started.countDown()
            release.await()
        }
        api.abortImpl = { throw ApiError.Http(409, "会话当前没有运行中的对话") }
        assertTrue(sendText("已有会话长任务"))
        pump()
        awaitUntil(message = "流式开始") { started.count == 0L && store.state.value.streaming }

        store.stop()
        pump()
        awaitUntil(
            message = "409 停止确认收尾 st=${store.state.value.streaming} " +
                "rec=${store.state.value.recoverableSends.size} err=${store.state.value.errorMessage}",
        ) {
            val s = store.state.value
            !s.streaming && s.recoverableSends.isEmpty() && s.messages.none { it.streaming } && s.errorMessage == null
        }
        pump()
        val state = store.state.value
        assertTrue("已有会话停止确认后不得残留 recoverable: ${state.recoverableSends}", state.recoverableSends.isEmpty())
        assertTrue(
            "停止后的助手气泡不得标失败: ${state.messages.map { "${it.role}:${it.failed}:${it.serverId}" }}",
            state.messages.filter { it.role == top.xlaw.fachuan.core.model.ChatRole.Assistant }.none { it.failed },
        )
        assertNull("停止确认不弹错误横幅", state.errorMessage)
        // 切会话再切回不复活
        store.selectSession("sA")
        pump()
        awaitUntil { !store.state.value.loadingHistory }
        pump()
        assertTrue(store.state.value.recoverableSends.isEmpty())
        release.countDown()
        Thread.sleep(30)
        pump()
        assertTrue(store.state.value.recoverableSends.isEmpty())
    }

    @Test
    fun reconcileBeforeAbortAckDoesNotLockOutCancelledCleanup() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"))
        store.selectSession("sA")
        pump()
        val started = java.util.concurrent.CountDownLatch(1)
        val failGate = java.util.concurrent.CountDownLatch(1)
        api.sendImpl = { sid, _, _, _, onFrame, _ ->
            onFrame(sseFrame(null, AgentStreamEvent(type = "delta", sessionId = sid, agent = "pi", content = "半截")))
            started.countDown()
            failGate.await()
            // 用户已点停止，但 SSE 取消竞态下异常以 Transport 而非 Cancelled 冒出来
            throw ApiError.Transport(IOException("lost"))
        }
        val abortGate = java.util.concurrent.CountDownLatch(1)
        api.abortImpl = {
            abortGate.await()
            throw ApiError.Http(409, "会话当前没有运行中的对话")
        }
        val listCallsBefore = java.util.concurrent.atomic.AtomicInteger(0)
        api.listSessionsImpl = {
            listCallsBefore.incrementAndGet()
            api.sessions
        }
        assertTrue(sendText("长任务"))
        pump()
        awaitUntil(message = "流式开始") { started.count == 0L && store.state.value.streaming }

        store.stop()
        pump()
        awaitUntil(message = "abort 已发出但未确认") { api.abortCalls.isNotEmpty() }
        // abort 仍挂在 IO 线程上（stopAcknowledged=false）时，另一条异常路径触发并跑完一轮 reconcile（含 finalize 尝试）：
        // reconcile 末尾会 refreshSessions → listSessions 被调，作为「第一轮对账已落地」的确定性信号。
        val listBefore = listCallsBefore.get()
        failGate.countDown()
        awaitUntil(message = "异常路径先跑完对账") { listCallsBefore.get() > listBefore }
        pump()
        // abort 晚到 409 确认：若前一次 finalize（stopAcknowledged=false）已锁死 finishRunOnce，
        // 或落了 StopUnknown 错误横幅，Cancelled 清理将永远不执行。
        abortGate.countDown()
        pump()
        awaitUntil(message = "abort 409 后最终清理") {
            val s = store.state.value
            s.recoverableSends.isEmpty() && s.errorMessage == null && s.messages.none { it.streaming }
        }
        pump()
        val state = store.state.value
        assertTrue("abort 409 确认后不得残留 recoverable: ${state.recoverableSends}", state.recoverableSends.isEmpty())
        assertTrue(
            "abort 409 确认后失败气泡必须清除: ${state.messages.map { "${it.role}:${it.failed}" }}",
            state.messages.filter { it.role == top.xlaw.fachuan.core.model.ChatRole.Assistant }.none { it.failed },
        )
        assertNull("abort 409 确认后错误横幅必须清空", state.errorMessage)
    }

    // ── R2 N-04：重试收到 duplicate_message 自动对账清残留 ──────────────

    @Test
    fun retryDuplicateMessageReconcilesClearsRecoverableAndShowsServerAnswer() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"))
        store.selectSession("sA")
        pump()
        // 首次发送失败（提问已落库，但无回答）→ 留失败气泡 + recoverable
        api.sendImpl = { _, _, _, _, _, _ -> throw ApiError.Transport(IOException("lost")) }
        assertTrue(sendText("我的问题"))
        pump()
        awaitUntil(message = "失败保留") { store.state.value.recoverableSends.size == 1 }
        pump()
        val snapshot = store.state.value.recoverableSends.single()
        val firstKey = snapshot.idempotencyKey

        // 服务端此时已有历史：用户行 + 同轮回答（其它客户端/迟到完成）
        api.history["sA"] = listOf(
            AgentHistoryMessage(messageId = 3, role = "user", content = "我的问题"),
            AgentHistoryMessage(messageId = 4, role = "assistant", content = "已有回答", agentKind = "pi"),
        )
        // 同键重试被服务端判 duplicate_message（仅一帧 error，无 done）
        api.sendImpl = { sid, _, _, _, onFrame, _ ->
            onFrame(
                sseFrame(
                    1,
                    AgentStreamEvent(
                        type = "error",
                        sessionId = sid,
                        code = "duplicate_message",
                        message = "duplicate_message",
                    ),
                ),
            )
        }
        assertTrue(store.retryFailedSend(snapshot.id))
        pump()
        awaitUntil(message = "duplicate 对账完成") {
            val s = store.state.value
            !s.streaming && s.recoverableSends.isEmpty() && s.messages.any { it.serverId == 4 }
        }
        pump()
        val state = store.state.value
        assertEquals("重试必须复用原幂等键", firstKey, api.sentMessages.last().idempotencyKey)
        assertTrue("duplicate 后不得留未确认条: ${state.recoverableSends}", state.recoverableSends.isEmpty())
        assertTrue(
            "duplicate 后本地失败占位应被历史回答收编/移除: ${state.messages.map {
                "${it.role}:${it.serverId}:${it.failed}:${it.content}"
            }}",
            state.messages.none {
                it.role == top.xlaw.fachuan.core.model.ChatRole.Assistant && it.serverId == null
            },
        )
        assertNull("历史已有回答时清错误横幅", state.errorMessage)
    }

    @Test
    fun retryDuplicateMessageWithoutServerAnswerKeepsPersistentFailedBubbleAndRecoverable() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"))
        store.selectSession("sA")
        pump()
        api.sendImpl = { _, _, _, _, _, _ -> throw ApiError.Transport(IOException("lost")) }
        assertTrue(sendText("我的问题"))
        pump()
        awaitUntil(message = "失败保留") { store.state.value.recoverableSends.size == 1 }
        pump()
        val snapshot = store.state.value.recoverableSends.single()

        // 历史只有已落库的用户行（如 cline 这轮没产出回答）
        api.history["sA"] = listOf(AgentHistoryMessage(messageId = 3, role = "user", content = "我的问题"))
        api.sendImpl = { sid, _, _, _, onFrame, _ ->
            onFrame(
                sseFrame(
                    1,
                    AgentStreamEvent(
                        type = "error",
                        sessionId = sid,
                        code = "duplicate_message",
                        message = "duplicate_message",
                    ),
                ),
            )
        }
        assertTrue(store.retryFailedSend(snapshot.id))
        pump()
        awaitUntil(message = "duplicate 对账完成") {
            val s = store.state.value
            !s.streaming && s.messages.any {
                it.role == top.xlaw.fachuan.core.model.ChatRole.Assistant && it.failed &&
                    it.content == AppSessionStore.DUPLICATE_NO_ANSWER_TEXT
            }
        }
        pump()
        val state = store.state.value
        // N-R3-01：无落库回答不得静默清光 —— 保留持久失败提示气泡 + 原稿可「取回编辑」
        val noticeBubble = state.messages.single {
            it.role == top.xlaw.fachuan.core.model.ChatRole.Assistant && it.serverId == null
        }
        assertTrue("duplicate 无回答时必须留失败提示气泡", noticeBubble.failed)
        assertEquals(AppSessionStore.DUPLICATE_NO_ANSWER_TEXT, noticeBubble.content)
        assertEquals(snapshot.id, noticeBubble.sendSnapshotId)
        assertEquals(1, state.recoverableSends.size)
        assertEquals(snapshot.id, state.recoverableSends.single().id)
        assertEquals(3, state.messages.first { it.role == top.xlaw.fachuan.core.model.ChatRole.User }.serverId)
        assertNotNull("提示文案必须可读", state.errorMessage)
        assertTrue(
            "告知应为已提交/核对语义: ${state.errorMessage}",
            state.errorMessage!!.contains("已提交") || state.errorMessage!!.contains("核对"),
        )
        // 取回原稿（不再把 outbox finish(true) 清掉）
        assertTrue("duplicate 无回答必须可取回原稿", store.recoverFailedSend(snapshot.id))
        pump()
        assertEquals("我的问题", store.state.value.draft?.text)
        assertTrue(store.state.value.recoverableSends.isEmpty())
        assertNull(store.state.value.errorMessage)
    }

    // ── R2 N-05：token 过期 + 断网发送不登出、保留草稿 ─────────────────

    @Test
    fun expiredTokenWithTransportFailureOnSendDoesNotLogoutAndKeepsDraft() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"))
        store.selectSession("sA")
        pump()
        store.editDraft { it.copy(text = "断网保留我") }
        api.failSend = ApiError.Transport(IOException("offline"))
        assertTrue(store.send())
        pump()
        awaitUntil(message = "发送失败收尾") {
            val s = store.state.value
            !s.streaming && !s.errorMessage.isNullOrBlank()
        }
        pump()
        val state = store.state.value
        assertFalse("网络错误绝不能当登录失效登出", state.loggedOutByAuth)
        assertEquals("alice", state.user?.username)
        assertEquals("sA", state.currentSessionId)
        // 原稿在 recoverableSends 里可重试/取回（stage 后编辑区为新的空稿，DR-09 口径）
        assertEquals("断网保留我", state.recoverableSends.single().draft.text)
        assertTrue(
            "失败文案应为网络/发送失败语义: ${state.errorMessage}",
            state.errorMessage!!.contains("网络") || state.errorMessage!!.contains("发送失败"),
        )
    }

    // ── D-07 loadHistory 合并 ────────────────────────────────────────────

    @Test
    fun selectSessionHistoryMergeKeepsStreamingPlaceholderAndLocalFailedBubble() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"), session("sB"))
        store.selectSession("sA")
        pump()
        val started = java.util.concurrent.CountDownLatch(1)
        val release = java.util.concurrent.CountDownLatch(1)
        api.sendImpl = { sid, _, _, _, onFrame, _ ->
            onFrame(sseFrame(null, AgentStreamEvent(type = "delta", sessionId = sid, agent = "pi", content = "流式中")))
            started.countDown()
            release.await()
        }
        assertTrue(sendText("我的问题"))
        pump()
        awaitUntil(message = "流式开始") { started.count == 0L && store.state.value.streaming }
        // 历史里已有同样的 user 行（落库慢/重入）
        api.history["sA"] = listOf(
            AgentHistoryMessage(messageId = 3, role = "user", content = "我的问题"),
        )
        // 重选当前会话触发 loadHistory（流式占位仍在视图里）
        store.selectSession("sA")
        pump()
        awaitUntil(message = "历史返回") { !store.state.value.loadingHistory }
        pump()
        val state = store.state.value
        // 流式助手占位保留（不被历史整表覆盖）
        val streaming = state.messages.filter { it.streaming }
        assertEquals(1, streaming.size)
        assertEquals("流式中", streaming.single().content)
        // 本地 user 气泡被回填 serverId，不重复
        val users = state.messages.filter { it.role == top.xlaw.fachuan.core.model.ChatRole.User }
        assertEquals(1, users.size)
        assertEquals(3, users.single().serverId)
        release.countDown()
        Thread.sleep(30)
        pump()
    }

    // ── D-08 审批/提问提交结果 ───────────────────────────────────────────

    @Test
    fun approvalFailureKeepsCardAndSuccessRemovesWithTombstone() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"), session("sB"))
        store.selectSession("sA")
        pump()
        api.pendingApprovalsImpl = {
            listOf(PendingApproval(approvalId = "ap-1", sessionId = "sA", toolName = "t"))
        }
        store.refreshPending()
        pump()
        awaitUntil(message = "待办加载") { store.state.value.approvals.size == 1 }

        api.decideImpl = { _, _, _ -> ApprovalDecideResult(success = false, approved = false, error = "无权审批该请求") }
        store.decideApproval("ap-1", true)
        pump()
        awaitUntil(
            message = "失败结果 err=${store.state.value.errorMessage} appr=${store.state.value.approvals.size}",
        ) {
            store.state.value.errorMessage == "无权审批该请求"
        }
        pump()
        assertEquals(listOf("ap-1"), store.state.value.approvals.map { it.approvalId })
        assertTrue(store.state.value.submittingApprovalIds.isEmpty())

        // 成功后移除卡片并留墓碑（去重/回放不复活）
        api.decideImpl = { _, _, _ -> ApprovalDecideResult(success = true, approved = true) }
        store.clearError()
        store.decideApproval("ap-1", true)
        pump()
        awaitUntil(message = "审批完成") { store.state.value.approvals.isEmpty() }
        assertTrue(store.state.value.submittingApprovalIds.isEmpty())
        // 迟到回放/补拉不得复活
        api.pendingApprovalsImpl = { listOf(PendingApproval(approvalId = "ap-1", sessionId = "sA", toolName = "t")) }
        store.selectSession("sA")
        pump()
        awaitUntil(message = "补拉完成") { !store.state.value.loadingHistory }
        pump()
        assertTrue(store.state.value.approvals.isEmpty())
    }

    @Test
    fun questionAcceptedWithNoteShowsNoticeAndFailureKeepsCard() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"))
        store.selectSession("sA")
        pump()
        api.pendingQuestionsImpl = {
            listOf(PendingQuestion(questionId = "q-1", sessionId = "sA", questions = listOf(QuestionSpec("x", "问"))))
        }
        store.refreshPending()
        pump()
        awaitUntil(message = "待办加载") { store.state.value.questions.size == 1 }

        api.answerImpl = { _, _, _ -> QuestionAnswerReceipt(success = false, accepted = null, error = "提问不存在/无权") }
        store.answerQuestion("q-1", emptyList())
        pump()
        awaitUntil(message = "失败结果") { store.state.value.errorMessage == "提问不存在/无权" }
        pump()
        assertEquals(1, store.state.value.questions.size)
        assertTrue(store.state.value.submittingQuestionIds.isEmpty())

        // success=false 但 accepted=true + note：算提交成功，移除卡片并提示 note
        api.answerImpl = { _, _, _ ->
            QuestionAnswerReceipt(success = false, accepted = true, note = "回答已记录，但本轮已超时继续")
        }
        store.answerQuestion("q-1", emptyList())
        pump()
        awaitUntil(message = "超时补交成功") { store.state.value.questions.isEmpty() }
        assertEquals("回答已记录，但本轮已超时继续", store.state.value.statusNotice)
        assertTrue(store.state.value.submittingQuestionIds.isEmpty())
        // 迟到回放不复活
        store.refreshPending()
        pump()
        assertTrue(store.state.value.questions.isEmpty())
    }

    // ── D-09 失败发送闭环 ───────────────────────────────────────────────

    @Test
    fun preSubmitFailureRollsBackDraftAndRemovesLocalBubbles() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"))
        store.selectSession("sA")
        pump()
        store.editDraft { it.copy(text = "重要问题") }
        api.createSessionImpl = { _, _, _ -> throw ApiError.Transport(IOException("offline")) }
        // 强制走新建分支
        store.newLocalDraft()
        pump()
        store.editDraft { it.copy(text = "重要问题") }
        assertTrue(store.send())
        pump()
        awaitUntil(message = "回滚完成") { !store.state.value.streaming && store.state.value.draft?.text == "重要问题" }
        pump()
        val state = store.state.value
        assertEquals("重要问题", state.draft?.text)
        assertTrue(state.recoverableSends.isEmpty())
        assertTrue(state.messages.isEmpty())
        // N-R3-02：Creating 阶段断网（ApiError.Transport）给网络文案，不误报「未确认会话是否已创建」
        assertEquals(ErrorCopy.NETWORK_FAILED_DRAFT_KEPT, state.errorMessage)
        assertTrue(state.errorMessage!!.contains("网络"))
        assertFalse(state.errorMessage!!.contains("未确认会话是否已创建"))
        assertFalse("断网不给登录失效登出", state.loggedOutByAuth)
        assertEquals("alice", state.user?.username)
    }

    @Test
    fun creatingStageNonNetworkFailureStillReportsCreationUnknown() {
        assertNull(loginBlocking("alice"))
        seedSessions()
        store.newLocalDraft()
        pump()
        store.editDraft { it.copy(text = "创建响应丢失") }
        api.createSessionImpl = { _, _, _ -> throw ApiError.Http(500, "bad gateway") }
        assertTrue(store.send())
        pump()
        awaitUntil(message = "创建失败回滚") { !store.state.value.streaming && store.state.value.draft?.text == "创建响应丢失" }
        pump()
        val state = store.state.value
        assertEquals("创建响应丢失", state.draft?.text)
        assertTrue(state.recoverableSends.isEmpty())
        assertTrue(state.messages.isEmpty())
        assertTrue(state.errorMessage!!.contains("未确认会话是否已创建"))
    }

    @Test
    fun uploadFailureRollsBackBeforeSubmission() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"))
        store.selectSession("sA")
        pump()
        val attachment = top.xlaw.fachuan.core.model.OutgoingAttachment(
            id = "a1",
            filename = "证据.pdf",
            mime = "application/pdf",
            data = byteArrayOf(1, 2, 3),
        )
        store.attachFile(attachment)
        store.editDraft { it.copy(text = "带附件的问题") }
        api.uploadImpl = { _, _, _, _ -> throw ApiError.Http(500, "upload failed") }
        assertTrue(store.send())
        pump()
        awaitUntil(
            message = "上传失败回滚 stream=${store.state.value.streaming} err=${store.state.value.errorMessage} " +
                "draft=${store.state.value.draft?.text} msgs=${store.state.value.messages.size}",
        ) {
            !store.state.value.streaming && store.state.value.errorMessage != null
        }
        pump()
        val state = store.state.value
        assertEquals("带附件的问题", state.draft?.text)
        assertEquals(1, state.draft?.attachments?.size)
        assertTrue(state.recoverableSends.isEmpty())
        assertTrue(state.messages.isEmpty())
        assertTrue(api.sentMessages.isEmpty())
    }

    @Test
    fun postSubmitFailureKeepsRecoverableSnapshotAndRetryReusesIdempotencyKey() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"))
        store.selectSession("sA")
        pump()
        store.editDraft { it.copy(text = "会失败的问题") }
        api.sendImpl = { _, _, _, _, _, _ -> throw ApiError.Transport(IOException("lost")) }
        assertTrue(store.send())
        pump()
        awaitUntil(message = "失败并保留 outbox") { store.state.value.recoverableSends.size == 1 }
        pump()
        val firstKey = api.sentMessages.single().idempotencyKey
        assertNotNull(firstKey)
        val snapshot = store.state.value.recoverableSends.single()
        assertEquals(firstKey, snapshot.idempotencyKey)
        assertEquals("", store.state.value.draft?.text)
        assertFalse(store.state.value.streaming)

        // 同键重试：复用原快照 + 原 idempotencyKey（且不重新 stage 新键）
        val finished = java.util.concurrent.CountDownLatch(1)
        api.sendImpl = { sid, _, _, _, onFrame, _ ->
            onFrame(sseFrame(3, doneEvent(77, sessionId = sid)))
            finished.countDown()
        }
        val okRetry = store.retryFailedSend(snapshot.id)
        pump()
        assertTrue("retryFailedSend 返回 false", okRetry)
        awaitUntil(message = "重试完成") {
            finished.count == 0L && !store.state.value.streaming && store.state.value.recoverableSends.isEmpty()
        }
        pump()
        assertEquals(2, api.sentMessages.size)
        assertEquals(firstKey, api.sentMessages[1].idempotencyKey)
        assertEquals(api.sentMessages[0].message, api.sentMessages[1].message)
        assertEquals(
            77,
            store.state.value.messages.last {
                it.role == top.xlaw.fachuan.core.model.ChatRole.Assistant
            }.serverId,
        )
    }

    @Test
    fun recoverFailedSendRestoresOriginalDraft() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"))
        store.selectSession("sA")
        pump()
        store.editDraft { it.copy(text = "取回我") }
        api.sendImpl = { _, _, _, _, _, _ -> throw ApiError.Transport(IOException("lost")) }
        assertTrue(store.send())
        pump()
        awaitUntil(message = "失败保留") { store.state.value.recoverableSends.size == 1 }
        pump()
        val snapshot = store.state.value.recoverableSends.single()
        assertTrue(store.recoverFailedSend(snapshot.id))
        pump()
        val state = store.state.value
        assertEquals("取回我", state.draft?.text)
        assertTrue(state.recoverableSends.isEmpty())
        assertNull(state.errorMessage)
    }

    @Test
    fun retryRefusesCreationUnknownWithoutSessionId() {
        assertNull(loginBlocking("alice"))
        seedSessions()
        store.newLocalDraft()
        pump()
        store.editDraft { it.copy(text = "新建会话的问题") }
        api.createSessionImpl = { _, _, _ -> throw ApiError.Transport(IOException("offline")) }
        assertTrue(store.send())
        pump()
        awaitUntil(message = "创建失败回滚") { !store.state.value.streaming && store.state.value.draft?.text == "新建会话的问题" }
        // 无声明的可重试快照时 retry 返回 false；若 outbox 有（creationUnknown 会 finish(false) 回滚→outbox 空）
        assertTrue(store.state.value.recoverableSends.isEmpty())
        assertFalse(store.retryFailedSend("nonexistent"))
    }

    // ── D-11 删除会话拦截与清理 ──────────────────────────────────────────

    @Test
    fun deleteSessionRejectsActiveRunAndResetsScopeAfterward() {
        assertNull(loginBlocking("alice"))
        api.sessions = listOf(
            session("sA", origin = "case", caseId = 42, scopeName = "张三案"),
            session("sB"),
        )
        store.refreshSessions()
        awaitUntil(message = "sessions 加载") { store.state.value.sessionsLoaded && store.state.value.sessions.size == 2 }
        pump()
        store.selectSession("sA")
        pump()
        assertEquals(SessionScope.Kind.Case, store.state.value.scope.kind)

        val started = java.util.concurrent.CountDownLatch(1)
        val release = java.util.concurrent.CountDownLatch(1)
        api.sendImpl = { sid, _, _, _, onFrame, _ ->
            onFrame(sseFrame(null, AgentStreamEvent(type = "delta", sessionId = sid, agent = "pi", content = "x")))
            started.countDown()
            release.await()
            onFrame(sseFrame(9, doneEvent(60, sessionId = sid)))
        }
        assertTrue(sendText())
        pump()
        awaitUntil(message = "流式开始") { started.count == 0L && store.state.value.streaming }

        store.deleteSession("sA")
        pump()
        assertTrue(api.deletedSessions.isEmpty())
        assertTrue(store.state.value.errorMessage!!.contains("正在回答中"))
        assertEquals(2, store.state.value.sessions.size)

        // 结束本轮后删除当前案件会话 → scope 重置为 chat，列表/消息/水位/草稿全部清理
        store.clearError()
        release.countDown()
        awaitUntil(
            message = "本轮结束 streaming=${store.state.value.streaming} rec=${store.state.value.recoverableSends.size} " +
                "err=${store.state.value.errorMessage}",
        ) {
            !store.state.value.streaming && store.state.value.recoverableSends.isEmpty() && !store.state.value.loading
        }
        pump()
        store.deleteSession("sA")
        pump()
        awaitUntil(
            message = "删除完成 size=${store.state.value.sessions.size} deleted=${api.deletedSessions.size} " +
                "err=${store.state.value.errorMessage} cur=${store.state.value.currentSessionId}",
        ) {
            store.state.value.sessions.size == 1
        }
        val state = store.state.value
        assertEquals(listOf("sA"), api.deletedSessions.toList())
        assertNull(state.currentSessionId)
        assertEquals(SessionScope.chat, state.scope)
        assertTrue(state.messages.isEmpty())
        assertTrue(state.approvals.isEmpty())
        assertTrue(state.questions.isEmpty())
        assertNull(state.contextUsage)
        assertFalse(state.loadingHistory)
        assertTrue(state.draft?.key?.isLocal == true)
        assertEquals(SessionScope.Kind.Chat, state.draft?.key?.kind)
    }

    // ── D-12 stats / compact 代次 ────────────────────────────────────────

    @Test
    fun staleStatsAndCompactDoNotWriteToOtherSession() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"), session("sB"))
        store.selectSession("sA")
        pump()
        val statsGate = java.util.concurrent.CountDownLatch(1)
        api.statsImpl = { sessionId ->
            if (sessionId == "sA") {
                statsGate.await()
                SessionStats(contextUsedTokens = 80, contextTotalTokens = 100)
            } else {
                SessionStats(contextUsedTokens = 5, contextTotalTokens = 200)
            }
        }
        store.refreshStats()
        pump()
        store.selectSession("sB")
        pump()
        // 切会话立即重置水位
        assertNull(store.state.value.contextUsage)
        statsGate.countDown()
        Thread.sleep(30)
        pump()
        // A 的 stats 回包不得写到 B（B 会自己刷新成 5/200）
        awaitUntil(message = "B stats") { store.state.value.contextUsage?.used == 5 }
        assertEquals(200, store.state.value.contextUsage?.total)

        // compact 在途时切会话：结果只落 A
        val compactGate = java.util.concurrent.CountDownLatch(1)
        api.compactImpl = {
            compactGate.await()
            CompactReceipt(compacted = true, contextUsedTokens = 10, contextTotalTokens = 100)
        }
        store.selectSession("sA")
        pump()
        api.statsImpl = { SessionStats(contextUsedTokens = 80, contextTotalTokens = 100) }
        store.compactContext()
        pump()
        assertTrue(store.state.value.isCompacting)
        store.selectSession("sB")
        pump()
        assertFalse("切会话重置 isCompacting", store.state.value.isCompacting)
        compactGate.countDown()
        Thread.sleep(30)
        pump()
        // B 不受 A 的 compact 结果影响
        assertNotEquals(10, store.state.value.contextUsage?.used)
    }

    @Test
    fun refreshStatsWritesSessionStatsTokenBucketsIntoContextUsage() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"))
        store.selectSession("sA")
        pump()
        api.statsImpl = {
            SessionStats(
                inputTokens = 1_200,
                outputTokens = 340,
                cacheReadTokens = 18_000,
                cacheWriteTokens = 6_460,
                contextUsedTokens = 26_000,
                contextTotalTokens = 200_000,
                contextPercent = 13.0,
            )
        }
        store.refreshStats()
        awaitUntil(message = "stats 四类 token") { store.state.value.contextUsage?.cacheReadTokens == 18_000 }
        pump()
        val usage = store.state.value.contextUsage
        assertNotNull(usage)
        assertEquals(26_000, usage?.used)
        assertEquals(200_000, usage?.total)
        assertEquals(1_200, usage?.inputTokens)
        assertEquals(340, usage?.outputTokens)
        assertEquals(18_000, usage?.cacheReadTokens)
        assertEquals(6_460, usage?.cacheWriteTokens)
        // 18000 / (1200 + 18000 + 6460) = 70.1% → 70
        assertEquals(70, top.xlaw.fachuan.ui.bot.contextCacheHitPercent(usage!!))
    }

    @Test
    fun doneFrameOnlyUpdatesUsedTotalUntilStatsRefreshComesBack() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"))
        store.selectSession("sA")
        pump()
        val statsGate = java.util.concurrent.CountDownLatch(1)
        api.statsImpl = {
            statsGate.await()
            SessionStats(
                inputTokens = 10,
                outputTokens = 20,
                cacheReadTokens = 30,
                cacheWriteTokens = 40,
                contextUsedTokens = 120,
                contextTotalTokens = 1_000,
            )
        }
        api.sendImpl = { sid, _, _, _, emit, _ ->
            emit(
                sseFrame(
                    1,
                    AgentStreamEvent(
                        type = "done",
                        sessionId = sid,
                        messageId = 7,
                        finishReason = "ok",
                        contextUsedTokens = 120,
                        contextTotalTokens = 1_000,
                    ),
                ),
            )
        }
        assertTrue(sendText())
        awaitUntil(message = "done 更新水位") { store.state.value.contextUsage?.used == 120 }
        pump()
        // done 帧只给 used/total，不把流式增量冒充成四类（stats 未回时为 null）
        val afterDone = store.state.value.contextUsage
        assertEquals(1_000, afterDone?.total)
        assertNull(afterDone?.inputTokens)
        assertNull(afterDone?.outputTokens)
        assertNull(afterDone?.cacheReadTokens)
        assertNull(afterDone?.cacheWriteTokens)
        // stats 回包后由 refreshStatsFor 填上四类
        statsGate.countDown()
        awaitUntil(message = "stats 回包填四类") { store.state.value.contextUsage?.cacheWriteTokens == 40 }
        pump()
        val usage = store.state.value.contextUsage
        assertEquals(10, usage?.inputTokens)
        assertEquals(20, usage?.outputTokens)
        assertEquals(30, usage?.cacheReadTokens)
        assertEquals(40, usage?.cacheWriteTokens)
    }

    @Test
    fun confirmedSendRefreshesStatsSoBadgeShowsFourTokenBuckets() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"))
        var refreshPhaseAfterSend = false
        api.statsImpl = {
            if (refreshPhaseAfterSend) {
                SessionStats(
                    inputTokens = 1_200,
                    outputTokens = 340,
                    cacheReadTokens = 18_000,
                    cacheWriteTokens = 6_460,
                    contextUsedTokens = 26_000,
                    contextTotalTokens = 200_000,
                )
            } else {
                SessionStats(contextUsedTokens = 1, contextTotalTokens = 100)
            }
        }
        store.selectSession("sA")
        pump()
        // 等 selectSession 触发的历史加载 + 首轮 stats 落定，避免把切会话的刷新误当成发送收尾的刷新。
        awaitUntil(message = "selectSession 首轮 stats") {
            !store.state.value.loadingHistory && store.state.value.contextUsage?.used == 1
        }
        pump()
        refreshPhaseAfterSend = true

        api.sendImpl = { sid, _, _, _, emit, _ ->
            emit(
                sseFrame(
                    1,
                    AgentStreamEvent(
                        type = "done",
                        sessionId = sid,
                        messageId = 7,
                        finishReason = "ok",
                        contextUsedTokens = 26_000,
                        contextTotalTokens = 200_000,
                    ),
                ),
            )
        }
        assertTrue(sendText())
        // 不手动 refreshStats：必须由发送确认收尾自动刷新 stats 才能拿到四类 token。
        awaitUntil(message = "发送确认后自动刷新 stats") {
            store.state.value.contextUsage?.cacheReadTokens == 18_000
        }
        pump()
        val usage = store.state.value.contextUsage
        assertNotNull(usage)
        assertEquals(26_000, usage?.used)
        assertEquals(200_000, usage?.total)
        assertEquals(1_200, usage?.inputTokens)
        assertEquals(340, usage?.outputTokens)
        assertEquals(18_000, usage?.cacheReadTokens)
        assertEquals(6_460, usage?.cacheWriteTokens)
        // 18000 / (1200 + 18000 + 6460) = 70.1% → 70
        assertEquals(70, top.xlaw.fachuan.ui.bot.contextCacheHitPercent(usage!!))
    }

    @Test
    fun newLocalDraftConfirmedSendRefreshesStatsForBoundSession() {
        assertNull(loginBlocking("alice"))
        seedSessions()
        store.newLocalDraft()
        pump()
        api.statsImpl = { sessionId ->
            if (sessionId.startsWith("sess-new-")) {
                SessionStats(
                    inputTokens = 100,
                    outputTokens = 50,
                    cacheReadTokens = 900,
                    cacheWriteTokens = 25,
                    contextUsedTokens = 2_000,
                    contextTotalTokens = 100_000,
                )
            } else {
                SessionStats()
            }
        }
        api.sendImpl = { sid, _, _, _, emit, _ ->
            emit(sseFrame(null, AgentStreamEvent(type = "delta", sessionId = sid, agent = "pi", content = "答")))
            emit(
                sseFrame(
                    9,
                    AgentStreamEvent(
                        type = "done",
                        sessionId = sid,
                        messageId = 33,
                        finishReason = "ok",
                        contextUsedTokens = 2_000,
                        contextTotalTokens = 100_000,
                    ),
                ),
            )
        }
        assertTrue(sendText("新对话第一问"))
        awaitUntil(message = "新会话首轮收尾后自动刷 stats") {
            store.state.value.contextUsage?.cacheReadTokens == 900
        }
        pump()
        val state = store.state.value
        assertNotNull(state.currentSessionId)
        val usage = state.contextUsage
        assertNotNull(usage)
        assertEquals(2_000, usage?.used)
        assertEquals(100_000, usage?.total)
        assertEquals(100, usage?.inputTokens)
        assertEquals(50, usage?.outputTokens)
        assertEquals(900, usage?.cacheReadTokens)
        assertEquals(25, usage?.cacheWriteTokens)
    }

    private fun assertNotEquals(unexpected: Int?, actual: Int?) {
        assertFalse("不应等于 $unexpected", unexpected == actual)
    }

    // ── Web token 换号 ───────────────────────────────────────────────────

    @Test
    fun webTokenUpdateDifferentAccountRebindsAndClearsOldState() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("s1"))
        store.selectSession("s1")
        pump()
        assertNotNull(store.state.value.user)

        // Web 拿到 bob 的 token
        store.onWebTokenUpdate("a.bob.c", "refresh-bob")
        pump()
        awaitUntil(message = "Web 换号绑定") { store.state.value.user?.username == "bob" }
        pump()
        val state = store.state.value
        assertEquals(2, state.user?.id)
        assertTrue(state.sessions.isEmpty())
        assertNull(state.currentSessionId)
        assertTrue(state.messages.isEmpty())
        assertFalse(state.loggedOutByAuth)
    }

    // ── 401 统一登出 ─────────────────────────────────────────────────────

    @Test
    fun unauthorizedResponseRunsSingleLogoutAndClearsState() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("s1"))
        store.selectSession("s1")
        pump()
        api.listSessionsImpl = { throw ApiError.Unauthorized }
        store.refreshSessions()
        pump()
        awaitUntil(message = "统一登出") { store.state.value.loggedOutByAuth }
        pump()
        val state = store.state.value
        assertTrue(state.loggedOutByAuth)
        assertNull(state.user)
        assertNull(state.accountId)
        assertTrue(state.sessions.isEmpty())
        assertNull(state.currentSessionId)
        assertTrue(state.messages.isEmpty())
        assertTrue(state.recoverableSends.isEmpty())
        // auth 凭证也被清掉（不留下半登出状态）
        val deadline = System.currentTimeMillis() + 2000
        while (tokenStore.load() != null && System.currentTimeMillis() < deadline) Thread.sleep(5)
        assertNull(tokenStore.load())
    }

    // ── DeltaBuffer 合帧 ────────────────────────────────────────────────

    @Test
    fun deltaBatchingPreservesOrderAndFlushesBeforeControlFrames() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"))
        store.selectSession("sA")
        pump()
        api.sendImpl = { sid, _, _, _, onFrame, _ ->
            fun delta(text: String) =
                onFrame(sseFrame(null, AgentStreamEvent(type = "delta", sessionId = sid, agent = "pi", content = text)))
            fun thinking(text: String) = onFrame(
                sseFrame(null, AgentStreamEvent(type = "thinking", sessionId = sid, agent = "pi", content = text)),
            )
            delta("第")
            delta("一")
            delta("段")
            thinking("思")
            thinking("考")
            onFrame(
                sseFrame(
                    12,
                    AgentStreamEvent(type = "error", sessionId = sid, code = "upstream_timeout", message = "上游超时"),
                ),
            )
            delta("尾巴")
            onFrame(sseFrame(13, doneEvent(91, sessionId = sid)))
        }
        assertTrue(sendText())
        pump()
        awaitUntil(message = "流式结束") {
            !store.state.value.streaming &&
                store.state.value.messages.any { it.serverId == 91 }
        }
        pump()
        val assistant = store.state.value.messages.last { it.role == top.xlaw.fachuan.core.model.ChatRole.Assistant }
        assertEquals("第一段尾巴", assistant.content)
        assertEquals("思考", assistant.thinking)
        assertTrue("error 帧后的 done 不能确认", assistant.failed)
        assertEquals("上游模型响应超时，请稍后重试", store.state.value.errorMessage)
        assertEquals(1, store.state.value.recoverableSends.size)
    }

    @Test
    fun longStreamingContentWidensFlushWindowButControlFramesFlushImmediately() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sLong"))
        store.selectSession("sLong")
        pump()
        val started = java.util.concurrent.CountDownLatch(1)
        val release = java.util.concurrent.CountDownLatch(1)
        val captured = AtomicReference<(SSEFrame) -> Unit>()
        api.sendImpl = { _, _, _, _, onFrame, _ ->
            captured.set(onFrame)
            started.countDown()
            release.await()
        }
        assertTrue(sendText())
        pump()
        awaitUntil(message = "sendImpl 已启动") { started.count == 0L }
        val onFrame = captured.get()!!
        // 一次性灌入 4500 字：累计长度跨过 4k 门槛 → 下一批合帧窗口放宽到 120ms。
        onFrame(
            sseFrame(
                null,
                AgentStreamEvent(type = "delta", sessionId = "sLong", agent = "pi", content = "长".repeat(4_500)),
            ),
        )
        scheduler.runCurrent()
        fun assistantContent(): String =
            store.state.value.messages.lastOrNull { it.role == top.xlaw.fachuan.core.model.ChatRole.Assistant }
                ?.content.orEmpty()
        assertEquals("合帧窗口内（0ms）不应提前刷新", "", assistantContent())
        scheduler.advanceTimeBy(50)
        scheduler.runCurrent()
        // 旧固定 33ms 窗口此时已经冲刷；自适应后 50ms 仍在 120ms 窗口内。
        assertEquals("50ms 时仍应处于 120ms 自适应窗口内", "", assistantContent())
        scheduler.advanceTimeBy(40)
        scheduler.runCurrent()
        assertEquals("90ms 时仍应处于 120ms 自适应窗口内", "", assistantContent())
        scheduler.advanceTimeBy(40)
        scheduler.runCurrent()
        assertEquals("越过 120ms 窗口后必须完整冲刷且不丢字", 4_500, assistantContent().length)
        // 控制帧不受窗口约束：done 帧到来时立即 flush + 结算。
        onFrame(
            sseFrame(
                null,
                AgentStreamEvent(type = "delta", sessionId = "sLong", agent = "pi", content = "尾"),
            ),
        )
        onFrame(sseFrame(21, doneEvent(77, sessionId = "sLong")))
        release.countDown()
        pump()
        awaitUntil(message = "流式结束") {
            !store.state.value.streaming &&
                store.state.value.messages.any { it.serverId == 77 }
        }
        assertEquals(4_501, assistantContent().length)
    }

    // ── C-01 账号级缓存接线（PR #801 SessionCacheRepository 新 API） ─────────

    @Test
    fun cacheReadsAreScopedByAccountAfterUnauthorizedThenLoginOtherAccount() {
        val (dao, cache) = newCache()
        store = newStore(sessionCache = cache)
        assertNull(loginBlocking("alice"))
        val aliceAccount = store.state.value.accountId!!
        seedSessions(session("s1"))
        api.history["s1"] = listOf(AgentHistoryMessage(messageId = 1, role = "user", content = "alice 的问题"))
        store.selectSession("s1")
        pump()
        awaitUntil(message = "alice 历史落缓存") {
            !store.state.value.loadingHistory && store.state.value.messages.isNotEmpty()
        }
        // 缓存按 alice 的账号命名空间写入（不是 __legacy__）
        assertEquals(
            listOf("s1"),
            kotlinx.coroutines.runBlocking {
                cache.loadSessions(aliceAccount)
            }.map { it.sessionId },
        )
        assertEquals(
            listOf("alice 的问题"),
            kotlinx.coroutines.runBlocking { cache.loadHistory(aliceAccount, "s1") }.map { it.content },
        )
        assertTrue(dao.sessions.keys.none { it.first == LEGACY_CACHE_ACCOUNT_ID })
        assertTrue(dao.messages.keys.none { it.first == LEGACY_CACHE_ACCOUNT_ID })

        // 401：统一登出走 beginLogout 的 clearAll()（#802 口径），两张缓存表全部清空
        api.listSessionsImpl = { throw ApiError.Unauthorized }
        store.refreshSessions()
        pump()
        awaitUntil(message = "401 统一登出") { store.state.value.loggedOutByAuth }

        // 登录 bob：api 离线兜底（抛传输错误）时只能读缓存，绝不能读到 alice 的数据
        api.listSessionsImpl = null
        api.sessions = emptyList()
        api.historyImpl = { _, _, _ -> throw ApiError.Transport(IOException("offline")) }
        assertNull(loginBlocking("bob"))
        val bobAccount = store.state.value.accountId!!
        assertTrue("alice 的缓存命名空间与 bob 不同", bobAccount != aliceAccount)
        // 模拟 alice 的缓存行仍留在其账号命名空间（例如清理前被其他进程/时序写回）：bob 也读不到
        kotlinx.coroutines.runBlocking {
            cache.saveSessions(aliceAccount, listOf(session("alice-s1")))
            cache.saveHistory(
                aliceAccount,
                "s1",
                listOf(AgentHistoryMessage(messageId = 9, role = "assistant", content = "alice 的旧消息")),
            )
        }
        store.refreshSessions()
        pump()
        awaitUntil(message = "bob 刷新完成") { store.state.value.sessionsLoaded && !store.state.value.loading }
        pump()
        assertTrue("bob 不得读到 alice 的会话缓存: ${store.state.value.sessions}", store.state.value.sessions.isEmpty())
        // 点会话（离线无服务端历史）：只可能读 bob 命名空间缓存 → 空，不得读到 alice 的旧消息
        store.selectSession("s1")
        pump()
        awaitUntil(message = "bob 历史加载结束") { !store.state.value.loadingHistory }
        pump()
        assertTrue(
            "bob 不得读到 alice 的历史缓存: ${store.state.value.messages.map {
                it.content
            }}",
            store.state.value.messages.isEmpty(),
        )
        // alice 的缓存行仍在其账号命名空间下（未被 bob 误删，bob 只是看不到）
        assertEquals(
            listOf("alice-s1"),
            kotlinx.coroutines.runBlocking { cache.loadSessions(aliceAccount) }.map { it.sessionId },
        )
        assertEquals(
            listOf("alice 的旧消息"),
            kotlinx.coroutines.runBlocking { cache.loadHistory(aliceAccount, "s1") }.map { it.content },
        )
    }

    @Test
    fun bindAccountSwitchClearsOldAccountCacheNamespace() {
        val (_, cache) = newCache()
        store = newStore(sessionCache = cache)
        assertNull(loginBlocking("alice"))
        val aliceAccount = store.state.value.accountId!!
        seedSessions(session("s1"))
        api.history["s1"] = listOf(AgentHistoryMessage(messageId = 1, role = "user", content = "alice 历史"))
        store.selectSession("s1")
        pump()
        awaitUntil(message = "alice 历史落缓存") {
            !store.state.value.loadingHistory &&
                store.state.value.messages.isNotEmpty()
        }

        // 换号（bob）：bindAccount 清掉旧账号（alice）缓存命名空间
        assertNull(loginBlocking("bob"))
        val bobAccount = store.state.value.accountId!!
        awaitAccountCacheEmpty(cache, aliceAccount)
        assertTrue(daoIsEmpty(cache, bobAccount))

        // bob 的会话/历史按 bob 命名空间写入，互不干扰
        seedSessions(session("b1"))
        api.history["b1"] = listOf(AgentHistoryMessage(messageId = 2, role = "user", content = "bob 历史"))
        store.selectSession("b1")
        pump()
        awaitUntil(message = "bob 历史落缓存") {
            !store.state.value.loadingHistory && store.state.value.messages.isNotEmpty()
        }
        assertEquals(
            listOf("b1"),
            kotlinx.coroutines.runBlocking { cache.loadSessions(bobAccount) }.map { it.sessionId },
        )
        assertTrue(kotlinx.coroutines.runBlocking { cache.loadSessions(aliceAccount) }.isEmpty())
    }

    private fun daoIsEmpty(cache: SessionCacheRepository, accountId: String): Boolean = kotlinx.coroutines.runBlocking {
        cache.loadSessions(accountId).isEmpty() && cache.loadHistory(accountId, "s1").isEmpty()
    }

    @Test
    fun webTokenUpdateDifferentAccountClearsOldCacheAndBindsNewNamespace() {
        val (_, cache) = newCache()
        store = newStore(sessionCache = cache)
        assertNull(loginBlocking("alice"))
        val aliceAccount = store.state.value.accountId!!
        seedSessions(session("s1"))
        api.history["s1"] = listOf(AgentHistoryMessage(messageId = 1, role = "user", content = "alice 历史"))
        store.selectSession("s1")
        pump()
        awaitUntil(message = "alice 历史落缓存") {
            !store.state.value.loadingHistory &&
                store.state.value.messages.isNotEmpty()
        }

        // Web 拿到 bob 的 token：restoreSession 校验为 bob → bindAccount 清理 alice 缓存命名空间
        store.onWebTokenUpdate("a.bob.c", "refresh-bob")
        pump()
        awaitUntil(message = "Web 换号绑定") { store.state.value.user?.username == "bob" }
        val bobAccount = store.state.value.accountId!!
        assertTrue(bobAccount != aliceAccount)
        awaitAccountCacheEmpty(cache, aliceAccount)
        // 新账号命名空间干净；随后 bob 写入只落 bob
        seedSessions(session("b1"))
        api.history["b1"] = listOf(AgentHistoryMessage(messageId = 2, role = "user", content = "bob 历史"))
        store.selectSession("b1")
        pump()
        awaitUntil(message = "bob 历史落缓存") {
            !store.state.value.loadingHistory && store.state.value.messages.isNotEmpty()
        }
        assertEquals(
            listOf("b1"),
            kotlinx.coroutines.runBlocking { cache.loadSessions(bobAccount) }.map { it.sessionId },
        )
        assertEquals(
            listOf("bob 历史"),
            kotlinx.coroutines.runBlocking { cache.loadHistory(bobAccount, "b1") }.map { it.content },
        )
        assertTrue(kotlinx.coroutines.runBlocking { cache.loadSessions(aliceAccount) }.isEmpty())
        assertTrue(kotlinx.coroutines.runBlocking { cache.loadHistory(aliceAccount, "s1") }.isEmpty())
    }

    @Test
    fun sameAccountWebTokenUpdateAndReloginDoNotClearCache() {
        val (_, cache) = newCache()
        store = newStore(sessionCache = cache)
        assertNull(loginBlocking("alice"))
        val aliceAccount = store.state.value.accountId!!
        seedSessions(session("s1"))
        api.history["s1"] = listOf(AgentHistoryMessage(messageId = 1, role = "user", content = "alice 历史"))
        store.selectSession("s1")
        pump()
        awaitUntil(message = "alice 历史落缓存") {
            !store.state.value.loadingHistory &&
                store.state.value.messages.isNotEmpty()
        }

        // 同账号 Web tokenUpdate（/organization/me 仍返回 alice）：不触发换号清理
        val tokenVersionBefore = store.state.value.tokenVersion
        store.onWebTokenUpdate("a.alice.c", "refresh-alice-2")
        pump()
        awaitUntil(message = "同账号 token 更新") {
            store.state.value.user?.username == "alice" &&
                store.state.value.tokenVersion > tokenVersionBefore
        }
        pump()
        Thread.sleep(50)
        pump()
        assertEquals(
            listOf("s1"),
            kotlinx.coroutines.runBlocking { cache.loadSessions(aliceAccount) }.map { it.sessionId },
        )
        assertEquals(
            listOf("alice 历史"),
            kotlinx.coroutines.runBlocking { cache.loadHistory(aliceAccount, "s1") }.map { it.content },
        )

        // 同账号再次登录（bindAccount 幂等提前返回）：也不清缓存
        assertNull(loginBlocking("alice"))
        pump()
        Thread.sleep(50)
        pump()
        assertEquals(
            listOf("s1"),
            kotlinx.coroutines.runBlocking { cache.loadSessions(aliceAccount) }.map { it.sessionId },
        )
        assertEquals(
            listOf("alice 历史"),
            kotlinx.coroutines.runBlocking { cache.loadHistory(aliceAccount, "s1") }.map { it.content },
        )
    }

    @Test
    fun cacheIsSkippedWhenAccountIdIsNotRestored() {
        val (dao, cache) = newCache()
        // 未登录（state.accountId == null）时，缓存里即使有 legacy / 任意账号数据，也不得读取或崩溃
        kotlinx.coroutines.runBlocking {
            cache.saveSessions(LEGACY_CACHE_ACCOUNT_ID, listOf(session("legacy-s1")))
            cache.saveHistory(
                LEGACY_CACHE_ACCOUNT_ID,
                "legacy-s1",
                listOf(AgentHistoryMessage(messageId = 1, role = "user", content = "legacy 旧数据")),
            )
            cache.saveSessions("acct-other", listOf(session("other-s1")))
        }
        store = newStore(sessionCache = cache)
        assertNull(store.state.value.accountId)
        api.listSessionsImpl = { throw ApiError.Transport(IOException("offline")) }
        api.historyImpl = { _, _, _ -> throw ApiError.Transport(IOException("offline")) }
        store.refreshSessions()
        pump()
        awaitUntil(message = "未登录刷新离线状态") { store.state.value.sessionsLoaded && !store.state.value.loading }
        pump()
        assertTrue(
            "accountId 为空不得读取 legacy/其它账号缓存: ${store.state.value.sessions}",
            store.state.value.sessions.isEmpty(),
        )
        // 未登录点会话：跳过缓存读取，也不抛异常
        store.selectSession("legacy-s1")
        pump()
        awaitUntil(message = "未登录历史离线状态") { !store.state.value.loadingHistory }
        pump()
        assertTrue(store.state.value.messages.isEmpty())
        // legacy 数据未被误删（无账号态只是跳过，不做跨账号清理）
        assertEquals(
            listOf("legacy-s1"),
            kotlinx.coroutines.runBlocking { cache.loadSessions(LEGACY_CACHE_ACCOUNT_ID) }.map { it.sessionId },
        )
        assertTrue(dao.sessions.isNotEmpty())
    }

    // ── N1：重生成 / 续写 ───────────────────────────────────────────────

    private fun seedHistory(sessionId: String, vararg rows: AgentHistoryMessage) {
        api.history[sessionId] = rows.toList()
    }

    @Test
    fun regenerateReplacesOldAnswerInPlaceAndPersistsSupersededOnRefresh() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"))
        api.history["sA"] = listOf(
            AgentHistoryMessage(messageId = 9, role = "user", content = "问题"),
            AgentHistoryMessage(messageId = 10, role = "assistant", content = "旧答案", agentKind = "pi"),
        )
        store.selectSession("sA")
        pump()
        awaitUntil(message = "历史加载") { store.state.value.messages.any { it.serverId == 10 } }
        pump()

        api.regenerateImpl = { sid, fromId, mode, agents, onFrame, _ ->
            assertEquals(10, fromId)
            assertEquals(RegenerateMode.Regenerate, mode)
            assertEquals(listOf("pi"), agents)
            onFrame(sseFrame(1, AgentStreamEvent(type = "meta", sessionId = sid, runId = "rg-1")))
            onFrame(sseFrame(null, AgentStreamEvent(type = "delta", sessionId = sid, content = "新答案")))
            onFrame(sseFrame(2, doneEvent(12, sessionId = sid)))
        }
        assertTrue(store.regenerate(10))
        pump()
        awaitUntil(message = "重生成完成") {
            val s = store.state.value
            !s.streaming && s.messages.any { it.serverId == 12 }
        }
        pump()
        val state = store.state.value
        val assistantContents = state.messages.filter { it.role == top.xlaw.fachuan.core.model.ChatRole.Assistant }
            .map { it.serverId to it.content }
        assertEquals("旧答案必须被新答案替换在同一位置: $assistantContents", listOf(12 to "新答案"), assistantContents)
        assertEquals("重生成不得产生新用户气泡", 1, state.messages.count { it.role == top.xlaw.fachuan.core.model.ChatRole.User })
        assertTrue("重生成不占 outbox", state.recoverableSends.isEmpty())
        assertEquals(1, api.regenerated.size)

        // 刷新历史时服务端旧行已标 superseded / 仍返回旧行，也不得复活
        api.history["sA"] = listOf(
            AgentHistoryMessage(messageId = 9, role = "user", content = "问题"),
            AgentHistoryMessage(messageId = 10, role = "assistant", content = "旧答案", agentKind = "pi"),
            AgentHistoryMessage(messageId = 12, role = "assistant", content = "新答案", agentKind = "pi"),
        )
        store.selectSession("sA")
        pump()
        awaitUntil(message = "历史刷新") { !store.state.value.loadingHistory }
        pump()
        val refreshed = store.state.value.messages.filter { it.role == top.xlaw.fachuan.core.model.ChatRole.Assistant }
        assertEquals(listOf(12 to "新答案"), refreshed.map { it.serverId to it.content })
    }

    @Test
    fun regenerateHidesOldBubbleWhileStreamingAndRestoresOnFailure() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"))
        api.history["sA"] = listOf(
            AgentHistoryMessage(messageId = 9, role = "user", content = "问题"),
            AgentHistoryMessage(messageId = 10, role = "assistant", content = "旧答案", agentKind = "pi"),
        )
        store.selectSession("sA")
        pump()
        awaitUntil { store.state.value.messages.any { it.serverId == 10 } }

        val started = java.util.concurrent.CountDownLatch(1)
        val release = java.util.concurrent.CountDownLatch(1)
        api.regenerateImpl = { sid, _, _, _, onFrame, _ ->
            onFrame(sseFrame(1, AgentStreamEvent(type = "delta", sessionId = sid, content = "半截新答")))
            started.countDown()
            release.await()
            onFrame(
                sseFrame(
                    2,
                    AgentStreamEvent(type = "error", sessionId = sid, code = "output_retries_exceeded", message = "x"),
                ),
            )
        }
        assertTrue(store.regenerate(10))
        pump()
        awaitUntil(message = "重生成流式开始") { started.count == 0L && store.state.value.streaming }
        // 流式中：旧回答本地被标 superseded（UI 隐藏），新占位在流
        val mid = store.state.value.messages
        val oldMid = mid.firstOrNull { it.serverId == 10 }
        assertTrue("流式中旧回答必须标 superseded", oldMid?.superseded == true)
        assertTrue(mid.any { it.streaming && it.role == top.xlaw.fachuan.core.model.ChatRole.Assistant })
        // 流式中再点重生成应被拒绝
        assertFalse(store.regenerate(10))

        release.countDown()
        pump()
        awaitUntil(message = "重生成失败结算") {
            val s = store.state.value
            !s.streaming && s.errorMessage?.contains("模型") == true
        }
        pump()
        val after = store.state.value
        val oldAfter = after.messages.first { it.serverId == 10 }
        assertFalse("失败必须恢复旧回答可见", oldAfter.superseded)
        assertEquals("旧答案", oldAfter.content)
        assertFalse("空占位必须移除", after.messages.any { it.streaming })
        assertTrue(
            "失败文案必须是中文兜底: ${after.errorMessage}",
            after.errorMessage!!.contains("模型多次尝试仍未产出有效回答"),
        )
        assertTrue(after.recoverableSends.isEmpty())
    }

    @Test
    fun regenerateContinueRequiresBodyAndPersistedAnswer() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"))
        api.history["sA"] = listOf(
            AgentHistoryMessage(messageId = 9, role = "user", content = "问题"),
            AgentHistoryMessage(messageId = 10, role = "assistant", content = "写到一半", agentKind = "pi"),
        )
        store.selectSession("sA")
        pump()
        awaitUntil { store.state.value.messages.any { it.serverId == 10 } }
        api.regenerateImpl = { sid, _, _, _, onFrame, _ ->
            onFrame(sseFrame(null, AgentStreamEvent(type = "delta", sessionId = sid, content = "接着写")))
            onFrame(sseFrame(2, doneEvent(13, sessionId = sid)))
        }
        assertTrue(store.regenerate(10, RegenerateMode.Continue))
        pump()
        awaitUntil { !store.state.value.streaming && store.state.value.messages.any { it.serverId == 13 } }
        assertEquals(RegenerateMode.Continue, api.regenerated.last().mode)
        assertEquals("接着写", store.state.value.messages.first { it.serverId == 13 }.content)
        // 对用户提问行发 continue 必须被本地拒绝
        assertFalse(store.regenerate(9, RegenerateMode.Continue))
        assertTrue(store.state.value.errorMessage!!.contains("已有正文"))
    }

    @Test
    fun regenerateRejectedWhenStreamingOrNoSessionOrUnknownMessage() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"))
        store.selectSession("sA")
        pump()
        assertFalse("列表为空时目标不存在", store.regenerate(999))
        assertTrue(store.state.value.errorMessage!!.contains("还没落库"))
        api.history["sA"] =
            listOf(AgentHistoryMessage(messageId = 10, role = "assistant", content = "答", agentKind = "pi"))
        store.selectSession("sA")
        pump()
        awaitUntil { store.state.value.messages.any { it.serverId == 10 } }

        val gate = java.util.concurrent.CountDownLatch(1)
        val started = java.util.concurrent.CountDownLatch(1)
        api.sendImpl = { sid, _, _, _, onFrame, _ ->
            onFrame(sseFrame(null, AgentStreamEvent(type = "delta", sessionId = sid, content = "x")))
            started.countDown()
            gate.await()
            onFrame(sseFrame(1, doneEvent(50, sessionId = sid)))
        }
        store.editDraft { it.copy(text = "并发问题") }
        assertTrue(store.send())
        pump()
        awaitUntil { started.count == 0L && store.state.value.streaming }
        assertFalse("流式中不得重生成", store.regenerate(10))
        assertTrue(store.state.value.errorMessage!!.contains("生成中"))
        gate.countDown()
        pump()
        awaitUntil { !store.state.value.streaming && store.state.value.recoverableSends.isEmpty() }

        // 无会话（新草稿）
        store.newLocalDraft()
        pump()
        assertFalse(store.regenerate(10))
        assertTrue(store.state.value.errorMessage!!.contains("请先选择会话"))
    }

    @Test
    fun regeneratePropagatesUnauthorizedToLogout() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"))
        api.history["sA"] =
            listOf(AgentHistoryMessage(messageId = 10, role = "assistant", content = "答", agentKind = "pi"))
        store.selectSession("sA")
        pump()
        awaitUntil { store.state.value.messages.any { it.serverId == 10 } }
        api.failRegenerate = ApiError.Unauthorized
        assertTrue(store.regenerate(10))
        pump()
        awaitUntil(message = "登出") { store.state.value.loggedOutByAuth }
        assertTrue(store.state.value.messages.isEmpty())
    }

    @Test
    fun regenerateStoppedRestoresOldAnswerAndClearsPlaceholder() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"))
        api.history["sA"] = listOf(
            AgentHistoryMessage(messageId = 9, role = "user", content = "问题"),
            AgentHistoryMessage(messageId = 10, role = "assistant", content = "旧答案", agentKind = "pi"),
        )
        store.selectSession("sA")
        pump()
        awaitUntil { store.state.value.messages.any { it.serverId == 10 } }
        val started = java.util.concurrent.CountDownLatch(1)
        val release = java.util.concurrent.CountDownLatch(1)
        api.regenerateImpl = { sid, _, _, _, onFrame, _ ->
            onFrame(sseFrame(null, AgentStreamEvent(type = "delta", sessionId = sid, content = "新")))
            started.countDown()
            release.await()
            onFrame(sseFrame(2, doneEvent(14, sessionId = sid)))
        }
        api.abortImpl = { AbortReceipt(success = true, disposition = "aborted") }
        assertTrue(store.regenerate(10))
        pump()
        awaitUntil { started.count == 0L && store.state.value.streaming }
        store.stop()
        pump()
        awaitUntil(message = "停止结算") {
            !store.state.value.streaming && store.state.value.messages.none { it.streaming }
        }
        release.countDown()
        Thread.sleep(30)
        pump()
        val state = store.state.value
        val old = state.messages.first { it.serverId == 10 }
        assertFalse("用户停止后旧回答应保持可见（未确认替换）", old.superseded)
        assertEquals("旧答案", old.content)
        assertEquals("重生成不占 outbox，停止也不留 recoverable", 0, state.recoverableSends.size)
    }

    // ── N4：工具单点取消 ─────────────────────────────────────────────────

    @Test
    fun cancelToolOkMarksCardStoppedAndEmitsNotice() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"))
        store.selectSession("sA")
        pump()
        val started = java.util.concurrent.CountDownLatch(1)
        val release = java.util.concurrent.CountDownLatch(1)
        api.sendImpl = { sid, _, _, _, onFrame, _ ->
            onFrame(
                sseFrame(
                    null,
                    AgentStreamEvent(
                        type = "tool_call",
                        sessionId = sid,
                        toolCallId = "call-7",
                        name = "web_search",
                        status = "running",
                    ),
                ),
            )
            started.countDown()
            release.await()
            onFrame(sseFrame(3, doneEvent(31, sessionId = sid)))
        }
        api.cancelToolImpl = { sid, callId ->
            assertEquals("sA", sid)
            assertEquals("call-7", callId)
            ToolCancelReceipt(ok = true, reason = "已请求取消，工具将在下一个检查点停下", toolCallId = callId)
        }
        assertTrue(sendText("查一下"))
        pump()
        awaitUntil(message = "工具开始") {
            store.state.value.streaming &&
                store.state.value.messages.any { it.role == top.xlaw.fachuan.core.model.ChatRole.Tool }
        }
        assertTrue(store.cancelTool("call-7"))
        pump()
        awaitUntil(message = "工具已停止") {
            store.state.value.messages.firstOrNull { it.role == top.xlaw.fachuan.core.model.ChatRole.Tool }
                ?.toolState == top.xlaw.fachuan.core.model.ToolState.Stopped
        }
        val tool = store.state.value.messages.first { it.role == top.xlaw.fachuan.core.model.ChatRole.Tool }
        assertFalse(tool.streaming)
        assertNotNull("停止时间必须补齐（耗时展示）", tool.toolEndedAt)
        assertNull(tool.toolCancelReason)
        assertEquals(listOf("sA" to "call-7"), api.cancelToolCalls.toList())
        assertTrue(store.state.value.statusNotice!!.contains("已请求取消"))
        release.countDown()
        pump()
        awaitUntil { !store.state.value.streaming }
    }

    @Test
    fun cancelToolOkFalseShowsInlineReasonNotGlobalError() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"))
        store.selectSession("sA")
        pump()
        val started = java.util.concurrent.CountDownLatch(1)
        val release = java.util.concurrent.CountDownLatch(1)
        api.sendImpl = { sid, _, _, _, onFrame, _ ->
            onFrame(
                sseFrame(
                    null,
                    AgentStreamEvent(
                        type = "tool_call",
                        sessionId = sid,
                        toolCallId = "call-9",
                        name = "read_file",
                        status = "running",
                    ),
                ),
            )
            started.countDown()
            release.await()
        }
        api.cancelToolImpl = { _, callId ->
            ToolCancelReceipt(ok = false, reason = "该会话当前没有正在运行的一轮，没有可取消的工具", toolCallId = callId)
        }
        assertTrue(sendText("查文件"))
        pump()
        awaitUntil {
            store.state.value.streaming &&
                store.state.value.messages.any { it.role == top.xlaw.fachuan.core.model.ChatRole.Tool }
        }
        assertTrue(store.cancelTool("call-9"))
        pump()
        awaitUntil { store.state.value.messages.firstOrNull { it.toolCallId == "call-9" }?.toolCancelReason != null }
        val tool = store.state.value.messages.first { it.toolCallId == "call-9" }
        assertTrue(tool.toolCancelReason!!.contains("没有正在运行的一轮"))
        assertEquals("ok=false 不得弹全局错误", null, store.state.value.errorMessage)
        assertEquals("ok=false 不得改工具卡状态", top.xlaw.fachuan.core.model.ToolState.Running, tool.toolState)
        assertTrue(store.state.value.statusNotice!!.contains("没有正在运行的一轮"))
        release.countDown()
        Thread.sleep(30)
        pump()
    }

    @Test
    fun cancelToolRejectsMissingSessionAndDeduplicatesConcurrentClicks() {
        assertNull(loginBlocking("alice"))
        assertFalse(store.cancelTool("call-1"))
        assertTrue(store.state.value.errorMessage!!.contains("当前没有可取消"))

        seedSessions(session("sA"))
        store.selectSession("sA")
        pump()
        val gate = java.util.concurrent.CountDownLatch(1)
        val started = java.util.concurrent.CountDownLatch(1)
        api.cancelToolImpl = { _, callId ->
            started.countDown()
            gate.await()
            ToolCancelReceipt(ok = true, reason = "已请求取消", toolCallId = callId)
        }
        assertTrue(store.cancelTool("call-x"))
        assertFalse("同一 toolCallId 并发点击只发一次", store.cancelTool("call-x"))
        pump()
        awaitUntil { started.count == 0L }
        gate.countDown()
        Thread.sleep(30)
        pump()
        assertEquals(1, api.cancelToolCalls.count { it.second == "call-x" })
        // 完成后可再次取消（非永久锁）
        api.cancelToolImpl = { _, callId -> ToolCancelReceipt(ok = false, reason = "r", toolCallId = callId) }
        pump()
        assertTrue(store.cancelTool("call-x"))
        pump()
        awaitUntil { api.cancelToolCalls.count { it.second == "call-x" } == 2 }
    }

    @Test
    fun cancelToolHttpErrorSurfacesReadableError() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"))
        store.selectSession("sA")
        pump()
        api.cancelToolImpl = { _, _ -> throw ApiError.Http(500, "boom") }
        store.cancelTool("call-err")
        pump()
        awaitUntil { store.state.value.errorMessage == "请求失败（500）" }
    }

    // ── N5 / F-01：失败发送闭环与真实失败文案 ────────────────────────────

    @Test
    fun failedBubbleCarriesSnapshotIdMatchingRecoverableSend() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"))
        store.selectSession("sA")
        pump()
        api.sendImpl = { _, _, _, _, _, _ -> throw ApiError.Transport(IOException("lost")) }
        assertTrue(sendText("断网了"))
        pump()
        awaitUntil(message = "失败保留") { store.state.value.recoverableSends.size == 1 && !store.state.value.streaming }
        pump()
        val state = store.state.value
        val snapshot = state.recoverableSends.single()
        val failedAssistant = state.messages.last { it.role == top.xlaw.fachuan.core.model.ChatRole.Assistant }
        assertTrue(failedAssistant.failed)
        assertEquals(
            "失败气泡必须携带发送快照 id，供 UI 对应 recoverableSends 显示重试/取回",
            snapshot.id,
            failedAssistant.sendSnapshotId,
        )
        val user = state.messages.last { it.role == top.xlaw.fachuan.core.model.ChatRole.User }
        assertEquals(snapshot.id, user.sendSnapshotId)
    }

    @Test
    fun realBackendErrorFrameWithoutDoneNeverLeavesZombieThinkingBubble() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"))
        store.selectSession("sA")
        pump()
        api.sendImpl = { sid, _, _, _, onFrame, _ ->
            onFrame(
                sseFrame(
                    null,
                    AgentStreamEvent(
                        type = "thinking",
                        sessionId = sid,
                        agent = "pi",
                        content = "先想一下",
                    ),
                ),
            )
            onFrame(
                sseFrame(
                    8,
                    AgentStreamEvent(
                        type = "error",
                        sessionId = sid,
                        code = "unknown",
                        message = "Exceeded maximum output retries (1)",
                    ),
                ),
            )
            // 没有 done（后端 OutputRetriesExceeded 的真实路径，EOF 直接结束）
        }
        assertTrue(sendText("长任务"))
        pump()
        awaitUntil(message = "失败结算") {
            val s = store.state.value
            !s.streaming &&
                s.messages.any {
                    it.role == top.xlaw.fachuan.core.model.ChatRole.Assistant && it.failed && !it.streaming
                }
        }
        pump()
        val state = store.state.value
        val assistant = state.messages.last { it.role == top.xlaw.fachuan.core.model.ChatRole.Assistant }
        assertFalse("不得停在流式（「正在思考…」僵尸气泡）", assistant.streaming)
        assertTrue(assistant.failed)
        assertTrue("thinking 必须已结束，否则渲染「正在思考…」", assistant.thinkingDone)
        assertFalse(
            "不得原样透传英文 unknown / 重试原文: ${state.errorMessage}",
            state.errorMessage!!.contains("Exceeded") || state.errorMessage!!.contains("unknown"),
        )
        assertTrue(state.errorMessage!!.contains("请求失败"))
        assertEquals("失败必须留下可重试/取回的快照", 1, state.recoverableSends.size)
    }

    @Test
    fun outputRetriesExceededStableCodeHasChineseCopyInStorePath() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"))
        store.selectSession("sA")
        pump()
        api.sendImpl = { sid, _, _, _, onFrame, _ ->
            onFrame(
                sseFrame(
                    9,
                    AgentStreamEvent(
                        type = "error",
                        sessionId = sid,
                        code = "output_retries_exceeded",
                        message = "Exceeded maximum output retries (1)",
                    ),
                ),
            )
        }
        assertTrue(sendText("长任务"))
        pump()
        awaitUntil { !store.state.value.streaming && store.state.value.errorMessage != null }
        assertEquals(
            "模型多次尝试仍未产出有效回答，请稍后重试或换个问法",
            store.state.value.errorMessage,
        )
    }

    @Test
    fun errorFrameThenDoneStillMarksFailedAndThinkingDone() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"))
        store.selectSession("sA")
        pump()
        api.sendImpl = { sid, _, _, _, onFrame, _ ->
            onFrame(sseFrame(null, AgentStreamEvent(type = "thinking", sessionId = sid, content = "想")))
            onFrame(
                sseFrame(
                    3,
                    AgentStreamEvent(type = "error", sessionId = sid, code = "tool_error", message = "tool_error"),
                ),
            )
            onFrame(sseFrame(4, doneEvent(77, sessionId = sid, reason = "error")))
        }
        assertTrue(sendText("工具挂了"))
        pump()
        awaitUntil { !store.state.value.streaming && store.state.value.messages.any { it.failed && it.serverId == 77 } }
        pump()
        val assistant = store.state.value.messages.last { it.role == top.xlaw.fachuan.core.model.ChatRole.Assistant }
        assertTrue(assistant.failed)
        assertTrue(assistant.thinkingDone)
        assertEquals("工具调用失败，请稍后重试", store.state.value.errorMessage)
    }

    // ── 批3：任务中心（X1） ─────────────────────────────────────────────

    private fun taskSession(
        id: String,
        taskState: String? = "queued",
        title: String = "任务 $id",
        updatedAt: String = "2026-12-27T00:00:00Z",
        taskError: String? = null,
        scopeName: String? = null,
        caseId: Int? = null,
    ) = AgentSession(
        sessionId = id,
        title = title,
        origin = "task",
        taskState = taskState,
        taskId = "tq-$id",
        taskError = taskError,
        updatedAt = updatedAt,
        scopeName = scopeName,
        caseId = caseId,
    )

    @Test
    fun refreshTaskCenterListsTaskSessionsSortedAndEnrichesActiveWithStatus() {
        assertNull(loginBlocking("alice"))
        var listedOrigin: String? = "unset"
        api.listSessionsByOriginImpl = { origin ->
            listedOrigin = origin
            listOf(
                taskSession("t-done", taskState = "succeeded", updatedAt = "2026-12-26T10:00:00Z"),
                taskSession("t-run", taskState = "queued", updatedAt = "2026-12-26T09:00:00Z"),
                taskSession("t-fail", taskState = "failed", updatedAt = "2026-12-26T11:00:00Z", taskError = "模型超时"),
                AgentSession(sessionId = "chat-1", title = "普通会话", origin = "chat"),
            )
        }
        api.taskStatusImpl = { sid -> TaskStatus(sessionId = sid, taskId = "tq-$sid", taskState = "running") }
        store.refreshTaskCenter()
        pump()
        awaitUntil(message = "任务中心加载") { store.state.value.taskItems.size == 3 && !store.state.value.taskLoading }
        pump()

        assertEquals("refreshTaskCenter 必须明确请求 origin=task", "task", listedOrigin)
        val items = store.state.value.taskItems
        // 普通会话被过滤；排序：运行中的 queued→补查为 running 排最前，失败次之，成功最后。
        assertEquals(listOf("t-run", "t-fail", "t-done"), items.map { it.sessionId })
        assertEquals(TaskItem.TaskState.Running, items.first { it.sessionId == "t-run" }.state)
        assertEquals("模型超时", items.first { it.sessionId == "t-fail" }.failureText)
        assertEquals(TaskItem.TaskState.Succeeded, items.first { it.sessionId == "t-done" }.state)
        assertTrue(store.state.value.taskError == null)
    }

    @Test
    fun refreshTaskCenterSkipsStatusCallForTerminalTasks() {
        assertNull(loginBlocking("alice"))
        api.listSessionsByOriginImpl = {
            listOf(
                taskSession("t-done", taskState = "succeeded"),
                taskSession("t-cancel", taskState = "cancelled"),
                taskSession("t-fail", taskState = "failed"),
            )
        }
        val statusCalls = CopyOnWriteArrayList<String>()
        api.taskStatusImpl = { sid ->
            statusCalls.add(sid)
            TaskStatus(sessionId = sid, taskState = "running")
        }
        store.refreshTaskCenter()
        pump()
        awaitUntil(message = "任务中心加载") { store.state.value.taskItems.size == 3 && !store.state.value.taskLoading }
        pump()
        assertTrue("终态任务不应再补查状态", statusCalls.isEmpty())
    }

    @Test
    fun refreshTaskCenterSurfacesErrorAndDropsStaleEpoch() {
        assertNull(loginBlocking("alice"))
        api.listSessionsByOriginImpl = { throw ApiError.Transport(IOException("offline")) }
        store.refreshTaskCenter()
        pump()
        awaitUntil(message = "任务中心错误") { store.state.value.taskError != null && !store.state.value.taskLoading }
        pump()
        assertEquals(top.xlaw.fachuan.core.net.ErrorCopy.NETWORK_FAILED, store.state.value.taskError)

        // 换号后旧任务中心结果丢弃
        api.listSessionsByOriginImpl = {
            listOf(taskSession("alice-task"))
        }
        val gate = java.util.concurrent.CountDownLatch(1)
        api.taskStatusImpl = { sid ->
            gate.await()
            TaskStatus(sessionId = sid, taskState = "running")
        }
        store.refreshTaskCenter()
        pump()
        awaitUntil { store.state.value.taskLoading }
        api.listSessionsByOriginImpl = { emptyList() }
        api.taskStatusImpl = null
        assertNull(loginBlocking("bob"))
        pump()
        gate.countDown()
        Thread.sleep(30)
        pump()
        assertTrue(store.state.value.taskItems.isEmpty())
        assertEquals("bob", store.state.value.user?.username)
    }

    @Test
    fun cancelTaskUpdatesStateEverywhereAndHonestRefusalShowsNotice() {
        assertNull(loginBlocking("alice"))
        api.sessions = listOf(taskSession("t-q", taskState = "queued"))
        api.listSessionsByOriginImpl = { listOf(taskSession("t-q", taskState = "queued")) }
        store.refreshSessions()
        pump()
        awaitUntil(message = "会话加载") { store.state.value.sessions.isNotEmpty() }
        store.refreshTaskCenter()
        pump()
        awaitUntil(message = "任务加载") { store.state.value.taskItems.isNotEmpty() && !store.state.value.taskLoading }
        pump()

        // 1) 排队中取消成功（api.cancelTask 跑在真实 IO 线程，必须等调用被记录再断言并发去重）
        val release = java.util.concurrent.CountDownLatch(1)
        api.cancelTaskImpl = {
            release.await()
            TaskCancelReceipt(success = true, taskState = "cancelled", message = "已取消排队中的任务")
        }
        store.cancelTask("t-q")
        pump()
        awaitUntil(message = "取消请求已发出") {
            "t-q" in store.state.value.cancellingTaskIds && api.cancelTaskCalls.size == 1
        }
        // 并发重复点击只发一次
        store.cancelTask("t-q")
        pump()
        Thread.sleep(30)
        pump()
        assertEquals(1, api.cancelTaskCalls.size)
        release.countDown()
        pump()
        awaitUntil(message = "取消失败前") { store.state.value.cancellingTaskIds.isEmpty() }
        pump()
        assertEquals(TaskItem.TaskState.Cancelled, store.state.value.taskItems.single().state)
        assertEquals("cancelled", store.state.value.sessions.single().taskState)
        assertEquals("已取消排队中的任务", store.state.value.statusNotice)

        // 2) 运行中后端如实拒绝：success=false 不是异常，message 进提示、状态不变
        api.listSessionsByOriginImpl = { listOf(taskSession("t-run2", taskState = "running")) }
        store.refreshTaskCenter()
        pump()
        awaitUntil { store.state.value.taskItems.any { it.sessionId == "t-run2" } && !store.state.value.taskLoading }
        api.cancelTaskImpl = {
            TaskCancelReceipt(success = false, taskState = "running", message = "任务正在运行，暂不支持中途终止")
        }
        store.cancelTask("t-run2")
        pump()
        awaitUntil { store.state.value.cancellingTaskIds.isEmpty() }
        pump()
        assertEquals("任务正在运行，暂不支持中途终止", store.state.value.statusNotice)
        assertEquals(TaskItem.TaskState.Running, store.state.value.taskItems.first { it.sessionId == "t-run2" }.state)
        assertTrue("success=false 不得写 taskError 常驻横幅", store.state.value.taskError == null)
    }

    @Test
    fun submitBackgroundTaskMergesReceiptAndRunsLoadSubtasksAndBackground() {
        assertNull(loginBlocking("alice"))
        api.submitTaskImpl = { _, title, caseId, contractId, botId ->
            TaskReceipt(sessionId = "t-new", taskId = "tq-new", taskState = "queued", title = title)
        }
        assertTrue(store.submitBackgroundTask("把本案材料梳理一遍", SessionScope(SessionScope.Kind.Case, 515, "某案")))
        pump()
        awaitUntil(message = "任务提交") { store.state.value.taskItems.any { it.sessionId == "t-new" } }
        pump()
        val recorded = api.submittedTasks.single()
        assertEquals(515, recorded[2])
        assertEquals(null, recorded[3])
        assertEquals(null, recorded[4])
        val item = store.state.value.taskItems.single()
        assertEquals(TaskItem.TaskState.Queued, item.state)
        assertEquals("某案", item.scopeName)
        assertFalse("空文本不提交", store.submitBackgroundTask("   "))

        api.listSubtasksImpl = { sid ->
            listOf(Subtask(subtaskId = "st-1", kind = "research", status = "failed", label = "查类案"))
        }
        store.loadSubtasks("t-new")
        api.sessionBackgroundImpl = { sid ->
            BackgroundInfo(sessionId = sid, running = 1, items = emptyList())
        }
        store.loadSessionBackground("t-new")
        pump()
        awaitUntil(message = "子任务/后台加载") {
            store.state.value.subtasksBySession["t-new"]?.isNotEmpty() == true &&
                store.state.value.backgroundBySession["t-new"]?.running == 1
        }
        pump()
        assertEquals("failed", store.state.value.subtasksBySession["t-new"]?.single()?.status)
        assertEquals(1, store.state.value.backgroundBySession["t-new"]?.running)
    }

    // ── Android R3 follow-up：N-R3-03 待办快照按 fresh 裁剪 + N-R3-05 compact 成功提示 ──

    @Test
    fun pendingSnapshotPrunesHandledApprovalAndQuestionFromCurrentView() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"), session("sB"))
        store.selectSession("sA")
        pump()
        awaitUntil(message = "sA 历史完成") { !store.state.value.loadingHistory }
        api.pendingApprovalsImpl = {
            listOf(
                PendingApproval(approvalId = "ap-1", sessionId = "sA", toolName = "t"),
                PendingApproval(approvalId = "ap-2", sessionId = "sA", toolName = "t"),
                PendingApproval(approvalId = "ap-other", sessionId = "sB", toolName = "t"),
            )
        }
        api.pendingQuestionsImpl = {
            listOf(
                PendingQuestion(questionId = "q-1", sessionId = "sA", questions = listOf(QuestionSpec("x", "问"))),
                PendingQuestion(questionId = "q-2", sessionId = "sA", questions = listOf(QuestionSpec("y", "问"))),
            )
        }
        store.refreshPending()
        pump()
        awaitUntil(message = "待办加载") {
            store.state.value.approvals.size == 2 && store.state.value.questions.size == 2
        }
        pump()
        assertEquals(listOf("ap-1", "ap-2"), store.state.value.approvals.map { it.approvalId })
        assertEquals(listOf("q-1", "q-2"), store.state.value.questions.map { it.questionId })

        // 服务端已处理 ap-1 / q-1：快照只回 ap-2 / q-2（+ 另一会话的 ap-other），当前会话视图必须裁剪
        api.pendingApprovalsImpl = {
            listOf(
                PendingApproval(approvalId = "ap-2", sessionId = "sA", toolName = "t"),
                PendingApproval(approvalId = "ap-other", sessionId = "sB", toolName = "t"),
            )
        }
        api.pendingQuestionsImpl = {
            listOf(PendingQuestion(questionId = "q-2", sessionId = "sA", questions = listOf(QuestionSpec("y", "问"))))
        }
        store.refreshPending()
        pump()
        awaitUntil(message = "快照裁剪完成") {
            store.state.value.approvals.map { it.approvalId } == listOf("ap-2") &&
                store.state.value.questions.map { it.questionId } == listOf("q-2")
        }
        pump()
        assertEquals(listOf("ap-2"), store.state.value.approvals.map { it.approvalId })
        assertEquals(listOf("q-2"), store.state.value.questions.map { it.questionId })

        // 服务端全部处理（空快照）：当前会话视图全部清空
        api.pendingApprovalsImpl = { emptyList() }
        api.pendingQuestionsImpl = { emptyList() }
        store.refreshPending()
        pump()
        awaitUntil(message = "空快照裁剪") {
            store.state.value.approvals.isEmpty() && store.state.value.questions.isEmpty()
        }
        pump()
        assertTrue(store.state.value.approvals.isEmpty())
        assertTrue(store.state.value.questions.isEmpty())
    }

    @Test
    fun pendingSnapshotKeepsDebugMockAndSubmittingItemsWhenPruning() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"))
        store.selectSession("sA")
        pump()
        awaitUntil(message = "sA 历史完成") { !store.state.value.loadingHistory }
        api.pendingApprovalsImpl = {
            listOf(PendingApproval(approvalId = "ap-1", sessionId = "sA", toolName = "t"))
        }
        api.pendingQuestionsImpl = {
            listOf(PendingQuestion(questionId = "q-1", sessionId = "sA", questions = listOf(QuestionSpec("x", "问"))))
        }
        store.refreshPending()
        pump()
        awaitUntil(message = "待办加载") {
            store.state.value.approvals.size == 1 && store.state.value.questions.size == 1
        }
        pump()
        // 调试台注入 debug-mock-* 卡片
        store.debugUpdateState {
            it.copy(
                approvals = it.approvals + PendingApproval(
                    approvalId = "debug-mock-approval-1",
                    sessionId = "sA",
                    toolName = "t",
                ),
                questions = it.questions + PendingQuestion(
                    questionId = "debug-mock-question-1",
                    sessionId = "sA",
                    questions = listOf(QuestionSpec("m", "模拟问")),
                ),
            )
        }
        // 正在提交中的审批：decideApproval 请求阻塞在 latch，状态带 submittingApprovalIds
        val gate = java.util.concurrent.CountDownLatch(1)
        api.decideImpl = { _, approved, _ ->
            gate.await()
            ApprovalDecideResult(success = true, approved = approved)
        }
        store.decideApproval("ap-1", true)
        pump()
        awaitUntil(message = "submitting 登记") { "ap-1" in store.state.value.submittingApprovalIds }

        // 服务端返回空快照：debug-mock-* 与提交中的 ap-1 必须保留，服务端已无的 q-1 被裁剪
        api.pendingApprovalsImpl = { emptyList() }
        api.pendingQuestionsImpl = { emptyList() }
        store.refreshPending()
        pump()
        awaitUntil(
            message = "裁剪后只保留 mock+提交中 appr=${store.state.value.approvals.map { it.approvalId }} " +
                "q=${store.state.value.questions.map { it.questionId }} sub=${store.state.value.submittingApprovalIds}",
        ) {
            store.state.value.approvals.map { it.approvalId }.toSet() == setOf("ap-1", "debug-mock-approval-1") &&
                store.state.value.questions.map { it.questionId } == listOf("debug-mock-question-1")
        }
        pump()
        assertEquals(
            setOf("ap-1", "debug-mock-approval-1"),
            store.state.value.approvals.map { it.approvalId }.toSet(),
        )
        assertEquals(listOf("debug-mock-question-1"), store.state.value.questions.map { it.questionId })

        // 提交完成后 ap-1 移除（墓碑生效），mock 仍保留
        gate.countDown()
        pump()
        awaitUntil(message = "审批提交完成") { store.state.value.submittingApprovalIds.isEmpty() }
        pump()
        assertEquals(listOf("debug-mock-approval-1"), store.state.value.approvals.map { it.approvalId })
        assertEquals(listOf("debug-mock-question-1"), store.state.value.questions.map { it.questionId })
    }

    @Test
    fun pendingSnapshotFetchFailureDoesNotPruneCurrentViewOrders() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"))
        store.selectSession("sA")
        pump()
        awaitUntil(message = "sA 历史完成") { !store.state.value.loadingHistory }
        api.pendingApprovalsImpl = {
            listOf(PendingApproval(approvalId = "ap-1", sessionId = "sA", toolName = "t"))
        }
        api.pendingQuestionsImpl = {
            listOf(PendingQuestion(questionId = "q-1", sessionId = "sA", questions = listOf(QuestionSpec("x", "问"))))
        }
        store.refreshPending()
        pump()
        awaitUntil(message = "待办加载") {
            store.state.value.approvals.size == 1 && store.state.value.questions.size == 1
        }
        pump()
        // 拉取失败（null）：保持旧快照不裁剪，避免卡片闪没
        api.pendingApprovalsImpl = { throw ApiError.Transport(IOException("offline")) }
        api.pendingQuestionsImpl = { throw ApiError.Transport(IOException("offline")) }
        store.refreshPending()
        pump()
        Thread.sleep(30)
        pump()
        assertEquals(listOf("ap-1"), store.state.value.approvals.map { it.approvalId })
        assertEquals(listOf("q-1"), store.state.value.questions.map { it.questionId })

        // 全局轮询路径失败同样不裁剪
        store.refreshGlobalPending()
        pump()
        Thread.sleep(30)
        pump()
        assertEquals(listOf("ap-1"), store.state.value.approvals.map { it.approvalId })
        assertEquals(listOf("q-1"), store.state.value.questions.map { it.questionId })
    }

    @Test
    fun refreshGlobalPendingPrunesCurrentViewApprovalsAndQuestions() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"), session("sB"))
        store.selectSession("sA")
        pump()
        awaitUntil(message = "sA 历史完成") { !store.state.value.loadingHistory }
        api.pendingApprovalsImpl = {
            listOf(
                PendingApproval(approvalId = "ap-a", sessionId = "sA", toolName = "t"),
                PendingApproval(approvalId = "ap-b", sessionId = "sB", toolName = "t"),
            )
        }
        api.pendingQuestionsImpl = {
            listOf(PendingQuestion(questionId = "q-a", sessionId = "sA", questions = listOf(QuestionSpec("x", "问"))))
        }
        store.refreshGlobalPending()
        pump()
        awaitUntil(message = "全局待办加载") {
            store.state.value.globalApprovals.size == 2 &&
                store.state.value.approvals.map { it.approvalId } == listOf("ap-a") &&
                store.state.value.questions.map { it.questionId } == listOf("q-a")
        }
        pump()
        // 服务端删除 ap-a / q-a：全局快照只剩另一会话的 ap-b，当前会话视图裁剪为空
        api.pendingApprovalsImpl = {
            listOf(PendingApproval(approvalId = "ap-b", sessionId = "sB", toolName = "t"))
        }
        api.pendingQuestionsImpl = { emptyList() }
        store.refreshGlobalPending()
        pump()
        awaitUntil(message = "全局快照裁剪当前视图") {
            store.state.value.globalApprovals.map { it.approvalId } == listOf("ap-b") &&
                store.state.value.approvals.isEmpty() &&
                store.state.value.questions.isEmpty()
        }
        pump()
        assertTrue(store.state.value.approvals.isEmpty())
        assertTrue(store.state.value.questions.isEmpty())
    }

    @Test
    fun stalePendingSnapshotLandedLateDoesNotOverrideNewerSnapshot() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"))
        store.selectSession("sA")
        pump()
        awaitUntil(message = "sA 历史完成") { !store.state.value.loadingHistory }
        pump()
        // 旧请求（refreshPending）卡在 latch，晚于新请求（refreshGlobalPending）才返回过期快照。
        val gate = java.util.concurrent.CountDownLatch(1)
        val calls = java.util.concurrent.atomic.AtomicInteger(0)
        api.pendingApprovalsImpl = {
            if (calls.incrementAndGet() == 1) {
                gate.await()
                listOf(PendingApproval(approvalId = "ap-stale", sessionId = "sA", toolName = "t"))
            } else {
                listOf(PendingApproval(approvalId = "ap-new", sessionId = "sA", toolName = "t"))
            }
        }
        api.pendingQuestionsImpl = { emptyList() }
        store.refreshPending()
        pump()
        Thread.sleep(30)
        pump()
        // 新请求先回来
        store.refreshGlobalPending()
        pump()
        awaitUntil(message = "新快照生效") {
            store.state.value.globalApprovals.map { it.approvalId } == listOf("ap-new") &&
                store.state.value.approvals.map { it.approvalId } == listOf("ap-new")
        }
        pump()
        // 旧请求晚到：必须丢弃，不得把已裁剪的旧卡复活
        gate.countDown()
        Thread.sleep(50)
        pump()
        assertEquals(listOf("ap-new"), store.state.value.globalApprovals.map { it.approvalId })
        assertEquals(listOf("ap-new"), store.state.value.approvals.map { it.approvalId })
    }

    @Test
    fun compactSuccessEmitsNoticeAndKeepsFailureNoticeBehavior() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"))
        store.selectSession("sA")
        pump()
        val collected = CopyOnWriteArrayList<String>()
        val collectScope = kotlinx.coroutines.CoroutineScope(mainDispatcher)
        val job = collectScope.launch { store.notices.collect { collected.add(it) } }
        pump()
        api.compactImpl = { CompactReceipt(compacted = true, contextUsedTokens = 1335, contextTotalTokens = 1_000_000) }
        store.compactContext()
        pump()
        awaitUntil(message = "compact 成功提示") {
            collected.contains("已压缩上下文，新上下文约 1335 tokens") && !store.state.value.isCompacting
        }
        pump()
        assertEquals("已压缩上下文，新上下文约 1335 tokens", store.state.value.statusNotice)
        assertEquals(1335, store.state.value.contextUsage?.used)
        assertEquals(1_000_000, store.state.value.contextUsage?.total)
        job.cancel()

        // compacted=true 但无水位：给出通用成功提示
        val collected2 = CopyOnWriteArrayList<String>()
        val job2 = collectScope.launch { store.notices.collect { collected2.add(it) } }
        pump()
        api.compactImpl = { CompactReceipt(compacted = true, contextUsedTokens = null) }
        store.compactContext()
        pump()
        awaitUntil(message = "compact 成功无水位提示") { collected2.contains("已压缩上下文") }
        pump()
        assertEquals("已压缩上下文", store.state.value.statusNotice)
        job2.cancel()

        // compacted=false：保持原提示，不发成功文案
        val collected3 = CopyOnWriteArrayList<String>()
        val job3 = collectScope.launch { store.notices.collect { collected3.add(it) } }
        pump()
        api.compactImpl = { CompactReceipt(compacted = false) }
        store.compactContext()
        pump()
        awaitUntil(message = "无需压缩提示") { store.state.value.statusNotice == "会话还没有对话历史，无需压缩" }
        pump()
        assertTrue(collected3.none { it.contains("已压缩上下文") })
        assertTrue(collected3.contains("会话还没有对话历史，无需压缩"))
        job3.cancel()
    }

    // ── 批3：全局待办（X2 补全） ───────────────────────────────────────

    @Test
    fun refreshGlobalPendingWorksWithoutCurrentSessionAndClearsHandledItems() {
        assertNull(loginBlocking("alice"))
        // 没有选任何会话：refreshPending 仍早退（不改旧语义）
        api.pendingApprovalsImpl = {
            listOf(
                PendingApproval(approvalId = "ap-other", sessionId = "s-task", toolName = "t"),
                PendingApproval(approvalId = "ap-done", sessionId = "s-task", toolName = "t"),
            )
        }
        api.pendingQuestionsImpl = {
            listOf(
                PendingQuestion(
                    questionId = "q-other",
                    sessionId = "s-task",
                    questions = listOf(QuestionSpec("x", "问")),
                ),
            )
        }
        store.refreshPending()
        pump()
        assertTrue("无当前会话时旧 refreshPending 不变（不写 global）", store.state.value.globalApprovals.isEmpty())

        store.refreshGlobalPending()
        pump()
        awaitUntil(message = "全局待办加载") {
            store.state.value.globalApprovals.size == 2 && store.state.value.globalQuestions.size == 1
        }
        pump()
        assertEquals(listOf("ap-other", "ap-done"), store.state.value.globalApprovals.map { it.approvalId })
        assertTrue("无当前会话时当前视图待办保持为空", store.state.value.approvals.isEmpty())

        // 处理一个审批：全局列表与通知来源同步移除
        api.decideImpl = { _, _, _ -> ApprovalDecideResult(success = true, approved = true) }
        store.decideApproval("ap-done", true)
        pump()
        awaitUntil(message = "审批完成") { store.state.value.globalApprovals.none { it.approvalId == "ap-done" } }
        pump()
        assertEquals(listOf("ap-other"), store.state.value.globalApprovals.map { it.approvalId })
    }

    @Test
    fun refreshGlobalPendingKeepsSnapshotWhenFetchFailsAndMergesIntoCurrentView() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"))
        store.selectSession("sA")
        pump()
        awaitUntil { !store.state.value.loadingHistory }
        api.pendingApprovalsImpl = { listOf(PendingApproval(approvalId = "ap-a", sessionId = "sA", toolName = "t")) }
        api.pendingQuestionsImpl = { emptyList() }
        store.refreshGlobalPending()
        pump()
        awaitUntil(message = "全局待办加载") { store.state.value.globalApprovals.size == 1 }
        pump()
        assertEquals(listOf("ap-a"), store.state.value.approvals.map { it.approvalId })

        // 拉取失败：保留已有全局快照（不得把未处理条目当成已消失→误撤通知）
        api.pendingApprovalsImpl = { throw ApiError.Transport(IOException("offline")) }
        api.pendingQuestionsImpl = { throw ApiError.Transport(IOException("offline")) }
        store.refreshGlobalPending()
        pump()
        Thread.sleep(30)
        pump()
        assertEquals(listOf("ap-a"), store.state.value.globalApprovals.map { it.approvalId })
    }

    // ── 批3：用量 / @引用 / 技能（X5 / X3） ──────────────────────────

    @Test
    fun loadUsageSummaryLoadsSummaryDailyAndByModel() {
        assertNull(loginBlocking("alice"))
        api.agentUsageImpl = { UsageSummary(runs = 5, totalTokens = 120_000, errorRuns = 1) }
        api.usageDailyImpl = { listOf(UsageDailyRow(day = "2026-12-26", runs = 2)) }
        api.usageByModelImpl = { listOf(UsageByModelRow(model = "kimi-2.6", runs = 2, inputTokens = 10)) }
        store.loadUsageSummary(days = 7)
        pump()
        awaitUntil(message = "用量加载") { store.state.value.usageSummary != null && !store.state.value.usageLoading }
        pump()
        assertEquals(120_000L, store.state.value.usageSummary?.totalTokens)
        assertEquals("2026-12-26", store.state.value.usageDaily.single().day)
        assertEquals("kimi-2.6", store.state.value.usageByModel.single().model)
        assertTrue(store.state.value.usageError == null)
    }

    @Test
    fun loadUsageSummarySurfacesError() {
        assertNull(loginBlocking("alice"))
        api.agentUsageImpl = { throw ApiError.Http(500, "boom") }
        store.loadUsageSummary()
        pump()
        awaitUntil(message = "用量错误") { store.state.value.usageError != null && !store.state.value.usageLoading }
        pump()
        assertEquals("请求失败（500）", store.state.value.usageError)
    }

    @Test
    fun loadScopeFolderEntriesFollowsScopeAndClearsForChat() {
        assertNull(loginBlocking("alice"))
        seedSessions(
            session("sA", origin = "case", caseId = 515),
            session("sC", origin = "chat"),
        )
        api.caseFolderEntriesImpl = { _, _ ->
            FolderEntriesPage(
                browsable = true,
                folders = listOf(top.xlaw.fachuan.core.model.FolderEntryItem(name = "证据", subpath = "证据")),
                files = listOf(top.xlaw.fachuan.core.model.FolderEntryItem(name = "起诉状.pdf", subpath = "起诉状.pdf")),
            )
        }
        api.listSkillsImpl = {
            listOf(
                SkillSummary(key = "contract-review", name = "contract-review", title = "合同审查"),
                SkillSummary(key = "off", name = "off", title = "停用", enabled = false),
            )
        }
        store.selectSession("sA")
        pump()
        awaitUntil { !store.state.value.loadingHistory }
        store.loadScopeFolderEntries()
        store.loadSkills()
        pump()
        awaitUntil(message = "文件夹条目/技能") {
            store.state.value.folderEntries.size == 2 && store.state.value.skills.size == 1
        }
        pump()
        assertEquals(listOf("folder", "document"), store.state.value.folderEntries.map { it.kind })
        assertEquals("contract-review", store.state.value.skills.single().key)

        // 切回通用对话：候选清空
        store.selectSession("sC")
        pump()
        awaitUntil { !store.state.value.loadingHistory }
        store.loadScopeFolderEntries()
        pump()
        assertTrue(store.state.value.folderEntries.isEmpty())
    }

    // ── 批3：会话级后端/模型回填（D-16） ────────────────────────────────

    @Test
    fun selectSessionSyncsSessionBackendAndModelAndClearsIllegalThinking() {
        assertNull(loginBlocking("alice"))
        api.sessions = listOf(
            AgentSession(
                sessionId = "s-old",
                title = "旧会话",
                origin = "chat",
                agentKind = "qoder",
                llmModel = "qwen-max",
            ),
        )
        store.refreshSessions()
        pump()
        awaitUntil { store.state.value.sessions.isNotEmpty() }
        // 模拟已加载后端白名单（qoder 不支持 high）
        store.loadBackends()
        pump()
        store.selectThinkingLevel("high")
        api.listSessionsByOriginImpl = null

        store.selectSession("s-old")
        pump()
        awaitUntil { !store.state.value.loadingHistory }
        pump()
        val state = store.state.value
        assertEquals("qoder", state.selectedBackend)
        assertEquals("qwen-max", state.selectedModel)
        // 后端选项缺失时保留原档位；有白名单且不含时清空的行为由纯逻辑兜底（见下）
        assertEquals("high", state.selectedThinkingLevel)
    }

    @Test
    fun selectThinkingLevelIgnoresLevelOutsideBackendWhitelist() {
        assertNull(loginBlocking("alice"))
        // FakeApi.fetchBackends 是固定实现，直接注入带白名单的 backends 验证 select* 的校验。
        store.debugUpdateState {
            it.copy(
                backends = listOf(
                    BackendOption(kind = "pi", available = true, thinkingLevels = listOf("off", "low", "high")),
                ),
                selectedBackend = "pi",
            )
        }
        store.selectThinkingLevel("medium")
        pump()
        assertEquals("", store.state.value.selectedThinkingLevel)
        store.selectThinkingLevel("high")
        pump()
        assertEquals("high", store.state.value.selectedThinkingLevel)
        // 切后端到不在白名单内的档位被清空
        store.debugUpdateState {
            it.copy(
                backends =
                it.backends + BackendOption(kind = "dsh", available = true, thinkingLevels = listOf("low")),
            )
        }
        store.selectBackend("dsh")
        pump()
        assertEquals("", store.state.value.selectedThinkingLevel)
    }

    // ── 批4A：多专家合议（L1）与历史附件预览（X4） ───────────────────────

    @Test
    fun selectedAgentsUseCouncilKindsAndCapAtFive() {
        assertNull(loginBlocking("alice"))
        store.debugUpdateState {
            it.copy(
                backends = listOf(
                    BackendOption(kind = "pi", available = true, defaultModel = "m-pi"),
                    BackendOption(kind = "dsh", available = true, defaultModel = "m-dsh"),
                    BackendOption(kind = "pydantic-ai", available = true, defaultModel = "m-pa"),
                    BackendOption(kind = "claude", available = true, defaultModel = "m-c"),
                    BackendOption(kind = "qoder", available = true, defaultModel = "m-q"),
                    BackendOption(kind = "opencode", available = true, defaultModel = "m-o"),
                ),
                selectedBackend = "pi",
                selectedModel = "m-pi",
                selectedThinkingLevel = "high",
            )
        }
        // 默认空 → 单选逻辑（1 个 AgentSpec 带主栏模型/思考档）
        assertEquals(listOf("pi"), store.debugSelectedAgents().map { it.kind })
        assertEquals("m-pi", store.debugSelectedAgents().single().model)
        assertEquals("high", store.debugSelectedAgents().single().thinkingLevel)

        // 加 dsh → 两栏：首栏带当前模型/思考档，副栏走 dsh 默认模型
        assertTrue(store.toggleAgentKind("dsh"))
        assertEquals(listOf("pi", "dsh"), store.state.value.selectedAgentKinds)
        val two = store.debugSelectedAgents()
        assertEquals(listOf("pi", "dsh"), two.map { it.kind })
        assertEquals("m-pi", two[0].model)
        assertEquals("high", two[0].thinkingLevel)
        assertEquals("m-dsh", two[1].model)
        assertEquals(null, two[1].thinkingLevel)

        // 再 toggle 一次移除
        assertTrue(store.toggleAgentKind("dsh"))
        assertEquals(listOf("pi"), store.state.value.selectedAgentKinds)

        // 封顶 5 栏：第 6 个被拒并给可读提示（不改清单）
        listOf("dsh", "pydantic-ai", "claude", "qoder", "opencode").forEach { kind ->
            store.toggleAgentKind(kind)
        }
        assertEquals(5, store.state.value.selectedAgentKinds.size)
        assertFalse(store.toggleAgentKind("opencode-extra"))
        assertEquals(5, store.state.value.selectedAgentKinds.size)
        assertTrue(store.state.value.statusNotice.orEmpty().contains("最多 5 栏"))

        // 首栏换成 dsh（移除 pi 后主栏变 dsh，selectedBackend 跟随主栏）
        store.toggleAgentKind("pi")
        assertEquals("dsh", store.state.value.selectedAgentKinds.first())
        assertEquals("dsh", store.state.value.selectedBackend)

        // 清除 → 回单选逻辑
        store.clearAgentKinds()
        assertTrue(store.state.value.selectedAgentKinds.isEmpty())
        assertEquals("dsh", store.state.value.selectedBackend)
    }

    @Test
    fun selectSessionKeepsCouncilKindsAndDoesNotOverwriteSelectedBackend() {
        assertNull(loginBlocking("alice"))
        api.sessions = listOf(
            AgentSession(
                sessionId = "s-council",
                title = "合议会话",
                origin = "chat",
                agentKind = "qoder",
                llmModel = "qwen-max",
            ),
            AgentSession(
                sessionId = "s-other",
                title = "另一会话",
                origin = "chat",
                agentKind = "dsh",
                llmModel = "m-dsh",
            ),
        )
        store.refreshSessions()
        pump()
        awaitUntil { store.state.value.sessions.size == 2 }
        store.debugUpdateState {
            it.copy(
                backends = listOf(
                    BackendOption(kind = "pi", available = true, defaultModel = "m-pi"),
                    BackendOption(kind = "dsh", available = true, defaultModel = "m-dsh"),
                    BackendOption(kind = "qoder", available = true, defaultModel = "m-qwen"),
                ),
                selectedBackend = "pi",
                selectedModel = "m-pi",
            )
        }
        assertTrue(store.toggleAgentKind("dsh"))
        assertEquals(listOf("pi", "dsh"), store.state.value.selectedAgentKinds)
        assertEquals("pi", store.state.value.selectedBackend)

        // N-R4-06：切到历史会话（其 agent_kind=qoder）不清空合议选择，也不把单选主栏改写成 qoder。
        store.selectSession("s-council")
        pump()
        awaitUntil { !store.state.value.loadingHistory }
        pump()
        assertEquals(listOf("pi", "dsh"), store.state.value.selectedAgentKinds)
        assertEquals("pi", store.state.value.selectedBackend)
        assertEquals("m-pi", store.state.value.selectedModel)
        assertEquals(listOf("pi", "dsh"), store.debugSelectedAgents().map { it.kind })

        // 再切另一个会话（agent_kind=dsh）同样保留合议；新对话（newLocalDraft）也保留。
        store.selectSession("s-other")
        pump()
        awaitUntil { !store.state.value.loadingHistory }
        pump()
        assertEquals(listOf("pi", "dsh"), store.state.value.selectedAgentKinds)
        assertEquals("pi", store.state.value.selectedBackend)

        store.newLocalDraft()
        pump()
        assertEquals(listOf("pi", "dsh"), store.state.value.selectedAgentKinds)
        assertEquals("pi", store.state.value.selectedBackend)

        // 退出合议后，切会话恢复 D-16 的会话级回填语义（selectedBackend 跟随会话 agent_kind）。
        store.clearAgentKinds()
        store.selectSession("s-council")
        pump()
        awaitUntil { !store.state.value.loadingHistory }
        pump()
        assertTrue(store.state.value.selectedAgentKinds.isEmpty())
        assertEquals("qoder", store.state.value.selectedBackend)
        assertEquals("qwen-max", store.state.value.selectedModel)
    }

    @Test
    fun sendWithTwoCouncilKindsCreatesTwoBubblesAndRoutesDeltasByLane() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"))
        store.selectSession("sA")
        pump()
        store.debugUpdateState {
            it.copy(
                backends = listOf(
                    BackendOption(kind = "pi", available = true, defaultModel = "m-pi"),
                    BackendOption(kind = "dsh", available = true, defaultModel = "m-dsh"),
                ),
                selectedBackend = "pi",
            )
        }
        store.toggleAgentKind("dsh")
        assertEquals(listOf("pi", "dsh"), store.state.value.selectedAgentKinds)

        val finished = java.util.concurrent.CountDownLatch(1)
        api.sendImpl = { sid, _, _, _, onFrame, _ ->
            onFrame(
                sseFrame(
                    null,
                    AgentStreamEvent(type = "meta", sessionId = sid, agent = "pi", agents = listOf("pi", "dsh")),
                ),
            )
            onFrame(sseFrame(null, AgentStreamEvent(type = "delta", sessionId = sid, agent = "pi", content = "甲说")))
            onFrame(sseFrame(null, AgentStreamEvent(type = "delta", sessionId = sid, agent = "dsh", content = "乙说")))
            onFrame(sseFrame(null, AgentStreamEvent(type = "delta", sessionId = sid, agent = "pi", content = "完")))
            onFrame(
                sseFrame(
                    11,
                    AgentStreamEvent(
                        type = "done",
                        sessionId = sid,
                        agent = "pi",
                        messageId = 101,
                        finishReason = "ok",
                    ),
                ),
            )
            onFrame(
                sseFrame(
                    12,
                    AgentStreamEvent(
                        type = "done",
                        sessionId = sid,
                        agent = "dsh",
                        messageId = 102,
                        finishReason = "ok",
                    ),
                ),
            )
            finished.countDown()
        }
        assertTrue(sendText("同一问题问两位专家"))
        pump()
        awaitUntil(message = "两栏结束") { finished.count == 0L && !store.state.value.streaming }
        pump()
        val state = store.state.value
        // 请求体带两个 AgentSpec
        val sentAgents = api.sentMessages.single().agents.orEmpty()
        assertEquals(listOf("pi", "dsh"), sentAgents.map { it.kind })
        // 两个助手气泡，各自收到本栏增量与 serverId（不互串）
        val assistants = state.messages.filter { it.role == top.xlaw.fachuan.core.model.ChatRole.Assistant }
        assertEquals(2, assistants.size)
        val pi = assistants.first { it.agentKind == "pi" }
        val dsh = assistants.first { it.agentKind == "dsh" }
        assertEquals("甲说完", pi.content)
        assertEquals("乙说", dsh.content)
        assertEquals(101, pi.serverId)
        assertEquals(102, dsh.serverId)
        assertFalse(pi.streaming || dsh.streaming)
        assertTrue(state.recoverableSends.isEmpty())
    }

    @Test
    fun multiLanePartialFailureStillCountsAsConfirmedWithNoGlobalErrorBanner() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"))
        store.selectSession("sA")
        pump()
        store.debugUpdateState {
            it.copy(
                backends = listOf(
                    BackendOption(kind = "pi", available = true, defaultModel = "m-pi"),
                    BackendOption(kind = "dsh", available = true, defaultModel = "m-dsh"),
                ),
                selectedBackend = "pi",
            )
        }
        store.toggleAgentKind("dsh")
        val finished = java.util.concurrent.CountDownLatch(1)
        api.sendImpl = { sid, _, _, _, onFrame, _ ->
            onFrame(sseFrame(null, AgentStreamEvent(type = "delta", sessionId = sid, agent = "pi", content = "正常回答")))
            onFrame(
                sseFrame(
                    21,
                    AgentStreamEvent(
                        type = "error",
                        sessionId = sid,
                        agent = "dsh",
                        code = "backend_error",
                        message = "该 agent 本轮运行失败",
                    ),
                ),
            )
            onFrame(
                sseFrame(
                    22,
                    AgentStreamEvent(
                        type = "done",
                        sessionId = sid,
                        agent = "pi",
                        messageId = 201,
                        finishReason = "ok",
                    ),
                ),
            )
            onFrame(
                sseFrame(
                    23,
                    AgentStreamEvent(
                        type = "done",
                        sessionId = sid,
                        agent = "dsh",
                        messageId = 0,
                        finishReason = "degraded",
                    ),
                ),
            )
            finished.countDown()
        }
        assertTrue(sendText("一栏会失败"))
        pump()
        awaitUntil(message = "多栏部分失败结束") { finished.count == 0L && !store.state.value.streaming }
        pump()
        val state = store.state.value
        val pi = state.messages.first {
            it.role == top.xlaw.fachuan.core.model.ChatRole.Assistant &&
                it.agentKind == "pi"
        }
        assertEquals("正常回答", pi.content)
        assertEquals(201, pi.serverId)
        // 部分失败算本轮已确认（outbox 不残留），也不拿一栏失败拉黑全局横幅
        assertTrue(state.recoverableSends.isEmpty())
        assertNull(state.errorMessage)
    }

    @Test
    fun openHistoryAttachmentDownloadsAndClassifiesPreview() {
        assertNull(loginBlocking("alice"))
        val pdf = "%PDF-1.7 内容".toByteArray()
        api.downloadAttachmentImpl = { _, _ -> pdf }
        store.openHistoryAttachment("sA", "att-1", "起诉状.pdf")
        pump()
        awaitUntil(message = "历史附件下载完成") { store.state.value.historyAttachmentPreview != null }
        pump()
        val preview = store.state.value.historyAttachmentPreview!!
        assertEquals("起诉状.pdf", preview.filename)
        assertEquals(top.xlaw.fachuan.core.state.AttachmentIntakePolicy.PreviewKind.Pdf, preview.kind)
        assertEquals(pdf.toList(), preview.bytes.toList())
        assertNull(store.state.value.historyAttachmentLoadingId)
        assertEquals(listOf("sA" to "att-1"), api.downloadAttachmentCalls)
        store.clearHistoryAttachmentPreview()
        assertNull(store.state.value.historyAttachmentPreview)
    }

    @Test
    fun openHistoryAttachmentFailureShowsNoticeAndClearsLoading() {
        assertNull(loginBlocking("alice"))
        api.downloadAttachmentImpl = { _, _ -> throw ApiError.Http(404, "not found") }
        store.openHistoryAttachment("sA", "gone", "缺失.pdf")
        pump()
        awaitUntil(message = "失败提示") { store.state.value.statusNotice != null }
        pump()
        assertTrue(store.state.value.statusNotice!!.contains("附件不存在或已失效"))
        assertNull(store.state.value.historyAttachmentLoadingId)
        assertNull(store.state.value.historyAttachmentPreview)
        // 空字节：视为失效附件，不弹预览
        api.downloadAttachmentImpl = { _, _ -> ByteArray(0) }
        store.openHistoryAttachment("sA", "empty", "空.pdf")
        pump()
        awaitUntil(message = "空附件提示") {
            store.state.value.historyAttachmentLoadingId == null &&
                store.state.value.statusNotice!!.contains("为空")
        }
        assertNull(store.state.value.historyAttachmentPreview)
    }

    @Test
    fun userBubbleGetsAttachmentIdsAfterUploadAndSurvivesHistoryLoad() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"))
        store.selectSession("sA")
        pump()
        store.attachFile(
            top.xlaw.fachuan.core.model.OutgoingAttachment(
                id = "a1",
                filename = "证据.pdf",
                mime = "application/pdf",
                data = byteArrayOf(1, 2, 3),
            ),
        )
        store.editDraft { it.copy(text = "带附件的问题") }
        api.uploadImpl = { _, _, _, _ ->
            AttachmentReceipt(attachmentId = "att-99", filename = "证据.pdf", size = 3, mime = "application/pdf")
        }
        val finished = java.util.concurrent.CountDownLatch(1)
        api.sendImpl = { sid, _, _, _, onFrame, _ ->
            onFrame(sseFrame(null, AgentStreamEvent(type = "delta", sessionId = sid, agent = "pi", content = "收到")))
            onFrame(sseFrame(31, doneEvent(301, sessionId = sid)))
            finished.countDown()
        }
        assertTrue(store.send())
        pump()
        awaitUntil(message = "带附件发送完成") { finished.count == 0L && !store.state.value.streaming }
        pump()
        val userBubble = store.state.value.messages.first { it.role == top.xlaw.fachuan.core.model.ChatRole.User }
        val ref = userBubble.attachments.single()
        assertEquals("att-99", ref.attachmentId)
        assertEquals("证据.pdf", ref.name)
        assertEquals(listOf("证据.pdf"), userBubble.attachmentNames)
    }

    // ── 批5：L2 运行中插话 / 追问 / 撤回排队 ─────────────────────────────

    private fun steerableBackends(): List<BackendOption> = listOf(
        BackendOption(
            kind = "pi",
            label = "Pi",
            available = true,
            defaultModel = "m1",
            capabilities = BackendCapabilities(streaming = true, steer = true),
        ),
        BackendOption(
            kind = "antigravity",
            label = "Antigravity",
            available = true,
            defaultModel = "m2",
            capabilities = BackendCapabilities(streaming = true, steer = false),
        ),
    )

    /** 进入可插话的流式中态：登录 → 选会话 → 载入支持 steer 的后端 → 发送并卡在 SSE 回调。 */
    private fun startStreamingForSteer(): java.util.concurrent.CountDownLatch {
        api.backends = steerableBackends()
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"))
        store.selectSession("sA")
        store.loadBackends()
        pump()
        awaitUntil(message = "后端列表加载") { store.state.value.backends.any { it.kind == "pi" } }
        val release = java.util.concurrent.CountDownLatch(1)
        api.sendImpl = { sid, _, _, _, onFrame, _ ->
            onFrame(sseFrame(null, AgentStreamEvent(type = "delta", sessionId = sid, agent = "pi", content = "x")))
            release.await()
            // 放行后发 done：本轮确认结束 → finalizeRun → unregisterRun（清 queuedSteers）。
            onFrame(sseFrame(901, doneEvent(901, sessionId = sid)))
        }
        assertTrue(sendText("开始长任务"))
        pump()
        awaitUntil(message = "进入流式中") {
            api.sentMessages.isNotEmpty() && store.state.value.streaming &&
                store.state.value.currentSessionId == "sA"
        }
        return release
    }

    @Test
    fun steerQueuedAppendsQueuedSteerEmitsNoticeAndClearsAcceptedDraftText() {
        val release = startStreamingForSteer()
        store.editDraft { it.copy(text = "先看违约条款") }
        api.steerImpl = { _, _ -> SteerReceipt(success = true, disposition = "queued") }
        assertTrue(store.steer("先看违约条款"))
        pump()
        awaitUntil(message = "queued 回执") { store.state.value.queuedSteers == listOf("先看违约条款") }
        pump()
        assertEquals(listOf("sA" to "先看违约条款"), api.steerCalls)
        assertEquals("已排队，本轮结束后送达", store.state.value.statusNotice)
        assertFalse("请求已归位", store.state.value.isSteering)
        assertEquals("成功送达后编辑区文本被清空", "", store.state.value.draft?.text)
        release.countDown()
        Thread.sleep(30)
        pump()
    }

    @Test
    fun steerHandledEmitsHandledNoticeAndDoesNotAddQueued() {
        val release = startStreamingForSteer()
        api.steerImpl = { _, _ -> SteerReceipt(success = true, disposition = "handled") }
        assertTrue(store.steer("插入当前回答"))
        pump()
        awaitUntil(message = "handled 回执") { store.state.value.statusNotice == "已插入当前回答" }
        pump()
        assertTrue(store.state.value.queuedSteers.isEmpty())
        assertFalse(store.state.value.isSteering)
        release.countDown()
        Thread.sleep(30)
        pump()
    }

    @Test
    fun followUpCallsFollowUpEndpointAndQueuesLikeQueued() {
        val release = startStreamingForSteer()
        api.followUpImpl = { _, _ -> SteerReceipt(success = true, disposition = "follow_up") }
        assertTrue(store.followUp("干完再跑这条"))
        pump()
        awaitUntil(message = "follow_up 回执") { store.state.value.queuedSteers == listOf("干完再跑这条") }
        pump()
        assertEquals(listOf("sA" to "干完再跑这条"), api.followUpCalls)
        assertTrue("follow_up 也必须走 follow-up 端点，不调 steer", api.steerCalls.isEmpty())
        assertEquals("已排队，本轮结束后送达", store.state.value.statusNotice)
        release.countDown()
        Thread.sleep(30)
        pump()
    }

    @Test
    fun steer409ConflictShowsEndedNoticeAndKeepsDraft() {
        val release = startStreamingForSteer()
        store.editDraft { it.copy(text = "迟到的插话") }
        api.steerImpl = { _, _ -> throw ApiError.Http(409, "no running") }
        assertTrue(store.steer("迟到的插话"))
        pump()
        awaitUntil(message = "409 文案") { store.state.value.statusNotice == "本轮对话已结束，插话未送达" }
        pump()
        assertTrue(store.state.value.queuedSteers.isEmpty())
        assertFalse(store.state.value.isSteering)
        assertEquals("409 失败保留草稿", "迟到的插话", store.state.value.draft?.text)
        // UI 不清空输入框：store.steer 返回 true 仅表示已发起，草稿内容由 store 保留
        release.countDown()
        Thread.sleep(30)
        pump()
    }

    @Test
    fun steerDroppedDispositionIsRejectedWithDraftKept() {
        val release = startStreamingForSteer()
        store.editDraft { it.copy(text = "未被接受") }
        api.steerImpl = { _, _ -> SteerReceipt(success = false, disposition = "queue_full") }
        assertTrue(store.steer("未被接受"))
        pump()
        awaitUntil(message = "拒绝文案") { store.state.value.statusNotice == "插话未被接受，草稿已保留。" }
        pump()
        assertTrue(store.state.value.queuedSteers.isEmpty())
        assertEquals("未被接受", store.state.value.draft?.text)
        release.countDown()
        Thread.sleep(30)
        pump()
    }

    @Test
    fun steerNotAllowedWhenNotStreamingOrMultiCouncilOrSteerCapabilityFalse() {
        api.backends = steerableBackends()
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"))
        store.selectSession("sA")
        store.loadBackends()
        pump()
        awaitUntil(message = "后端列表加载") { store.state.value.backends.any { it.kind == "pi" } }

        // 非流式：不可插话（不发请求）
        assertFalse("非流式不可插话", store.steer("x"))
        assertTrue(api.steerCalls.isEmpty())

        val release = startStreamingForSteer()
        // 当前后端 capabilities.steer=false：不可插话
        store.selectBackend("antigravity")
        assertFalse("steer=false 的后端不可插话", store.steer("x"))
        assertTrue(api.steerCalls.isEmpty())
        // 回到支持插话的后端
        store.selectBackend("pi")
        // 多专家合议（selectedAgentKinds 非空）：即使主栏 steer=true 也不可插话
        store.toggleAgentKind("antigravity")
        assertTrue(store.state.value.selectedAgentKinds.isNotEmpty())
        assertFalse("多栏合议不可插话", store.steer("x"))
        assertFalse("多栏合议不可追问", store.followUp("x"))
        assertTrue(api.steerCalls.isEmpty() && api.followUpCalls.isEmpty())
        store.clearAgentKinds()
        // 空文本 / 空白：不发请求
        assertFalse(store.steer("   "))
        assertTrue(api.steerCalls.isEmpty())
        release.countDown()
        Thread.sleep(30)
        pump()
    }

    @Test
    fun revokeQueuedSteersClearsOnlyOnSuccessAndNotifiesFailure() {
        val release = startStreamingForSteer()
        api.steerImpl = { _, _ -> SteerReceipt(success = true, disposition = "queued") }
        assertTrue(store.steer("第一条"))
        pump()
        awaitUntil(message = "入队") { store.state.value.queuedSteers == listOf("第一条") }
        api.steerImpl = { _, _ -> SteerReceipt(success = true, disposition = "queued") }
        assertTrue(store.steer("第二条"))
        pump()
        awaitUntil(message = "两条入队") { store.state.value.queuedSteers.size == 2 }

        // 失败：不清空 queuedSteers，给提示
        api.clearQueueImpl = { ClearQueueReceipt(success = false, messages = emptyList()) }
        store.revokeQueuedSteers()
        pump()
        awaitUntil(message = "撤回失败提示") { store.state.value.statusNotice == "撤回排队消息失败，请稍后重试" }
        pump()
        assertEquals(2, store.state.value.queuedSteers.size)
        assertFalse(store.state.value.isSteering)

        // 成功：清空并提示撤回条数
        api.clearQueueImpl = { ClearQueueReceipt(success = true, messages = listOf("第一条", "第二条")) }
        store.revokeQueuedSteers()
        pump()
        awaitUntil(message = "撤回成功") {
            store.state.value.queuedSteers.isEmpty() &&
                store.state.value.statusNotice == "已撤回 2 条排队消息"
        }
        pump()
        assertEquals(listOf("sA", "sA"), api.clearQueueCalls)
        assertFalse(store.state.value.isSteering)
        release.countDown()
        Thread.sleep(30)
        pump()
    }

    @Test
    fun queuedSteersClearedOnSessionSwitchNewDraftAndRunEnd() {
        val release = startStreamingForSteer()
        api.steerImpl = { _, _ -> SteerReceipt(success = true, disposition = "queued") }
        assertTrue(store.steer("排队中"))
        pump()
        awaitUntil(message = "入队") { store.state.value.queuedSteers == listOf("排队中") }

        // 切会话：清空
        api.sessions = listOf(session("sA"), session("sB"))
        store.refreshSessions()
        pump()
        awaitUntil(message = "双会话") { store.state.value.sessions.size == 2 }
        store.selectSession("sB")
        pump()
        assertTrue("切会话清空 queuedSteers", store.state.value.queuedSteers.isEmpty())

        // 回到 sA（仍在流式）再插话，然后「新对话」也清空
        store.selectSession("sA")
        pump()
        api.steerImpl = { _, _ -> SteerReceipt(success = true, disposition = "queued") }
        awaitUntil(message = "sA 流式中") { store.state.value.streaming }
        assertTrue(store.steer("再排队"))
        pump()
        awaitUntil(message = "再入队") { store.state.value.queuedSteers == listOf("再排队") }
        store.newLocalDraft()
        pump()
        assertTrue("新对话清空 queuedSteers", store.state.value.queuedSteers.isEmpty())

        // 回到 sA，再排队，然后本轮结束（unregisterRun）→ 清空
        store.selectSession("sA")
        pump()
        awaitUntil(message = "sA 流式中2") { store.state.value.streaming }
        assertTrue(store.steer("本轮末尾"))
        pump()
        awaitUntil(message = "入队3") { store.state.value.queuedSteers == listOf("本轮末尾") }
        release.countDown()
        awaitUntil(message = "流式结束") { !store.state.value.streaming }
        pump()
        assertTrue("本轮结束后清空 queuedSteers: ${store.state.value.queuedSteers}", store.state.value.queuedSteers.isEmpty())
    }

    // ── N-R6-03：run 失败时已排队（queued）的插话/追问不得静默丢弃 ──

    /** 进入可插话的流式中态，放行后由注入的 [finishFrames] 结束本轮（用于模拟失败结束）。 */
    private fun startStreamingForSteerWithFailure(
        release: java.util.concurrent.CountDownLatch,
        vararg finishFrames: SSEFrame,
    ) {
        api.backends = steerableBackends()
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"))
        store.selectSession("sA")
        store.loadBackends()
        pump()
        awaitUntil(message = "后端列表加载") { store.state.value.backends.any { it.kind == "pi" } }
        api.sendImpl = { sid, _, _, _, onFrame, _ ->
            onFrame(sseFrame(null, AgentStreamEvent(type = "delta", sessionId = sid, agent = "pi", content = "x")))
            release.await()
            finishFrames.forEach { frame -> onFrame(frame.copy(event = frame.event.copy(sessionId = sid))) }
        }
        assertTrue(sendText("开始长任务"))
        pump()
        awaitUntil(message = "进入流式中") {
            api.sentMessages.isNotEmpty() && store.state.value.streaming &&
                store.state.value.currentSessionId == "sA"
        }
    }

    @Test
    fun failedRunSettleNotifiesUnsentQueuedSteersClearsQueueAndRestoresDraft() {
        val release = java.util.concurrent.CountDownLatch(1)
        startStreamingForSteerWithFailure(
            release,
            sseFrame(902, AgentStreamEvent(type = "error", code = "unknown", message = "ToolRetriesExceeded")),
            sseFrame(903, doneEvent(0, reason = "error")),
        )
        val collected = CopyOnWriteArrayList<String>()
        val collectScope = kotlinx.coroutines.CoroutineScope(mainDispatcher)
        val job = collectScope.launch { store.notices.collect { collected.add(it) } }
        pump()
        // 两条排队：一条插话 + 一条追问（steer/follow-up 均 disposition=queued）
        api.steerImpl = { _, _ -> SteerReceipt(success = true, disposition = "queued") }
        assertTrue(store.steer("先看违约条款"))
        pump()
        awaitUntil(message = "第一条入队") { store.state.value.queuedSteers == listOf("先看违约条款") }
        api.followUpImpl = { _, _ -> SteerReceipt(success = true, disposition = "follow_up") }
        assertTrue(store.followUp("干完再跑这条"))
        pump()
        awaitUntil(message = "第二条入队") {
            store.state.value.queuedSteers == listOf("先看违约条款", "干完再跑这条")
        }
        // 放行 → error 帧 + done(error) → finalizeRun 失败 → reconcile 收尾 → unregisterRun
        release.countDown()
        awaitUntil(message = "失败结算") {
            !store.state.value.streaming && store.state.value.statusNotice.orEmpty().contains("本轮失败")
        }
        pump()
        val state = store.state.value
        assertTrue("失败后排队条必须清空: ${state.queuedSteers}", state.queuedSteers.isEmpty())
        assertFalse(state.isSteering)
        // 不能无声丢弃：statusNotice + notices 必须逐条提示未送达文本
        val notice = state.statusNotice.orEmpty()
        assertTrue("失败结算必须给未送达提示: $notice", notice.contains("本轮失败"))
        assertTrue("提示必须含第一条原文: $notice", notice.contains("先看违约条款"))
        assertTrue("提示必须含第二条原文: $notice", notice.contains("干完再跑这条"))
        assertTrue("提示必须说明可重新发送: $notice", notice.contains("可重新发送"))
        assertTrue("notices 流必须收到同一提示: $collected", collected.any { it == notice })
        // 草稿为空时把未送达文本放回编辑区（不丢失）
        assertEquals(
            "未送达排队文本应放回草稿",
            "先看违约条款\n干完再跑这条",
            state.draft?.text,
        )
        job.cancel()
    }

    @Test
    fun failedRunSettleDoesNotOverwriteNonEmptyDraftWhenNotifying() {
        val release = java.util.concurrent.CountDownLatch(1)
        startStreamingForSteerWithFailure(
            release,
            sseFrame(904, AgentStreamEvent(type = "error", code = "unknown", message = "ToolRetriesExceeded")),
        )
        api.steerImpl = { _, _ -> SteerReceipt(success = true, disposition = "queued") }
        assertTrue(store.steer("先看违约条款"))
        pump()
        awaitUntil(message = "入队") { store.state.value.queuedSteers == listOf("先看违约条款") }
        // 用户已经在编辑区写了新内容 → 失败结算不得覆盖
        store.editDraft { it.copy(text = "我新写的草稿") }
        pump()
        release.countDown()
        awaitUntil(message = "失败结算") {
            !store.state.value.streaming && store.state.value.statusNotice.orEmpty().contains("先看违约条款")
        }
        pump()
        val state = store.state.value
        assertTrue(state.queuedSteers.isEmpty())
        assertTrue("仍须给未送达提示: ${state.statusNotice}", state.statusNotice.orEmpty().contains("先看违约条款"))
        assertEquals("已有草稿不得被覆盖", "我新写的草稿", state.draft?.text)
    }

    @Test
    fun unsentQueuedSteersNoticeListsItemsAndTruncatesOverThree() {
        assertEquals(
            "本轮失败，已排队的插话/追问未送达：A；B（可重新发送）",
            unsentQueuedSteersNotice(listOf("A", "B")),
        )
        assertEquals(
            "本轮失败，已排队的插话/追问未送达：A；B C 单行化；D；等共 4 条（可重新发送）",
            unsentQueuedSteersNotice(listOf("A", "B\nC 单行化", "D", "E")),
        )
    }

    @Test
    fun steerClearsQueuedOnLogoutAndRejectsReentryWhileInFlight() {
        val release = startStreamingForSteer()
        val gate = java.util.concurrent.CountDownLatch(1)
        api.steerImpl = { _, _ ->
            gate.await()
            SteerReceipt(success = true, disposition = "queued")
        }
        assertTrue(store.steer("在飞"))
        pump()
        awaitUntil(message = "请求已发出且在飞") { store.state.value.isSteering && api.steerCalls.size == 1 }
        assertFalse("在飞期间防重入", store.steer("第二次"))
        assertEquals(1, api.steerCalls.size)
        gate.countDown()
        pump()
        awaitUntil(message = "归位") { !store.state.value.isSteering && store.state.value.queuedSteers == listOf("在飞") }

        // 登出清空
        store.logout()
        pump()
        assertTrue(store.state.value.queuedSteers.isEmpty())
        assertFalse(store.state.value.isSteering)
        release.countDown()
        Thread.sleep(30)
        pump()
    }

    // ── D-21：ui_action / ui_snapshot_request 实时回执 ────────────────────

    private fun startStreamingWithFrame(vararg frames: SSEFrame): java.util.concurrent.CountDownLatch {
        api.backends = steerableBackends()
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"))
        store.selectSession("sA")
        store.loadBackends()
        pump()
        awaitUntil(message = "后端列表加载") { store.state.value.backends.any { it.kind == "pi" } }
        val release = java.util.concurrent.CountDownLatch(1)
        api.sendImpl = { sid, _, _, _, onFrame, _ ->
            onFrame(sseFrame(null, AgentStreamEvent(type = "delta", sessionId = sid, agent = "pi", content = "x")))
            frames.forEach { f ->
                val ev = f.event.copy(sessionId = sid)
                onFrame(f.copy(event = ev))
            }
            release.await()
            onFrame(sseFrame(901, doneEvent(901, sessionId = sid)))
        }
        assertTrue(sendText("触发 UI 动作"))
        pump()
        awaitUntil(message = "进入流式中") {
            api.sentMessages.isNotEmpty() && store.state.value.streaming &&
                store.state.value.currentSessionId == "sA"
        }
        return release
    }

    @Test
    fun liveUiCopilotOpenSendsOkReceiptAndOpensWebPath() {
        val openArgs = kotlinx.serialization.json.buildJsonObject {
            put("origin", kotlinx.serialization.json.JsonPrimitive("case"))
            put("refId", kotlinx.serialization.json.JsonPrimitive(515))
            put("title", kotlinx.serialization.json.JsonPrimitive("示例案件 515"))
        }
        val release = startStreamingWithFrame(
            sseFrame(
                10,
                AgentStreamEvent(
                    type = "ui_action",
                    agent = "pi",
                    callId = "call-1",
                    action = "ui_copilot_open",
                    arguments = openArgs,
                ),
            ),
        )
        awaitUntil(message = "ui_action 回执已发") { api.uiActionResultCalls.size == 1 }
        val call = api.uiActionResultCalls.single()
        assertEquals("call-1", call.callId)
        assertEquals("ok", call.outcome)
        assertEquals("", call.code)
        assertEquals("", call.detail)
        assertEquals("native", call.observedLocation)
        assertEquals("/cases/515", store.state.value.pendingWebPath)
        assertEquals("web", store.state.value.pendingTab)
        release.countDown()
        Thread.sleep(30)
        pump()
    }

    @Test
    fun liveUiActionUnsupportedSendsAbortedAndDoesNotOpenWebPath() {
        val release = startStreamingWithFrame(
            sseFrame(
                11,
                AgentStreamEvent(
                    type = "ui_action",
                    agent = "pi",
                    callId = "call-2",
                    action = "ui_navigate",
                    arguments = kotlinx.serialization.json.buildJsonObject {
                        put("path", kotlinx.serialization.json.JsonPrimitive("/cases/1"))
                    },
                ),
            ),
        )
        awaitUntil(message = "ui_action 回执已发") { api.uiActionResultCalls.size == 1 }
        val call = api.uiActionResultCalls.single()
        assertEquals("call-2", call.callId)
        assertEquals("aborted", call.outcome)
        assertEquals("unsupported", call.code)
        assertEquals("原生端暂不直接执行该页面动作，可切到 Web 标签打开", call.detail)
        assertEquals("native", call.observedLocation)
        assertNull("非支持动作不切 Web", store.state.value.pendingWebPath)
        release.countDown()
        Thread.sleep(30)
        pump()
    }

    @Test
    fun liveUiActionDuplicateCallIdSendsReceiptOnce() {
        val frame = sseFrame(
            12,
            AgentStreamEvent(
                type = "ui_action",
                agent = "pi",
                callId = "call-dup",
                action = "ui_navigate",
                arguments = kotlinx.serialization.json.buildJsonObject {
                    put("path", kotlinx.serialization.json.JsonPrimitive("/cases/1"))
                },
            ),
        )
        val release = startStreamingWithFrame(frame, frame)
        awaitUntil(message = "ui_action 回执已发") { api.uiActionResultCalls.isNotEmpty() }
        Thread.sleep(30)
        pump()
        assertEquals("同一 callId 只发一次", 1, api.uiActionResultCalls.size)
        assertEquals("call-dup", api.uiActionResultCalls.single().callId)
        release.countDown()
        Thread.sleep(30)
        pump()
    }

    @Test
    fun liveUiSnapshotRequestSendsNativeEmptySnapshot() {
        val release = startStreamingWithFrame(
            sseFrame(
                13,
                AgentStreamEvent(
                    type = "ui_snapshot_request",
                    agent = "pi",
                    requestId = "req-42",
                    page = "case-detail",
                ),
            ),
        )
        awaitUntil(message = "ui_snapshot 回执已发") { api.uiSnapshotCalls.size == 1 }
        val call = api.uiSnapshotCalls.single()
        assertEquals("req-42", call.requestId)
        assertEquals("native", call.route)
        assertEquals("原生端无页面状态", call.note)
        assertTrue(call.state.isEmpty())
        assertTrue(call.availableActions.isEmpty())
        assertTrue(call.blockedActions.isEmpty())
        assertTrue(call.privateState.isEmpty())
        release.countDown()
        Thread.sleep(30)
        pump()
    }

    @Test
    fun replayUiActionAndSnapshotDoNotSendReceipts() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"))
        store.selectSession("sA")
        pump()
        api.replay["sA"] = listOf(
            AgentStreamEvent(
                type = "ui_action",
                sessionId = "sA",
                callId = "call-replay",
                action = "ui_copilot_open",
                arguments = kotlinx.serialization.json.buildJsonObject {
                    put("origin", kotlinx.serialization.json.JsonPrimitive("case"))
                    put("refId", kotlinx.serialization.json.JsonPrimitive(515))
                    put("title", kotlinx.serialization.json.JsonPrimitive("示例案件 515"))
                },
            ),
            AgentStreamEvent(type = "ui_snapshot_request", sessionId = "sA", requestId = "req-replay"),
        )
        api.history["sA"] = listOf(
            AgentHistoryMessage(messageId = 3, role = "user", content = "我的问题"),
            AgentHistoryMessage(messageId = 4, role = "assistant", content = "回答"),
        )
        store.reconcile("sA")
        pump()
        awaitUntil(message = "reconcile 完成") {
            store.state.value.messages.any { it.serverId == 4 }
        }
        pump()
        assertTrue("replay 路径不得发 ui_action 回执", api.uiActionResultCalls.isEmpty())
        assertTrue("replay 路径不得发 ui_snapshot 回执", api.uiSnapshotCalls.isEmpty())
        assertNull("replay 路径不得切 Web", store.state.value.pendingWebPath)
    }

    @Test
    fun uiActionReceiptUnauthorizedAfterLogoutDoesNotWriteBack() {
        val gate = java.util.concurrent.CountDownLatch(1)
        api.uiActionResultImpl = {
            gate.await()
            throw ApiError.Unauthorized
        }
        val release = startStreamingWithFrame(
            sseFrame(
                14,
                AgentStreamEvent(
                    type = "ui_action",
                    agent = "pi",
                    callId = "call-auth",
                    action = "ui_navigate",
                    arguments = kotlinx.serialization.json.buildJsonObject {
                        put("path", kotlinx.serialization.json.JsonPrimitive("/cases/1"))
                    },
                ),
            ),
        )
        awaitUntil(message = "回执在飞") { api.uiActionResultCalls.size == 1 }
        store.logout()
        pump()
        val versionAfterLogout = store.state.value.tokenVersion
        gate.countDown()
        Thread.sleep(50)
        pump()
        assertEquals("登出后旧回执返回不得再改状态", versionAfterLogout, store.state.value.tokenVersion)
        assertFalse("手动登出不应被旧 401 改成登录失效", store.state.value.loggedOutByAuth)
        release.countDown()
        Thread.sleep(30)
        pump()
    }

    // ── 批9：ui_action 反馈条 + 过程小字 ────────────────────────────────

    @Test
    fun uiActionBannerRunningThenOkAndClearsAfter1200ms() {
        val gate = java.util.concurrent.CountDownLatch(1)
        api.uiActionResultImpl = {
            gate.await()
            UiActionReceipt(accepted = true, success = true)
        }
        val openArgs = kotlinx.serialization.json.buildJsonObject {
            put("origin", kotlinx.serialization.json.JsonPrimitive("case"))
            put("refId", kotlinx.serialization.json.JsonPrimitive(515))
            put("title", kotlinx.serialization.json.JsonPrimitive("示例案件 515"))
        }
        val release = startStreamingWithFrame(
            sseFrame(
                21,
                AgentStreamEvent(
                    type = "ui_action",
                    agent = "pi",
                    callId = "banner-ok",
                    action = "ui_copilot_open",
                    arguments = openArgs,
                ),
            ),
        )
        awaitUntil(message = "回执在飞") { api.uiActionResultCalls.size == 1 }
        val running = store.state.value.uiActionBanner
        assertNotNull("收到 ui_action 应立即亮 running 反馈条", running)
        assertEquals("ui_copilot_open", running?.action)
        assertEquals("running", running?.state)
        assertEquals("/cases/515", running?.webPath)
        gate.countDown()
        // 只推进当前任务（不推进虚拟时间），先观察终态 ok，再验证 1.2s 后自动清空。
        awaitCurrent(message = "回执返回并进入 ok") {
            store.state.value.uiActionBanner?.state == "ok"
        }
        assertEquals("/cases/515", store.state.value.uiActionBanner?.webPath)
        scheduler.advanceTimeBy(1_000)
        scheduler.runCurrent()
        assertNotNull("1.2s 之前 ok 条仍在", store.state.value.uiActionBanner)
        scheduler.advanceTimeBy(200)
        scheduler.runCurrent()
        assertNull("1.2s 后 ok 条自动清空", store.state.value.uiActionBanner)
        release.countDown()
        Thread.sleep(30)
        pump()
    }

    @Test
    fun uiActionBannerErrorKeeps8000msWithWebFallback() {
        val gate = java.util.concurrent.CountDownLatch(1)
        api.uiActionResultImpl = {
            gate.await()
            UiActionReceipt(accepted = true, success = true)
        }
        val release = startStreamingWithFrame(
            sseFrame(
                22,
                AgentStreamEvent(
                    type = "ui_action",
                    agent = "pi",
                    callId = "banner-err",
                    action = "ui_navigate",
                    arguments = kotlinx.serialization.json.buildJsonObject {
                        put("path", kotlinx.serialization.json.JsonPrimitive("/cases/1"))
                    },
                ),
            ),
        )
        awaitUntil(message = "回执在飞") { api.uiActionResultCalls.size == 1 }
        assertEquals("running", store.state.value.uiActionBanner?.state)
        gate.countDown()
        awaitCurrent(message = "回执返回并进入 error") {
            store.state.value.uiActionBanner?.state == "error"
        }
        val error = store.state.value.uiActionBanner
        assertEquals("ui_navigate", error?.action)
        assertNull("不支持的页面动作无 webPath", error?.webPath)
        assertEquals("原生端暂不直接执行该页面动作，可切到 Web 标签打开", error?.detail)
        scheduler.advanceTimeBy(1_200)
        scheduler.runCurrent()
        assertNotNull("error 条在 1.2s 时仍保留", store.state.value.uiActionBanner)
        scheduler.advanceTimeBy(6_800)
        scheduler.runCurrent()
        assertNull("error 条 8s 后自动清空", store.state.value.uiActionBanner)
        release.countDown()
        Thread.sleep(30)
        pump()
    }

    @Test
    fun uiActionBannerClearedByNewLocalDraftAndLogout() {
        val gate = java.util.concurrent.CountDownLatch(1)
        api.uiActionResultImpl = {
            gate.await()
            UiActionReceipt(accepted = true, success = true)
        }
        val release = startStreamingWithFrame(
            sseFrame(
                23,
                AgentStreamEvent(
                    type = "ui_action",
                    agent = "pi",
                    callId = "banner-clear",
                    action = "ui_navigate",
                    arguments = kotlinx.serialization.json.buildJsonObject {
                        put("path", kotlinx.serialization.json.JsonPrimitive("/cases/2"))
                    },
                ),
            ),
        )
        awaitUntil(message = "回执在飞") { api.uiActionResultCalls.size == 1 }
        assertNotNull(store.state.value.uiActionBanner)
        store.newLocalDraft()
        pump()
        assertNull("新建草稿清空反馈条", store.state.value.uiActionBanner)
        gate.countDown()
        release.countDown()
        Thread.sleep(30)
        pump()

        val gate2 = java.util.concurrent.CountDownLatch(1)
        api.uiActionResultImpl = {
            gate2.await()
            UiActionReceipt(accepted = true, success = true)
        }
        val release2 = startStreamingWithFrame(
            sseFrame(
                24,
                AgentStreamEvent(
                    type = "ui_action",
                    agent = "pi",
                    callId = "banner-logout",
                    action = "ui_navigate",
                    arguments = kotlinx.serialization.json.buildJsonObject {
                        put("path", kotlinx.serialization.json.JsonPrimitive("/cases/2"))
                    },
                ),
            ),
        )
        awaitUntil(message = "第二次回执在飞") { api.uiActionResultCalls.size == 2 }
        assertNotNull(store.state.value.uiActionBanner)
        store.logout()
        pump()
        assertNull("登出清空反馈条", store.state.value.uiActionBanner)
        gate2.countDown()
        release2.countDown()
        Thread.sleep(30)
        pump()
    }

    @Test
    fun messageProcessLineAppendsDistinctUiActions() {
        val base = CopilotMessage(
            id = "m1",
            role = top.xlaw.fachuan.core.model.ChatRole.Assistant,
            uiActionLog = listOf(
                UiActionRecord(type = "ui_action", id = "a1", action = "ui_copilot_open"),
                UiActionRecord(type = "ui_action", id = "a2", action = "ui_navigate"),
                UiActionRecord(type = "ui_action", id = "a3", action = "ui_navigate"),
                UiActionRecord(type = "ui_snapshot_request", id = "s1", page = "case"),
            ),
        )
        assertEquals(
            "已执行页面动作：ui_copilot_open、ui_navigate",
            messageProcessLine(base),
        )
        assertNull(top.xlaw.fachuan.ui.bot.messageProcessLine(base.copy(uiActionLog = emptyList())))
    }

    @Test
    fun botShortcutMappingCoversDexKeyboardConventions() {
        val key = androidx.compose.ui.input.key.Key
        assertEquals(BotShortcut.NewChat, botShortcutFor(key.N, true, false, false, false))
        assertEquals(BotShortcut.Find, botShortcutFor(key.F, true, false, false, false))
        assertNull("无修饰 F 不消费", botShortcutFor(key.F, false, false, false, false))
        assertEquals(BotShortcut.SendOrSteer, botShortcutFor(key.Enter, true, false, false, false))
        assertEquals(BotShortcut.SendOrSteer, botShortcutFor(key.NumPadEnter, false, true, true, true))
        assertEquals(BotShortcut.Stop, botShortcutFor(key.Escape, false, false, true, false))
        assertNull("非流式 Esc 不消费", botShortcutFor(key.Escape, false, false, false, false))
        assertNull("普通字符键交 TextField", botShortcutFor(key.A, false, false, true, true))
        assertNull("Shift+Enter 交默认换行", botShortcutFor(key.Enter, false, false, true, true))
    }

    /** 只推进当前已到期任务（不推进虚拟时钟），用于观察 delay 之前的状态。 */
    private fun awaitCurrent(timeoutMs: Long = 4000, message: String = "condition", cond: () -> Boolean) {
        val deadline = System.currentTimeMillis() + timeoutMs
        while (System.currentTimeMillis() < deadline) {
            scheduler.runCurrent()
            if (cond()) return
            Thread.sleep(3)
        }
        scheduler.runCurrent()
        assertTrue("等待超时: $message", cond())
    }

    // ── R2-14：换号清 WebView 平台状态 + L4 置顶/归档账号命名空间 ─────────

    @Test
    fun bindAccountSwitchClearsWebViewPlatformStateButSameAccountDoesNot() {
        val webCleanups = CopyOnWriteArrayList<String>()
        store = newStore(onCleanupWebViewState = { webCleanups.add(store.state.value.accountId ?: "none") })
        assertNull(loginBlocking("alice"))
        pump()
        Thread.sleep(30)
        pump()
        assertTrue("首次绑定不应触发 WebView 清理（无旧账号可泄漏）: $webCleanups", webCleanups.isEmpty())

        // 同账号 re-login（bindAccount 幂等提前返回）：不误清 Cookie/WebStorage
        assertNull(loginBlocking("alice"))
        pump()
        Thread.sleep(30)
        pump()
        assertTrue("同账号 re-login 不得清 WebView 状态: $webCleanups", webCleanups.isEmpty())

        // 换号（bob）：必须清 WebView Cookie/WebStorage
        assertNull(loginBlocking("bob"))
        pump()
        awaitUntil(message = "换号触发 WebView 清理") { webCleanups.isNotEmpty() }
        pump()
        assertEquals("换号应恰好触发一次 WebView 清理", 1, webCleanups.size)
        assertEquals("WebView 清理应在新账号上下文执行", store.state.value.accountId, webCleanups.first())
    }

    @Test
    fun webTokenUpdateDifferentAccountClearsWebViewPlatformStateAndSameAccountDoesNot() {
        val webCleanups = CopyOnWriteArrayList<Long>()
        store = newStore(onCleanupWebViewState = { webCleanups.add(System.nanoTime()) })
        assertNull(loginBlocking("alice"))
        pump()
        Thread.sleep(30)
        pump()
        assertTrue("首次绑定不触发 WebView 清理", webCleanups.isEmpty())

        // 同账号 Web tokenUpdate（/organization/me 仍返回 alice）：不触发清理
        val tokenVersionBefore = store.state.value.tokenVersion
        store.onWebTokenUpdate("a.alice.c", "refresh-alice-2")
        pump()
        awaitUntil(message = "同账号 Web token 更新") {
            store.state.value.user?.username == "alice" &&
                store.state.value.tokenVersion > tokenVersionBefore
        }
        pump()
        Thread.sleep(30)
        pump()
        assertTrue("同账号 Web tokenUpdate 不得清 WebView 状态: $webCleanups", webCleanups.isEmpty())

        // Web 拿到 bob 的 token：换号必须清 WebView 状态
        store.onWebTokenUpdate("a.bob.c", "refresh-bob")
        pump()
        awaitUntil(message = "Web 换号触发 WebView 清理") {
            store.state.value.user?.username == "bob" && webCleanups.isNotEmpty()
        }
        pump()
        assertEquals("Web 换号应恰好触发一次 WebView 清理", 1, webCleanups.size)
    }

    @Test
    fun bindAccountSwitchDoesNotCarryOverOldAccountSessionOrganization() {
        // 用真实 SettingsStore（DataStore 临时文件）验证换号后按账号隔离的 L4 偏好
        val dir = java.nio.file.Files.createTempDirectory("r2-14-settings").toFile()
        val settingsScope = kotlinx.coroutines.CoroutineScope(
            kotlinx.coroutines.SupervisorJob() + kotlinx.coroutines.Dispatchers.IO,
        )
        val settingsStore = SettingsStore(
            androidx.datastore.preferences.core.PreferenceDataStoreFactory.create(scope = settingsScope) {
                java.io.File(dir, "settings.preferences_pb")
            },
        )
        try {
            store = newStore(settingsStore = settingsStore)
            assertNull(loginBlocking("alice"))
            pump()
            val aliceAccount = store.state.value.accountId!!
            kotlinx.coroutines.runBlocking {
                settingsStore.updateSessionOrganization(aliceAccount) {
                    SessionOrganization(
                        pinnedSessionIds = listOf("alice-session-1"),
                        archivedSessionIds = listOf("alice-session-2"),
                    )
                }
            }
            assertEquals(
                listOf("alice-session-1"),
                settingsStore.sessionOrganizationSnapshot(aliceAccount).pinnedSessionIds,
            )

            // 换号 bob：bob 命名空间下不得读到 alice 的置顶/归档
            assertNull(loginBlocking("bob"))
            pump()
            val bobAccount = store.state.value.accountId!!
            assertTrue(bobAccount != aliceAccount)
            val bobOrg = kotlinx.coroutines.runBlocking {
                settingsStore.sessionOrganizationFlow(bobAccount).first()
            }
            assertEquals(SessionOrganization(), bobOrg)
            // alice 自己的命名空间仍保留（只隔离不误删；登出/清理由显式 clear 负责）
            val aliceOrg = kotlinx.coroutines.runBlocking {
                settingsStore.sessionOrganizationFlow(aliceAccount).first()
            }
            assertEquals(listOf("alice-session-1"), aliceOrg.pinnedSessionIds)
            assertEquals(listOf("alice-session-2"), aliceOrg.archivedSessionIds)
        } finally {
            settingsScope.cancel()
            dir.deleteRecursively()
        }
    }

    @Test
    fun bindAccountSwitchPurgesLegacyGlobalSessionOrgKeys() {
        val dir = java.nio.file.Files.createTempDirectory("r2-14-legacy").toFile()
        val settingsScope = kotlinx.coroutines.CoroutineScope(
            kotlinx.coroutines.SupervisorJob() + kotlinx.coroutines.Dispatchers.IO,
        )
        val file = java.io.File(dir, "settings.preferences_pb")
        try {
            val ds = androidx.datastore.preferences.core.PreferenceDataStoreFactory.create(scope = settingsScope) {
                file
            }
            // 模拟旧版本写入的全局键（不含 accountId）
            kotlinx.coroutines.runBlocking {
                ds.edit { prefs ->
                    prefs[androidx.datastore.preferences.core.stringPreferencesKey("pinned_session_ids")] = "evil-pin"
                    prefs[androidx.datastore.preferences.core.stringPreferencesKey("archived_session_ids")] =
                        "evil-arch"
                }
            }
            val settingsStore = SettingsStore(ds)
            store = newStore(settingsStore = settingsStore)
            assertNull(loginBlocking("alice"))
            pump()
            assertNull(loginBlocking("bob"))
            pump()
            awaitUntil(message = "换号后旧全局键已清") {
                val raw = file.readBytes().toString(Charsets.ISO_8859_1)
                !raw.contains("evil-pin") && !raw.contains("evil-arch")
            }
            val raw = file.readBytes().toString(Charsets.ISO_8859_1)
            val pinnedKeys = Regex("pinned_session_ids[_a-z0-9-]*").findAll(raw).map { it.value }.toSet()
            val archivedKeys = Regex("archived_session_ids[_a-z0-9-]*").findAll(raw).map { it.value }.toSet()
            assertFalse("换号后不得残留全局 pinned_session_ids: $pinnedKeys", pinnedKeys.any { it == "pinned_session_ids" })
            assertFalse(
                "换号后不得残留全局 archived_session_ids: $archivedKeys",
                archivedKeys.any { it == "archived_session_ids" },
            )
        } finally {
            settingsScope.cancel()
            dir.deleteRecursively()
        }
    }

    // ── 专业 Bot 收件人选择（B23，对齐 Apple P2-6）────────────────────

    private fun bot(
        id: String,
        name: String = "合同审查专家",
        agentKind: String = "pi",
        model: String = "",
        scopeOrigin: String = "global",
        scopeRefId: Int? = null,
        scopeTitle: String = "",
    ) = AgentBot(
        botId = id,
        name = name,
        agentKind = agentKind,
        model = model,
        scopeOrigin = scopeOrigin,
        scopeRefId = scopeRefId,
        scopeTitle = scopeTitle,
    )

    @Test
    fun selectBotOnNewDraftSetsSelectedBotAndCreatesSessionWithBotId() {
        assertNull(loginBlocking("alice"))
        seedSessions()
        store.newLocalDraft()
        pump()
        val expert = bot("bot-expert")
        store.selectBot(expert)
        pump()
        assertEquals("bot-expert", store.state.value.selectedBotId)
        assertNull("新对话点选全局 Bot 不重开草稿", store.state.value.currentSessionId)
        api.sendImpl = { sid, _, _, _, emit, _ ->
            emit(sseFrame(1, doneEvent(21, sessionId = sid)))
        }
        assertTrue(sendText("审查这份合同"))
        pump()
        awaitUntil(message = "建会话带 bot_id 且收尾") {
            api.createSessionBotCalls.isNotEmpty() && !store.state.value.streaming
        }
        pump()
        assertEquals(listOf<String?>("bot-expert"), api.createSessionBotCalls.toList())
        assertEquals("bot-expert", store.state.value.selectedBotId)
    }

    @Test
    fun selectBotWithCaseScopeStartsDraftInThatScope() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"))
        store.selectSession("sA")
        pump()
        store.selectBot(
            bot("bot-case", name = "案件助手", scopeOrigin = "case", scopeRefId = 7, scopeTitle = "某合同纠纷"),
        )
        pump()
        val state = store.state.value
        assertNull("带范围 Bot 切到新本地草稿", state.currentSessionId)
        assertEquals(SessionScope(SessionScope.Kind.Case, 7, "某合同纠纷"), state.scope)
        assertEquals("bot-case", state.selectedBotId)
    }

    @Test
    fun selectBotOnExistingSessionStartsNewDraft() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"))
        store.selectSession("sA")
        pump()
        store.selectBot(bot("bot-global"))
        pump()
        val state = store.state.value
        assertNull("旧会话上点全局 Bot 必须开新稿，不能改绑既有会话", state.currentSessionId)
        assertEquals("bot-global", state.selectedBotId)
    }

    @Test
    fun selectSessionBackfillsSelectedBotIdFromSession() {
        assertNull(loginBlocking("alice"))
        val bound = AgentSession(
            sessionId = "s-bot",
            title = "带 Bot 会话",
            origin = "chat",
            botId = "bot-A",
        )
        val bare = AgentSession(sessionId = "s-bare", title = "裸会话", origin = "chat", botId = "  ")
        seedSessions(bound, bare)
        store.selectSession("s-bot")
        pump()
        assertEquals("bot-A", store.state.value.selectedBotId)
        store.selectSession("s-bare")
        pump()
        assertNull("裸会话/空白 bot_id 必须清槽", store.state.value.selectedBotId)
    }

    @Test
    fun newLocalDraftClearsSelectedBotId() {
        assertNull(loginBlocking("alice"))
        seedSessions()
        store.newLocalDraft()
        pump()
        store.selectBot(bot("bot-1"))
        pump()
        assertEquals("bot-1", store.state.value.selectedBotId)
        store.newLocalDraft()
        pump()
        assertNull("新对话不继承上次选的专业 Bot", store.state.value.selectedBotId)
    }

    @Test
    fun selectBotWhileStreamingShowsErrorAndDoesNotChange() {
        assertNull(loginBlocking("alice"))
        seedSessions(session("sA"))
        store.selectSession("sA")
        pump()
        val started = java.util.concurrent.CountDownLatch(1)
        val release = java.util.concurrent.CountDownLatch(1)
        api.sendImpl = { sid, _, _, _, onFrame, _ ->
            onFrame(sseFrame(null, AgentStreamEvent(type = "delta", sessionId = sid, agent = "pi", content = "半截")))
            started.countDown()
            release.await()
            onFrame(sseFrame(2, doneEvent(31, sessionId = sid)))
        }
        assertTrue(sendText("流式问题"))
        pump()
        awaitUntil(message = "流式开始") { started.count == 0L && store.state.value.streaming }
        store.selectBot(bot("bot-late"))
        pump()
        assertEquals("请等本轮结束再切换专业 Bot", store.state.value.errorMessage)
        assertNull("流式中拒绝切换，不改收件人槽", store.state.value.selectedBotId)
        assertEquals("sA", store.state.value.currentSessionId)
        release.countDown()
        awaitUntil(message = "流式收尾") { !store.state.value.streaming }
    }

    @Test
    fun loadBotsFetchesListAndKeepsOldOnFailure() {
        assertNull(loginBlocking("alice"))
        pump()
        api.fetchBotsImpl = { listOf(bot("b-1", name = "合同审查专家")) }
        store.loadBots()
        pump()
        awaitUntil(message = "bots 加载") { store.state.value.bots.size == 1 }
        assertEquals("合同审查专家", store.state.value.bots.single().name)
        api.fetchBotsImpl = { throw ApiError.Transport(IOException("offline")) }
        store.loadBots()
        pump()
        Thread.sleep(20)
        pump()
        assertEquals("失败保留旧清单", 1, store.state.value.bots.size)
    }

    @Test
    fun shareInboundNewLocalDraftKeepsSelectedBotId() {
        assertNull(loginBlocking("alice"))
        seedSessions()
        store.newLocalDraft()
        pump()
        store.selectBot(bot("bot-shared", name = "分享处理助手"))
        pump()
        assertEquals("bot-shared", store.state.value.selectedBotId)
        // 模拟分享入站：FachuanRoot share 分支 newLocalDraft(keepBotSelection = true) + 写入分享文案
        store.newLocalDraft(keepBotSelection = true)
        pump()
        assertEquals("分享入站不得清掉刚选好的专业 Bot", "bot-shared", store.state.value.selectedBotId)
        api.sendImpl = { sid, _, _, _, emit, _ ->
            emit(sseFrame(1, doneEvent(22, sessionId = sid)))
        }
        store.editDraft { it.copy(text = "请只回复：收到。") }
        assertTrue(store.send())
        pump()
        awaitUntil(message = "分享触发建会话带 bot_id 且收尾") {
            api.createSessionBotCalls.isNotEmpty() && !store.state.value.streaming
        }
        pump()
        assertEquals(listOf<String?>("bot-shared"), api.createSessionBotCalls.toList())
    }

    @Test
    fun newLocalDraftDefaultsStillClearsSelectedBotId() {
        assertNull(loginBlocking("alice"))
        seedSessions()
        store.newLocalDraft()
        pump()
        store.selectBot(bot("bot-clear"))
        pump()
        assertEquals("bot-clear", store.state.value.selectedBotId)
        store.newLocalDraft()
        pump()
        assertNull("显式新对话（默认参数）仍清收件人槽", store.state.value.selectedBotId)
    }
}
