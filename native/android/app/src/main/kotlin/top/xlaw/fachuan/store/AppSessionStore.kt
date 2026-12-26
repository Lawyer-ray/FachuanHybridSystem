package top.xlaw.fachuan.store

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import okhttp3.Call
import top.xlaw.fachuan.core.auth.AuthManager
import top.xlaw.fachuan.core.model.AgentSession
import top.xlaw.fachuan.core.model.AgentSpec
import top.xlaw.fachuan.core.model.AgentStreamEvent
import top.xlaw.fachuan.core.model.AttachmentReceipt
import top.xlaw.fachuan.core.model.BackendOption
import top.xlaw.fachuan.core.model.ChatRole
import top.xlaw.fachuan.core.model.ComposerDraft
import top.xlaw.fachuan.core.model.ContextUsage
import top.xlaw.fachuan.core.model.CopilotMessage
import top.xlaw.fachuan.core.model.DraftKey
import top.xlaw.fachuan.core.model.LawyerUser
import top.xlaw.fachuan.core.model.OutgoingAttachment
import top.xlaw.fachuan.core.model.PendingApproval
import top.xlaw.fachuan.core.model.PendingQuestion
import top.xlaw.fachuan.core.model.QuestionAnswerItem
import top.xlaw.fachuan.core.model.RegisterResponse
import top.xlaw.fachuan.core.model.SSEFrame
import top.xlaw.fachuan.core.model.ScopeOption
import top.xlaw.fachuan.core.model.SendMode
import top.xlaw.fachuan.core.model.SendSnapshot
import top.xlaw.fachuan.core.model.SessionScope
import top.xlaw.fachuan.core.model.SessionStats
import top.xlaw.fachuan.core.model.TokenPair
import top.xlaw.fachuan.core.net.ApiClient
import top.xlaw.fachuan.core.net.ApiError
import top.xlaw.fachuan.core.net.ErrorCopy
import top.xlaw.fachuan.core.security.AccountNamespace
import top.xlaw.fachuan.core.state.BootstrapSelection
import top.xlaw.fachuan.core.state.DraftBook
import top.xlaw.fachuan.core.state.DraftStorage
import top.xlaw.fachuan.core.state.PendingIndex
import top.xlaw.fachuan.core.state.RunPhase
import top.xlaw.fachuan.core.state.RunRegistry
import top.xlaw.fachuan.core.state.SessionRun
import top.xlaw.fachuan.core.stream.OutgoingBuilder
import top.xlaw.fachuan.core.stream.StreamAccumulator
import top.xlaw.fachuan.core.stream.Transcript
import top.xlaw.fachuan.core.stream.TranscriptReconciler
import top.xlaw.fachuan.data.cache.SessionCacheRepository
import top.xlaw.fachuan.debug.appDebugBridge
import top.xlaw.fachuan.ui.web.DownloadEnvelope
import java.util.UUID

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
    val errorMessage: String? = null,
    val statusNotice: String? = null,
    val contextUsage: ContextUsage? = null,
    val backends: List<BackendOption> = emptyList(),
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
)

/** Web 桥刷新结果（通过 SharedFlow 精确回传给对应 request id，成功和失败都不会挂死）。 */
data class WebRefreshResult(val id: String, val access: String?, val refresh: String?, val error: String?)

/**
 * Android 端唯一业务 Store（进程级单例；不继承 ViewModel，避免 Activity 重建触发 onCleared 误杀协程）。
 *
 * 职责：
 * - 会话列表/选择/新建/重命名/删除/历史分页 + Room3 字段级加密缓存兜底
 * - 发送四件套：validate → 冻结 SendSnapshot → DraftBook.stage → 懒惰建会话(同步更新 key) → 上传附件 → SSE → 逐栏 done
 * - 审批/提问/评分/中止(含取消 OkHttp Call + 只读对账)
 * - 草稿按 AccountNamespace 隔离，退登全链路清理
 */
class AppSessionStore(
    private val auth: AuthManager,
    private val api: ApiClient,
    private val draftStorage: DraftStorage,
    private val sessionCache: SessionCacheRepository? = null,
    private val pendingIndex: PendingIndex = PendingIndex(),
    private val runRegistry: RunRegistry = RunRegistry(maxConcurrent = 1),
    private val onAccountBound: ((String) -> Unit)? = null,
    private val onCleanupPlatformState: (() -> Unit)? = null,
) {
    private val storeScope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private val runLock = Any()

    private val _state = MutableStateFlow(BotUiState())
    val state: StateFlow<BotUiState> = _state.asStateFlow()

    private val _webRefreshEvents = MutableSharedFlow<WebRefreshResult>(extraBufferCapacity = 16)
    val webRefreshEvents: SharedFlow<WebRefreshResult> = _webRefreshEvents.asSharedFlow()

    private var draftBook: DraftBook? = null
    private var currentRun: SessionRun? = null

    @Volatile
    private var activeSseCall: Call? = null
    private var activeSendJob: Job? = null

    // ── 登录 / 注册 / 会话恢复 ───────────────────────────────────────────

    suspend fun restoreSession(): Boolean = try {
        val user = auth.restoreSession() ?: return false
        bindAccount(user)
        true
    } catch (_: ApiError.AccessVerificationRequired) {
        _state.update { it.copy(needsAccessVerification = true) }
        false
    }

    suspend fun login(username: String, password: String): String? = try {
        val user = auth.login(username, password)
        bindAccount(user)
        null
    } catch (e: ApiError.AccessVerificationRequired) {
        _state.update { it.copy(needsAccessVerification = true) }
        ErrorCopy.forLogin(e)
    } catch (e: ApiError) {
        ErrorCopy.forLogin(e)
    } catch (e: Exception) {
        ErrorCopy.forLogin(e)
    }

    suspend fun register(
        username: String,
        password: String,
        realName: String? = null,
        phone: String? = null,
    ): Result<RegisterResponse> = try {
        Result.success(auth.register(username, password, realName, phone))
    } catch (e: ApiError.AccessVerificationRequired) {
        _state.update { it.copy(needsAccessVerification = true) }
        Result.failure(IllegalStateException(ErrorCopy.forSession(e), e))
    } catch (e: ApiError) {
        Result.failure(IllegalStateException(ErrorCopy.forSession(e), e))
    } catch (e: Exception) {
        Result.failure(e)
    }

    fun requestAccessVerification() {
        _state.update { it.copy(needsAccessVerification = true) }
    }

    fun onAccessVerified() {
        _state.update {
            it.copy(
                needsAccessVerification = false,
                offline = false,
                errorMessage = if (it.errorMessage == ErrorCopy.ACCESS_VERIFICATION_REQUIRED) null else it.errorMessage,
            )
        }
    }

    fun dismissAccessVerificationPrompt() {
        _state.update { it.copy(needsAccessVerification = false) }
    }

    private fun bindAccount(user: LawyerUser) {
        val rawIdentity = user.id?.toString() ?: "u:${user.username}"
        val accountId = AccountNamespace.fromAccountId(rawIdentity).value
        draftBook = DraftBook(accountId, draftStorage)
        onAccountBound?.invoke(accountId)
        _state.update {
            it.copy(
                user = user,
                accountId = accountId,
                draft = draftBook?.current,
                scope = SessionScope.chat,
                loggedOutByAuth = false,
                needsAccessVerification = false,
                tokenVersion = it.tokenVersion + 1,
            )
        }
    }

    fun logout() {
        val accountToWipe = _state.value.accountId
        activeSseCall?.cancel()
        activeSseCall = null
        activeSendJob?.cancel()
        activeSendJob = null
        storeScope.launch {
            try {
                auth.logout()
            } finally {
                draftBook?.invalidate()
                draftBook = null
                if (!accountToWipe.isNullOrBlank()) {
                    withContext(Dispatchers.IO) {
                        runCatching { draftStorage.wipe(accountToWipe) }
                    }
                }
                withContext(Dispatchers.IO) {
                    runCatching { sessionCache?.clearAll() }
                }
                onCleanupPlatformState?.invoke()
                pendingIndex.clear()
                synchronized(runLock) {
                    runRegistry.clear()
                    currentRun = null
                }
                _state.value = BotUiState()
            }
        }
    }

    // ── 会话列表 / 选择 / CRUD / 缓存 ───────────────────────────────────

    fun refreshSessions() {
        storeScope.launch {
            _state.update { it.copy(loading = true) }
            // 冷启动先读加密缓存秒开（仅在当前列表为空时）
            if (_state.value.sessions.isEmpty() && sessionCache != null) {
                val cached = withContext(Dispatchers.IO) { runCatching { sessionCache.loadSessions() }.getOrNull() }
                if (!cached.isNullOrEmpty()) {
                    _state.update { s -> if (s.sessions.isEmpty()) s.copy(sessions = cached) else s }
                }
            }
            try {
                val sessions = withContext(Dispatchers.IO) { api.listSessions() }
                withContext(Dispatchers.IO) { runCatching { sessionCache?.saveSessions(sessions) } }
                _state.update {
                    it.copy(sessions = sessions, sessionsLoaded = true, loading = false, offline = false)
                }
                restoreBootstrapSelection(sessions)
            } catch (_: ApiError.Unauthorized) {
                _state.update { it.copy(loading = false, errorMessage = "登录已失效，请重新登录", loggedOutByAuth = true) }
            } catch (_: ApiError.AccessVerificationRequired) {
                _state.update {
                    it.copy(
                        loading = false,
                        sessionsLoaded = true,
                        needsAccessVerification = true,
                        errorMessage = ErrorCopy.ACCESS_VERIFICATION_REQUIRED,
                    )
                }
            } catch (_: Exception) {
                _state.update { it.copy(loading = false, sessionsLoaded = true, offline = true) }
            }
        }
    }

    /**
     * 冷启动恢复上次草稿/会话（对齐 Apple `AppModel.bootstrap`）：
     * 仅在用户还没动过编辑区（仍为空、无 currentSessionId、无消息）时做一次；
     * 决策纯函数在 [BootstrapSelection]（:core 单测覆盖）。
     */
    private fun restoreBootstrapSelection(sessions: List<AgentSession>) {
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
                _state.update {
                    it.copy(
                        currentSessionId = null,
                        scope = scope,
                        draft = book.current,
                    )
                }
            }

            BootstrapSelection.Choice.None -> Unit
        }
    }

    fun loadScopeOptions() {
        storeScope.launch {
            try {
                val options = withContext(Dispatchers.IO) { api.fetchScopeOptions() }
                _state.update { it.copy(scopeOptions = options) }
            } catch (_: Exception) {
            }
        }
    }

    fun selectSession(sessionId: String) {
        storeScope.launch {
            val session = _state.value.sessions.firstOrNull { it.sessionId == sessionId }
            val scope =
                SessionScope.fromOrigin(session?.origin, session?.caseId, session?.contractId, session?.scopeName)
                    ?: SessionScope.chat
            draftBook?.select(DraftKey.session(bookAccount(), sessionId, scope), scope)
            _state.update {
                val next = it.copy(
                    currentSessionId = sessionId,
                    scope = scope,
                    messages = emptyList(),
                    loadingHistory = true,
                    hasMoreHistory = false,
                    approvals = emptyList(),
                    questions = emptyList(),
                    errorMessage = null,
                    draft = draftBook?.current,
                    pendingTab = "bot",
                )
                appDebugBridge.preserveDebugMocks(it, next)
            }
            loadHistory(sessionId)
        }
    }

    private fun loadHistory(sessionId: String) {
        storeScope.launch {
            if (sessionCache != null) {
                val cachedRows = withContext(Dispatchers.IO) {
                    runCatching { sessionCache.loadHistory(sessionId) }.getOrNull()
                }
                if (!cachedRows.isNullOrEmpty() && _state.value.currentSessionId == sessionId) {
                    // 有缓存先秒开（仍保持 loadingHistory，避免空态闪现），同时后台拉权威页。
                    _state.update {
                        if (it.currentSessionId == sessionId) {
                            appDebugBridge.preserveDebugMocks(
                                it,
                                it.copy(messages = Transcript.historyToMessages(cachedRows)),
                            )
                        } else {
                            it
                        }
                    }
                }
            }
            try {
                val rows = withContext(Dispatchers.IO) { api.fetchHistory(sessionId, limit = HISTORY_PAGE_SIZE) }
                withContext(Dispatchers.IO) { runCatching { sessionCache?.saveHistory(sessionId, rows) } }
                if (_state.value.currentSessionId == sessionId) {
                    val messages = Transcript.historyToMessages(rows)
                    _state.update {
                        if (it.currentSessionId != sessionId) {
                            it
                        } else {
                            appDebugBridge.preserveDebugMocks(
                                it,
                                it.copy(
                                    messages = messages,
                                    loadingHistory = false,
                                    hasMoreHistory = rows.size >= HISTORY_PAGE_SIZE,
                                    offline = false,
                                ),
                            )
                        }
                    }
                    refreshPending()
                    refreshStats()
                }
            } catch (_: ApiError.Unauthorized) {
                _state.update {
                    it.copy(
                        loadingHistory = false,
                        errorMessage = "登录已失效，请重新登录",
                        loggedOutByAuth = true,
                    )
                }
            } catch (_: ApiError.AccessVerificationRequired) {
                _state.update {
                    it.copy(
                        loadingHistory = false,
                        needsAccessVerification = true,
                        errorMessage = ErrorCopy.ACCESS_VERIFICATION_REQUIRED,
                    )
                }
            } catch (_: Exception) {
                _state.update {
                    if (it.currentSessionId != sessionId) {
                        it
                    } else {
                        it.copy(loadingHistory = false, offline = true)
                    }
                }
            }
        }
    }

    fun loadMoreHistory() {
        val current = _state.value
        val sessionId = current.currentSessionId ?: return
        if (!current.hasMoreHistory || current.loadingMoreHistory) return
        val oldestServerId = current.messages.firstOrNull { it.serverId != null }?.serverId ?: return
        storeScope.launch {
            _state.update { it.copy(loadingMoreHistory = true) }
            try {
                val olderRows = withContext(Dispatchers.IO) {
                    api.fetchHistory(sessionId, limit = HISTORY_PAGE_SIZE, beforeId = oldestServerId)
                }
                withContext(Dispatchers.IO) { runCatching { sessionCache?.saveHistory(sessionId, olderRows) } }
                val olderMessages = Transcript.historyToMessages(olderRows)
                _state.update { s ->
                    if (s.currentSessionId != sessionId) return@update s.copy(loadingMoreHistory = false)
                    val existingIds = s.messages.map { it.id }.toSet()
                    val prepended = olderMessages.filterNot { it.id in existingIds }
                    s.copy(
                        messages = prepended + s.messages,
                        hasMoreHistory = olderRows.size >= HISTORY_PAGE_SIZE,
                        loadingMoreHistory = false,
                    )
                }
            } catch (_: Exception) {
                _state.update { it.copy(loadingMoreHistory = false) }
            }
        }
    }

    fun newLocalDraft(scope: SessionScope = SessionScope.chat) {
        val book = draftBook ?: return
        val key = DraftKey.local(bookAccount(), scope, UUID.randomUUID().toString())
        book.select(key, scope)
        _state.update {
            it.copy(
                currentSessionId = null,
                scope = scope,
                messages = emptyList(),
                loadingHistory = false,
                hasMoreHistory = false,
                approvals = emptyList(),
                questions = emptyList(),
                contextUsage = null,
                errorMessage = null,
                draft = book.current,
                pendingTab = "bot",
            )
        }
    }

    fun renameSession(sessionId: String, title: String) {
        val cleaned = title.trim()
        if (cleaned.isEmpty()) return
        storeScope.launch {
            try {
                val updated = withContext(Dispatchers.IO) { api.renameSession(sessionId, cleaned) }
                _state.update { s ->
                    s.copy(sessions = s.sessions.map { if (it.sessionId == sessionId) updated else it })
                }
            } catch (e: Exception) {
                _state.update { it.copy(errorMessage = friendlyError(e)) }
            }
        }
    }

    fun deleteSession(sessionId: String) {
        storeScope.launch {
            try {
                withContext(Dispatchers.IO) { api.deleteSession(sessionId) }
                draftBook?.discardSession(sessionId)
                _state.update { s ->
                    val next = s.sessions.filterNot { it.sessionId == sessionId }
                    s.copy(
                        sessions = next,
                        currentSessionId = if (s.currentSessionId == sessionId) null else s.currentSessionId,
                        messages = if (s.currentSessionId == sessionId) emptyList() else s.messages,
                        draft = draftBook?.current,
                    )
                }
            } catch (e: Exception) {
                _state.update { it.copy(errorMessage = friendlyError(e)) }
            }
        }
    }

    // ── 输入与发送 ─────────────────────────────────────────────────────

    fun editDraft(transform: (ComposerDraft) -> ComposerDraft) {
        val book = draftBook ?: return
        val owner = book.owner
        if (book.edit(owner, transform)) {
            _state.update { it.copy(draft = book.current) }
        }
    }

    fun attachFile(attachment: OutgoingAttachment) {
        val book = draftBook ?: return
        if (book.attach(book.owner, attachment)) {
            _state.update { it.copy(draft = book.current) }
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
        if (state.streaming) return false
        val scope = state.scope
        val draft = book.current
        try {
            OutgoingBuilder.validate(draft, SendMode.Message, scope)
        } catch (e: IllegalArgumentException) {
            _state.update { it.copy(errorMessage = e.message ?: "请输入消息") }
            return false
        } catch (e: OutgoingBuilder.ValidationException) {
            _state.update { it.copy(errorMessage = e.message) }
            return false
        }

        val agents: List<AgentSpec> = state.selectedAgents()
        val snapshot = OutgoingBuilder.snapshot(draft, scope, agents, SendMode.Message)
        val bubbleId = UUID.randomUUID().toString()
        val userBubble = Transcript.userBubble(UUID.randomUUID().toString(), OutgoingBuilder.base(snapshot))
        val assistantBubble = CopilotMessage(
            id = bubbleId,
            role = ChatRole.Assistant,
            streaming = true,
            agentKind = agents.firstOrNull()?.kind ?: state.selectedBackend ?: "pi",
        )

        book.stage(snapshot)
        val run = SessionRun(
            id = UUID.randomUUID().toString(),
            agents = agents.ifEmpty { listOf(AgentSpec(state.selectedBackend ?: "pi")) },
            multi = agents.size > 1,
        )
        run.phase = RunPhase.Creating
        val lane = if (run.multi) run.agents.first().kind else ""
        run.bubbles[lane] = bubbleId
        synchronized(runLock) {
            currentRun = run
        }

        _state.update {
            it.copy(
                messages = it.messages + userBubble + assistantBubble,
                streaming = true,
                errorMessage = null,
                draft = book.current,
            )
        }
        activeSendJob = storeScope.launch { executeSend(book, snapshot, run, bubbleId) }
        return true
    }

    private suspend fun executeSend(
        book: DraftBook,
        initialSnapshot: SendSnapshot,
        run: SessionRun,
        bubbleId: String,
    ) {
        var activeSnapshot = initialSnapshot
        var activeSessionId: String? = _state.value.currentSessionId
        try {
            val sessionId = if (activeSessionId != null) {
                activeSessionId
            } else {
                val (createdId, boundSnapshot) = createSessionForDraft(book, initialSnapshot)
                activeSnapshot = boundSnapshot
                activeSessionId = createdId
                createdId
            }
            synchronized(runLock) {
                runRegistry.begin(sessionId, run)
                run.phase = RunPhase.Uploading
            }

            val receipts = HashMap<String, AttachmentReceipt>()
            for (file in activeSnapshot.draft.attachments) {
                val data = file.data ?: throw IllegalStateException("附件需重新选择：${file.filename}")
                val receipt = withContext(Dispatchers.IO) {
                    api.uploadAttachment(sessionId, file.filename, file.mime, data)
                }
                receipts[file.id] = receipt
            }

            synchronized(runLock) { run.phase = RunPhase.Submitting }
            val body = OutgoingBuilder.message(activeSnapshot, receipts)
            val agents = activeSnapshot.agents
            val idempotencyKey = activeSnapshot.idempotencyKey

            appDebugBridge.onSseStart(runId = bubbleId, sessionId = sessionId)
            var sseStatus = "eof"
            try {
                withContext(Dispatchers.IO) {
                    api.sendMessage(
                        sessionId = sessionId,
                        message = body,
                        agents = agents,
                        idempotencyKey = idempotencyKey,
                        onFrame = { frame ->
                            appDebugBridge.onSseEvent(runId = bubbleId, eventType = frame.event.type)
                            onSseFrame(sessionId, run, bubbleId, frame)
                        },
                        onCall = { call -> activeSseCall = call },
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
            } catch (e: Exception) {
                sseStatus = e::class.simpleName?.lowercase() ?: "error"
                throw e
            } finally {
                appDebugBridge.onSseEnd(runId = bubbleId, status = sseStatus)
            }
            // 流正常 EOF 不是证明：只有 accept 过的 done 才算确认
            finalizeRun(book, activeSnapshot, run, sessionId)
        } catch (_: ApiError.Cancelled) {
            book.hold(activeSnapshot.id)
            markStreamingStopped(run, bubbleId)
            activeSessionId?.let { reconcile(it, run.lastEventId) }
        } catch (_: ApiError.Unauthorized) {
            book.hold(activeSnapshot.id)
            markStreamingFailed(run, bubbleId, "登录已失效，请重新登录")
            _state.update { it.copy(loggedOutByAuth = true) }
        } catch (_: ApiError.AccessVerificationRequired) {
            book.hold(activeSnapshot.id)
            markStreamingFailed(run, bubbleId, ErrorCopy.ACCESS_VERIFICATION_REQUIRED)
            _state.update { it.copy(needsAccessVerification = true) }
        } catch (e: ApiError) {
            book.hold(activeSnapshot.id)
            markStreamingFailed(run, bubbleId, friendlyError(e))
            activeSessionId?.let { reconcile(it, run.lastEventId) }
        } catch (e: Exception) {
            book.hold(activeSnapshot.id)
            markStreamingFailed(run, bubbleId, e.message ?: "发送失败")
        } finally {
            activeSseCall = null
            activeSendJob = null
            synchronized(runLock) {
                if (activeSessionId != null) runRegistry.release(activeSessionId, run)
                if (currentRun === run) currentRun = null
            }
            _state.update { it.copy(streaming = false) }
        }
    }

    private suspend fun createSessionForDraft(book: DraftBook, snapshot: SendSnapshot): Pair<String, SendSnapshot> {
        val session = try {
            withContext(Dispatchers.IO) {
                api.createSession(
                    title = snapshot.text.take(30),
                    agentKind = snapshot.agents.firstOrNull()?.kind ?: "pi",
                    scope = snapshot.scope,
                )
            }
        } catch (e: ApiError) {
            // 建会话响应丢失不自动认领、不自动重发：creationUnknown → 刷新列表让用户核对
            synchronized(runLock) { runRegistry.clear() }
            refreshSessions()
            throw e
        }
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
        _state.update { s ->
            s.copy(
                sessions = listOf(session) + s.sessions.filterNot { it.sessionId == session.sessionId },
                currentSessionId = session.sessionId,
                draft = book.current,
            )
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
        val lastEventId: Long
        synchronized(runLock) {
            if (!run.accept(event, cursor, replay = false)) return
            if (event.type == "approval_request") {
                val id = event.approvalId
                if (id != null && pendingIndex.isHandled(sessionId, "approval", id)) return
            }
            if (event.type == "question_request") {
                val id = event.questionId
                if (id != null && pendingIndex.isHandled(sessionId, "question", id)) return
            }
            val lane = if (run.multi) event.agent.orEmpty() else ""
            if (event.type == "error") {
                run.recordError(event.code, StreamAccumulator.retryAfterSeconds(event))
                run.failed.add(lane)
            }
            if (event.type == "done") {
                run.closed.add(lane)
                val reason = event.finishReason ?: "ok"
                val mid = event.messageId
                if (mid != null && (reason == "ok" || reason == "degraded") && !run.failed.contains(lane)) {
                    run.confirmed[lane] = mid
                    run.phase = if (reason == "degraded") RunPhase.Degraded else RunPhase.Completed
                } else {
                    run.failed.add(lane)
                    run.phase = if (reason == "error") RunPhase.Failed else run.phase
                }
            }
            lastEventId = run.lastEventId
        }

        // 在 _state.update 原子块内做纯函数归并，绝不覆盖主线程并发的审批/提问变更
        _state.update { state ->
            val applied = StreamAccumulator.applyBound(
                event = event,
                bubbleId = bubbleId,
                messages = state.messages,
                approvals = state.approvals,
                questions = state.questions,
            )
            val newUsage = if (event.type == "done" &&
                (event.contextUsedTokens != null || event.contextTotalTokens != null)
            ) {
                ContextUsage(
                    used = event.contextUsedTokens ?: state.contextUsage?.used,
                    total = event.contextTotalTokens ?: state.contextUsage?.total,
                )
            } else {
                state.contextUsage
            }
            state.copy(
                messages = applied.messages,
                approvals = applied.approvals,
                questions = applied.questions,
                lastEventId = lastEventId,
                contextUsage = newUsage,
                errorMessage = if (event.type ==
                    "error"
                ) {
                    errorText(event) ?: state.errorMessage
                } else {
                    state.errorMessage
                },
            )
        }
    }

    private fun finalizeRun(book: DraftBook, snapshot: SendSnapshot, run: SessionRun, sessionId: String) {
        val confirmed: Boolean
        val needsSync: Boolean
        synchronized(runLock) {
            confirmed = run.confirmed.isNotEmpty() && run.failed.isEmpty()
            needsSync = !confirmed && run.failed.isEmpty() &&
                (run.phase == RunPhase.Streaming || run.phase == RunPhase.Submitting)
            if (run.failed.isNotEmpty()) run.phase = RunPhase.Failed
            if (needsSync) run.phase = RunPhase.NeedsSync
        }
        if (confirmed) {
            book.finish(snapshot, confirmed = true)
            _state.update { s ->
                s.copy(
                    streaming = false,
                    messages = s.messages.map { msg ->
                        if (msg.id == run.bubbles.values.firstOrNull() && msg.finishReason == null) {
                            msg.copy(streaming = false)
                        } else {
                            msg
                        }
                    },
                )
            }
        } else {
            book.hold(snapshot.id)
            _state.update { s ->
                s.copy(
                    streaming = false,
                    errorMessage = if (needsSync) "本轮未确认完成，正在核对结果" else s.errorMessage,
                    messages = s.messages.map { msg ->
                        if (msg.id == run.bubbles.values.firstOrNull() && msg.streaming) {
                            msg.copy(streaming = false)
                        } else {
                            msg
                        }
                    },
                )
            }
            reconcile(sessionId, run.lastEventId)
        }
        refreshSessions()
    }

    private fun markStreamingStopped(run: SessionRun, bubbleId: String) {
        synchronized(runLock) { run.phase = RunPhase.Cancelled }
        _state.update { s ->
            s.copy(
                streaming = false,
                messages = s.messages.map { msg ->
                    if (msg.id == bubbleId) msg.copy(streaming = false) else msg
                },
            )
        }
    }

    private fun markStreamingFailed(run: SessionRun, bubbleId: String, message: String) {
        synchronized(runLock) { run.phase = RunPhase.Failed }
        _state.update { s ->
            s.copy(
                streaming = false,
                errorMessage = message,
                messages = s.messages.map { msg ->
                    if (msg.id == bubbleId) msg.copy(streaming = false, failed = true) else msg
                },
            )
        }
    }

    // ── 停止与只读对账（CONTRACT §3 不变量 8） ────────────────────────────

    fun stop() {
        val sessionId = _state.value.currentSessionId ?: return
        val run = synchronized(runLock) { runRegistry.get(sessionId) ?: currentRun } ?: return
        synchronized(runLock) { run.phase = RunPhase.Stopping }
        storeScope.launch {
            try {
                withContext(Dispatchers.IO) { api.abort(sessionId) }
                synchronized(runLock) { run.phase = RunPhase.Reconciling }
            } catch (e: ApiError.Http) {
                synchronized(runLock) {
                    run.phase = if (e.status == 409) RunPhase.Reconciling else RunPhase.StopUnknown
                }
            } catch (_: Exception) {
                synchronized(runLock) { run.phase = RunPhase.StopUnknown }
            } finally {
                activeSseCall?.cancel()
                reconcile(sessionId, run.lastEventId)
            }
        }
    }

    /** 只读对账：replay 控制帧 + 历史拉取 + 待办补拉 + 上下文水位。 */
    fun reconcile(sessionId: String, lastEventId: Long = _state.value.lastEventId) {
        storeScope.launch {
            try {
                withContext(Dispatchers.IO) {
                    runCatching { api.replayEvents(sessionId, lastEventId) }
                }
                val rows = withContext(Dispatchers.IO) { api.fetchHistory(sessionId, limit = HISTORY_PAGE_SIZE) }
                withContext(Dispatchers.IO) { runCatching { sessionCache?.saveHistory(sessionId, rows) } }
                if (_state.value.currentSessionId == sessionId) {
                    _state.update {
                        it.copy(
                            messages = TranscriptReconciler.merge(it.messages, rows),
                            hasMoreHistory = rows.size >= HISTORY_PAGE_SIZE,
                        )
                    }
                    refreshPending()
                    refreshStats()
                }
            } catch (_: Exception) {
            }
        }
    }

    // ── 审批 / 提问 / 评分 / 待办补拉 ───────────────────────────────────

    fun decideApproval(approvalId: String, approved: Boolean, reason: String = "") {
        val sessionId = _state.value.currentSessionId
        storeScope.launch {
            try {
                withContext(Dispatchers.IO) { api.decideApproval(approvalId, approved, reason) }
                synchronized(runLock) { pendingIndex.markHandled(sessionId, "approval", approvalId) }
                _state.update { s -> s.copy(approvals = s.approvals.filterNot { it.approvalId == approvalId }) }
            } catch (e: Exception) {
                _state.update { it.copy(errorMessage = friendlyError(e)) }
            }
        }
    }

    fun answerQuestion(questionId: String, answers: List<QuestionAnswerItem>, skipped: Boolean = false) {
        val sessionId = _state.value.currentSessionId
        storeScope.launch {
            try {
                withContext(Dispatchers.IO) { api.answerQuestion(questionId, answers, skipped) }
                synchronized(runLock) { pendingIndex.markHandled(sessionId, "question", questionId) }
                _state.update { s -> s.copy(questions = s.questions.filterNot { it.questionId == questionId }) }
            } catch (e: Exception) {
                _state.update { it.copy(errorMessage = friendlyError(e)) }
            }
        }
    }

    fun rateMessage(messageId: Int, rating: String) {
        storeScope.launch {
            try {
                withContext(Dispatchers.IO) { api.rateMessage(messageId, rating) }
                val storedRating = rating.takeIf { it == "up" || it == "down" }
                _state.update { s ->
                    s.copy(
                        messages = s.messages.map {
                            if (it.serverId ==
                                messageId
                            ) {
                                it.copy(rating = storedRating)
                            } else {
                                it
                            }
                        },
                    )
                }
            } catch (_: Exception) {
            }
        }
    }

    fun refreshPending() {
        val sessionId = _state.value.currentSessionId ?: return
        storeScope.launch {
            try {
                val (approvals, questions) = withContext(Dispatchers.IO) {
                    api.pendingApprovals() to api.pendingQuestions()
                }
                val freshApprovals = approvals
                    .filter { it.sessionId.isNullOrEmpty() || it.sessionId == sessionId }
                    .filterNot {
                        synchronized(runLock) { pendingIndex.isHandled(sessionId, "approval", it.approvalId) }
                    }
                val freshQuestions = questions
                    .filter { it.sessionId.isEmpty() || it.sessionId == sessionId }
                    .filterNot {
                        synchronized(runLock) { pendingIndex.isHandled(sessionId, "question", it.questionId) }
                    }
                _state.update { s ->
                    val existingA = s.approvals.map { it.approvalId }.toSet()
                    val existingQ = s.questions.map { it.questionId }.toSet()
                    s.copy(
                        approvals = s.approvals + freshApprovals.filterNot { it.approvalId in existingA },
                        questions = s.questions + freshQuestions.filterNot { it.questionId in existingQ },
                    )
                }
            } catch (_: Exception) {
            }
        }
    }

    // ── 后端/模型/思考档位 ──────────────────────────────────────────────

    fun loadBackends() {
        storeScope.launch {
            try {
                val backends = withContext(Dispatchers.IO) { api.fetchBackends() }
                val selected = _state.value.selectedBackend ?: backends.firstOrNull { it.available }?.kind
                _state.update {
                    it.copy(
                        backends = backends,
                        selectedBackend = selected,
                        selectedModel =
                        it.selectedModel ?: backends.firstOrNull { b -> b.kind == selected }?.defaultModel,
                    )
                }
            } catch (_: Exception) {
            }
        }
    }

    fun selectBackend(kind: String) {
        val backend = _state.value.backends.firstOrNull { it.kind == kind }
        _state.update {
            it.copy(
                selectedBackend = kind,
                selectedModel = backend?.defaultModel,
                selectedThinkingLevel = if (backend?.thinkingLevels?.contains("") == true) {
                    ""
                } else {
                    it.selectedThinkingLevel
                },
            )
        }
    }

    fun selectModel(model: String?) = _state.update { it.copy(selectedModel = model) }
    fun selectThinkingLevel(level: String) = _state.update { it.copy(selectedThinkingLevel = level) }

    // ── Web 桥与导航回调（REVIEW §5） ──────────────────────────────────

    fun currentAccessToken(): String? = auth.currentTokens()?.access
    fun currentRefreshToken(): String? = auth.currentTokens()?.refresh

    fun onWebTokenUpdate(access: String, refresh: String) {
        if (access.isBlank() || refresh.isBlank()) return
        if (access.length > MAX_TOKEN_LEN || refresh.length > MAX_TOKEN_LEN) return
        if (access.count { it == '.' } != 2) return
        storeScope.launch {
            val current = auth.currentTokens()
            if (current != null && current.access == access && current.refresh == refresh) return@launch
            auth.save(TokenPair(access, refresh))
            _state.update { it.copy(tokenVersion = it.tokenVersion + 1) }
        }
    }

    fun onWebLogout() {
        logout()
        _state.update { it.copy(loggedOutByAuth = true) }
    }

    fun onWebRefreshRequest(id: String) {
        storeScope.launch {
            try {
                val pair = auth.refreshTokens()
                _state.update { it.copy(tokenVersion = it.tokenVersion + 1) }
                _webRefreshEvents.tryEmit(WebRefreshResult(id, pair.access, pair.refresh, null))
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
        _state.update { it.copy(statusNotice = message) }
    }

    fun consumeNotice(): String? {
        val msg = _state.value.statusNotice
        if (msg != null) _state.update { it.copy(statusNotice = null) }
        return msg
    }

    fun clearError() {
        _state.update { it.copy(errorMessage = null) }
    }

    fun compactContext() {
        val current = _state.value
        val sessionId = current.currentSessionId ?: return
        if (current.isCompacting || current.streaming) return
        _state.update { it.copy(isCompacting = true) }
        storeScope.launch {
            try {
                val receipt = withContext(Dispatchers.IO) { api.compact(sessionId) }
                if (receipt.compacted) {
                    _state.update {
                        it.copy(
                            contextUsage = ContextUsage(
                                used = receipt.contextUsedTokens ?: it.contextUsage?.used,
                                total = receipt.contextTotalTokens ?: it.contextUsage?.total,
                            ),
                        )
                    }
                } else {
                    showNotice("会话还没有对话历史，无需压缩")
                }
            } catch (e: Exception) {
                _state.update { it.copy(errorMessage = ErrorCopy.compactError(e)) }
            } finally {
                _state.update { it.copy(isCompacting = false) }
            }
        }
    }

    fun refreshStats() {
        val sessionId = _state.value.currentSessionId ?: return
        storeScope.launch {
            try {
                val stats: SessionStats = withContext(Dispatchers.IO) { api.sessionStats(sessionId) }
                _state.update {
                    it.copy(
                        contextUsage = ContextUsage(
                            used = stats.contextUsedTokens ?: it.contextUsage?.used,
                            total = stats.contextTotalTokens ?: it.contextUsage?.total,
                        ),
                    )
                }
            } catch (_: Exception) {
            }
        }
    }

    /** 仅限同模块 `src/debug/` 调试工具与单测使用：注入/清理本地界面状态。 */
    internal fun debugUpdateState(transform: (BotUiState) -> BotUiState) {
        _state.update(transform)
    }

    /** 仅限同模块 `src/debug/` 调试工具使用：按需清理 Room 缓存与当前账号草稿。 */
    internal suspend fun debugClearCaches(clearRoom: Boolean, clearDrafts: Boolean) {
        if (clearRoom) {
            runCatching { withContext(Dispatchers.IO) { sessionCache?.clearAll() } }
        }
        if (clearDrafts) {
            val account = bookAccount()
            runCatching { withContext(Dispatchers.IO) { draftStorage.wipe(account) } }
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
        val kind = selectedBackend ?: return emptyList()
        return listOf(
            AgentSpec(
                kind = kind,
                model = selectedModel?.takeIf { it.isNotEmpty() },
                thinkingLevel = selectedThinkingLevel.takeIf { it.isNotEmpty() },
            ),
        )
    }

    private fun bookAccount(): String = _state.value.accountId ?: AccountNamespace.fromAccountId("anon").value

    private fun errorText(event: AgentStreamEvent): String? = ErrorCopy.streamErrorText(event)

    private fun friendlyError(e: Throwable): String = ErrorCopy.forSession(e)

    companion object {
        private const val HISTORY_PAGE_SIZE = 200
        private const val MAX_TOKEN_LEN = 8192

        // 仅用于 Debug 触发 JwtExpiry.isExpired()：header={"alg":"HS256"}, payload={"exp":1}；占位串非真实凭证
        private const val DEBUG_EXPIRED_JWT = "eyJhbGciOiJIUzI1NiJ9.eyJleHAiOjF9.debug" // pragma: allowlist secret
    }
}
