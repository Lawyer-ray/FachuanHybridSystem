package top.xlaw.fachuan.store

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import top.xlaw.fachuan.core.auth.AuthManager
import top.xlaw.fachuan.core.model.AgentHistoryMessage
import top.xlaw.fachuan.core.model.AgentSession
import top.xlaw.fachuan.core.model.AgentSpec
import top.xlaw.fachuan.core.model.AgentStreamEvent
import top.xlaw.fachuan.core.model.BackendOption
import top.xlaw.fachuan.core.model.ChatRole
import top.xlaw.fachuan.core.model.ComposerDraft
import top.xlaw.fachuan.core.model.ContextUsage
import top.xlaw.fachuan.core.model.CopilotMessage
import top.xlaw.fachuan.core.model.DraftAttachment
import top.xlaw.fachuan.core.model.DraftKey
import top.xlaw.fachuan.core.model.OutgoingAttachment
import top.xlaw.fachuan.core.model.PendingApproval
import top.xlaw.fachuan.core.model.PendingQuestion
import top.xlaw.fachuan.core.model.QuestionAnswerItem
import top.xlaw.fachuan.core.model.SSEFrame
import top.xlaw.fachuan.core.model.SendMode
import top.xlaw.fachuan.core.model.SessionScope
import top.xlaw.fachuan.core.model.SessionStats
import top.xlaw.fachuan.core.model.TokenPair
import top.xlaw.fachuan.core.net.ApiClient
import top.xlaw.fachuan.core.net.ApiError
import top.xlaw.fachuan.core.state.DraftBook
import top.xlaw.fachuan.core.state.DraftStorage
import top.xlaw.fachuan.core.state.PendingIndex
import top.xlaw.fachuan.core.state.RunPhase
import top.xlaw.fachuan.core.state.RunRegistry
import top.xlaw.fachuan.core.state.SessionRun
import top.xlaw.fachuan.core.stream.OutgoingBuilder
import top.xlaw.fachuan.core.stream.StreamAccumulator
import top.xlaw.fachuan.core.stream.Transcript
import java.util.UUID

/** 界面状态（单一不可变快照；ViewModel 暴露 StateFlow）。 */
data class BotUiState(
    val user: top.xlaw.fachuan.core.model.LawyerUser? = null,
    val sessions: List<AgentSession> = emptyList(),
    val currentSessionId: String? = null,
    val messages: List<CopilotMessage> = emptyList(),
    val approvals: List<PendingApproval> = emptyList(),
    val questions: List<PendingQuestion> = emptyList(),
    val streaming: Boolean = false,
    val errorMessage: String? = null,
    val contextUsage: ContextUsage? = null,
    val backends: List<BackendOption> = emptyList(),
    val selectedBackend: String? = null,
    val selectedModel: String? = null,
    val selectedThinkingLevel: String = "",
    val scope: SessionScope = SessionScope.chat,
    val draft: ComposerDraft? = null,
    val lastEventId: Long = 0,
    val loading: Boolean = false,
    val offline: Boolean = false,
    val webRefreshResult: WebRefreshResult? = null,
    val lastDownloadName: String? = null,
    val pendingExternalUrl: String? = null,
)

/** Web 桥刷新结果（由 Shell 的 LaunchedEffect 消费后回填 `__fachuanNativeRefreshResolve`）。 */
data class WebRefreshResult(val id: String, val access: String?, val refresh: String?, val error: String?)

/**
 * Android 端唯一业务 Store（对齐 Apple `CopilotStore` 的核心子集，lanes §5）。
 *
 * 职责：
 * - 会话列表/选择/新建/重命名/删除/历史分页
 * - 发送四件套：validate → 冻结 SendSnapshot → DraftBook.stage → 懒惰建会话 → 上传附件 → SSE → 逐栏 done
 * - 审批/提问/评分/中止/对账
 * - 草稿按账号命名空间隔离（Keystore 加密文件）
 */
class AppSessionStore(
    private val auth: AuthManager,
    private val api: ApiClient,
    private val draftStorage: DraftStorage,
    private val pendingIndex: PendingIndex = PendingIndex(),
    private val runRegistry: RunRegistry = RunRegistry(maxConcurrent = 1),
) : ViewModel() {

    private val _state = MutableStateFlow(BotUiState())
    val state: StateFlow<BotUiState> = _state.asStateFlow()

    private var draftBook: DraftBook? = null
    private var currentRun: SessionRun? = null

    // ── 登录 / 会话恢复 ─────────────────────────────────────────────────

    suspend fun restoreSession(): Boolean {
        val user = auth.restoreSession()
        if (user == null) return false
        bindAccount(user)
        return true
    }

    suspend fun login(username: String, password: String): String? = try {
        val user = auth.login(username, password)
        bindAccount(user)
        null
    } catch (e: ApiError) {
        friendlyError(e)
    } catch (e: Exception) {
        friendlyError(e)
    }

    private fun bindAccount(user: top.xlaw.fachuan.core.model.LawyerUser) {
        val accountId = "acct-${user.id ?: 0}"
        draftBook = DraftBook(accountId, draftStorage)
        _state.update {
            it.copy(user = user, draft = draftBook?.current, scope = SessionScope.chat)
        }
    }

    fun logout() {
        viewModelScope.launch {
            try {
                auth.logout()
            } finally {
                draftBook?.invalidate()
                draftBook = null
                pendingIndex.clear()
                runRegistry.clear()
                currentRun = null
                _state.value = BotUiState()
            }
        }
    }

    // ── 会话列表 / 选择 / CRUD ─────────────────────────────────────────

    fun refreshSessions() {
        viewModelScope.launch {
            _state.update { it.copy(loading = true) }
            try {
                val sessions = withContext(Dispatchers.IO) { api.listSessions() }
                _state.update { it.copy(sessions = sessions, loading = false, offline = false) }
            } catch (e: Exception) {
                _state.update { it.copy(loading = false, offline = true, errorMessage = null) }
            }
        }
    }

    fun selectSession(sessionId: String) {
        viewModelScope.launch {
            val session = _state.value.sessions.firstOrNull { it.sessionId == sessionId }
            val scope =
                SessionScope.fromOrigin(session?.origin, session?.caseId, session?.contractId, session?.scopeName)
                    ?: SessionScope.chat
            draftBook?.select(DraftKey.session(draftBookAccount(), sessionId, scope), scope)
            _state.update {
                it.copy(
                    currentSessionId = sessionId,
                    scope = scope,
                    messages = emptyList(),
                    approvals = emptyList(),
                    questions = emptyList(),
                    errorMessage = null,
                    draft = draftBook?.current,
                )
            }
            loadHistory(sessionId)
        }
    }

    private fun loadHistory(sessionId: String) {
        viewModelScope.launch {
            try {
                val rows = withContext(Dispatchers.IO) { api.fetchHistory(sessionId) }
                val messages = Transcript.historyToMessages(rows)
                _state.update { it.copy(messages = messages) }
                refreshPending()
            } catch (_: ApiError.Unauthorized) {
                _state.update { it.copy(errorMessage = "登录已失效，请重新登录") }
            } catch (_: Exception) {
                _state.update { it.copy(errorMessage = null) }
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
                approvals = emptyList(),
                questions = emptyList(),
                errorMessage = null,
                draft = book.current,
            )
        }
    }

    fun renameSession(sessionId: String, title: String) {
        viewModelScope.launch {
            try {
                val updated = withContext(Dispatchers.IO) { api.renameSession(sessionId, title) }
                _state.update { s ->
                    s.copy(sessions = s.sessions.map { if (it.sessionId == sessionId) updated else it })
                }
            } catch (e: Exception) {
                _state.update { it.copy(errorMessage = friendlyError(e)) }
            }
        }
    }

    fun deleteSession(sessionId: String) {
        viewModelScope.launch {
            try {
                withContext(Dispatchers.IO) { api.deleteSession(sessionId) }
                draftBook?.discardSession(sessionId)
                _state.update { s ->
                    val next = s.sessions.filterNot { it.sessionId == sessionId }
                    s.copy(
                        sessions = next,
                        currentSessionId = if (s.currentSessionId == sessionId) null else s.currentSessionId,
                        messages = if (s.currentSessionId == sessionId) emptyList() else s.messages,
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

    fun send() {
        val book = draftBook ?: return
        val state = _state.value
        if (state.streaming) return
        val scope = state.scope
        val draft = book.current
        try {
            OutgoingBuilder.validate(draft, SendMode.Message, scope)
        } catch (e: IllegalArgumentException) {
            _state.update { it.copy(errorMessage = e.message ?: "请输入消息") }
            return
        } catch (e: OutgoingBuilder.ValidationException) {
            _state.update { it.copy(errorMessage = e.message) }
            return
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
        currentRun = run

        _state.update {
            it.copy(
                messages = it.messages + userBubble + assistantBubble,
                streaming = true,
                errorMessage = null,
                draft = book.current,
            )
        }
        // 发送后编辑区已经是 new 空稿
        viewModelScope.launch { executeSend(book, snapshot, run, bubbleId) }
    }

    private suspend fun executeSend(
        book: DraftBook,
        snapshot: top.xlaw.fachuan.core.model.SendSnapshot,
        run: SessionRun,
        bubbleId: String,
    ) {
        val state = _state.value
        try {
            val sessionId = state.currentSessionId ?: createSessionForDraft(book, snapshot)
            runRegistry.begin(sessionId, run)
            run.phase = RunPhase.Uploading

            val receipts = HashMap<String, top.xlaw.fachuan.core.model.AttachmentReceipt>()
            for (file in snapshot.draft.attachments) {
                val data = file.data ?: throw IllegalStateException("附件需重新选择：${file.filename}")
                val receipt = withContext(Dispatchers.IO) {
                    api.uploadAttachment(sessionId, file.filename, file.mime, data)
                }
                receipts[file.id] = receipt
            }

            run.phase = RunPhase.Submitting
            val body = OutgoingBuilder.message(snapshot, receipts)
            val agents = snapshot.agents
            val idempotencyKey = snapshot.idempotencyKey
            val updated = _state.value.copy(currentSessionId = sessionId)
            _state.update { it }

            withContext(Dispatchers.IO) {
                api.sendMessage(
                    sessionId = sessionId,
                    message = body,
                    agents = agents,
                    idempotencyKey = idempotencyKey,
                    onFrame = { frame -> onSseFrame(sessionId, run, bubbleId, frame) },
                )
            }
            // 流正常 EOF 不是证明：只有 accept 过的 done 才算确认
            runRegistry.release(sessionId, run)
            finalizeRun(book, snapshot, run, sessionId)
        } catch (e: ApiError.Cancelled) {
            book.hold(snapshot.id)
            markStreamingFailed(run, bubbleId, "已取消")
        } catch (e: ApiError.Unauthorized) {
            book.hold(snapshot.id)
            markStreamingFailed(run, bubbleId, "登录已失效，请重新登录")
        } catch (e: ApiError) {
            book.hold(snapshot.id)
            markStreamingFailed(run, bubbleId, friendlyError(e))
        } catch (e: Exception) {
            book.hold(snapshot.id)
            markStreamingFailed(run, bubbleId, e.message ?: "发送失败")
        } finally {
            val sid = _state.value.currentSessionId
            if (sid != null) runRegistry.release(sid, run)
            currentRun = null
            _state.update { it.copy(streaming = false) }
        }
    }

    private suspend fun createSessionForDraft(
        book: DraftBook,
        snapshot: top.xlaw.fachuan.core.model.SendSnapshot,
    ): String {
        val session = try {
            withContext(Dispatchers.IO) {
                api.createSession(
                    title = snapshot.text.take(30),
                    agentKind =
                    snapshot.agents.firstOrNull()?.kind ?: "pi",
                    scope = snapshot.scope,
                )
            }
        } catch (e: ApiError) {
            // 建会话响应丢失不自动认领、不自动重发：creationUnknown → 刷新列表让用户核对
            runRegistry.clear()
            throw e
        }
        val localKey = snapshot.draft.key
        val realKey = book.bindLocal(localKey, session.sessionId, snapshot.scope, snapshot.id)
        _state.update { s ->
            s.copy(
                sessions = listOf(session) + s.sessions.filterNot { it.sessionId == session.sessionId },
                currentSessionId = session.sessionId,
            )
        }
        if (realKey == null) {
            // 绑定失败（例如已被其它操作接管）：直接用真实 sessionId 继续发送
        }
        return session.sessionId
    }

    private fun onSseFrame(sessionId: String, run: SessionRun, bubbleId: String, frame: SSEFrame) {
        val event: AgentStreamEvent = frame.event
        val doneMessageId = event.messageId
        if (event.type == "done" && doneMessageId != null && doneMessageId <= 0) {
            // message_id <= 0 视为无
            consume(sessionId, run, bubbleId, event.copy(messageId = null), frame.id)
            return
        }
        consume(sessionId, run, bubbleId, event, frame.id)
    }

    private fun consume(sessionId: String, run: SessionRun, bubbleId: String, event: AgentStreamEvent, cursor: Long?) {
        if (!run.accept(event, cursor, replay = false)) return
        val state = _state.value
        if (event.type == "approval_request") {
            val id = event.approvalId
            if (id != null && pendingIndex.isHandled(sessionId, "approval", id)) return
        }
        if (event.type == "question_request") {
            val id = event.questionId
            if (id != null && pendingIndex.isHandled(sessionId, "question", id)) return
        }
        if (event.type == "error") {
            run.recordError(event.code, StreamAccumulator.retryAfterSeconds(event))
        }
        val applied = StreamAccumulator.applyBound(
            event = event,
            bubbleId = bubbleId,
            messages = state.messages,
            approvals = state.approvals,
            questions = state.questions,
        )
        var newUsage = state.contextUsage
        if (event.type == "done") {
            val reason = event.finishReason ?: "ok"
            val mid = event.messageId
            if (mid != null && (reason == "ok" || reason == "degraded") && !run.failed.contains("")) {
                run.confirmed[""] = mid
                run.phase = if (reason == "degraded") RunPhase.Degraded else RunPhase.Completed
            } else {
                run.failed.add("")
                run.phase = if (reason == "error") RunPhase.Failed else run.phase
            }
            if (event.contextUsedTokens != null || event.contextTotalTokens != null) {
                newUsage = ContextUsage(
                    used = event.contextUsedTokens ?: state.contextUsage?.used,
                    total = event.contextTotalTokens ?: state.contextUsage?.total,
                )
            }
        }
        if (event.type == "error") {
            run.failed.add("")
        }
        _state.update {
            it.copy(
                messages = applied.messages,
                approvals = applied.approvals,
                questions = applied.questions,
                lastEventId = run.lastEventId,
                contextUsage = newUsage,
                errorMessage = if (event.type == "error") errorText(event) ?: it.errorMessage else it.errorMessage,
            )
        }
    }

    private fun finalizeRun(
        book: DraftBook,
        snapshot: top.xlaw.fachuan.core.model.SendSnapshot,
        run: SessionRun,
        sessionId: String,
    ) {
        val confirmed = run.confirmed.isNotEmpty() && run.failed.isEmpty()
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
            _state.update { it.copy(streaming = false) }
            // 未确认：标记 streaming=false 但保留占位，供用户核对
            _state.update { s ->
                s.copy(
                    messages = s.messages.map { msg ->
                        if (msg.id == run.bubbles.values.firstOrNull() &&
                            msg.streaming
                        ) {
                            msg.copy(streaming = false)
                        } else {
                            msg
                        }
                    },
                )
            }
            if (run.phase == RunPhase.Streaming || run.phase == RunPhase.Submitting) {
                run.phase = RunPhase.NeedsSync
                _state.update { it.copy(errorMessage = "本轮未确认完成，请核对结果") }
            }
        }
        // 刷新会话列表（新会话标题/更新时间）
        refreshSessions()
    }

    private fun markStreamingFailed(run: SessionRun, bubbleId: String, message: String) {
        run.phase = RunPhase.Failed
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

    // ── 停止 ───────────────────────────────────────────────────────────

    fun stop() {
        val sessionId = _state.value.currentSessionId ?: return
        val run = runRegistry.get(sessionId) ?: currentRun ?: return
        run.phase = RunPhase.Stopping
        viewModelScope.launch {
            try {
                withContext(Dispatchers.IO) { api.abort(sessionId) }
                run.phase = RunPhase.Reconciling
            } catch (e: ApiError.Http) {
                // 409 = 当前无运行中对话，按已结束处理并查历史
                if (e.status == 409) run.phase = RunPhase.Reconciling else run.phase = RunPhase.StopUnknown
            } catch (_: Exception) {
                run.phase = RunPhase.StopUnknown
            }
        }
    }

    // ── 审批 / 提问 / 评分 / 待办补拉 ────────────────────────────────

    fun decideApproval(approvalId: String, approved: Boolean, reason: String = "") {
        val sessionId = _state.value.currentSessionId
        viewModelScope.launch {
            try {
                withContext(Dispatchers.IO) { api.decideApproval(approvalId, approved, reason) }
                pendingIndex.markHandled(sessionId, "approval", approvalId)
                _state.update { s -> s.copy(approvals = s.approvals.filterNot { it.approvalId == approvalId }) }
            } catch (e: Exception) {
                _state.update { it.copy(errorMessage = friendlyError(e)) }
            }
        }
    }

    fun answerQuestion(questionId: String, answers: List<QuestionAnswerItem>, skipped: Boolean = false) {
        val sessionId = _state.value.currentSessionId
        viewModelScope.launch {
            try {
                withContext(Dispatchers.IO) { api.answerQuestion(questionId, answers, skipped) }
                pendingIndex.markHandled(sessionId, "question", questionId)
                _state.update { s -> s.copy(questions = s.questions.filterNot { it.questionId == questionId }) }
            } catch (e: Exception) {
                _state.update { it.copy(errorMessage = friendlyError(e)) }
            }
        }
    }

    fun rateMessage(messageId: Int, rating: String) {
        viewModelScope.launch {
            try {
                withContext(Dispatchers.IO) { api.rateMessage(messageId, rating) }
                _state.update { s ->
                    s.copy(messages = s.messages.map { if (it.serverId == messageId) it.copy(rating = rating) else it })
                }
            } catch (_: Exception) {
            }
        }
    }

    fun refreshPending() {
        val sessionId = _state.value.currentSessionId ?: return
        viewModelScope.launch {
            try {
                val (approvals, questions) = withContext(Dispatchers.IO) {
                    api.pendingApprovals() to api.pendingQuestions()
                }
                // 按 (account, session, type, itemID) 去重 + 墓碑过滤
                val freshApprovals = approvals
                    .filter { it.sessionId.isNullOrEmpty() || it.sessionId == sessionId }
                    .filterNot { pendingIndex.isHandled(sessionId, "approval", it.approvalId) }
                val freshQuestions = questions
                    .filter { it.sessionId.isEmpty() || it.sessionId == sessionId }
                    .filterNot { pendingIndex.isHandled(sessionId, "question", it.questionId) }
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

    // ── 后端/模型/思考档位 ─────────────────────────────────────────────

    fun loadBackends() {
        viewModelScope.launch {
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
                selectedThinkingLevel = if (backend?.thinkingLevels?.contains("") ==
                    true
                ) {
                    ""
                } else {
                    it.selectedThinkingLevel
                },
            )
        }
    }

    fun selectModel(model: String?) = _state.update { it.copy(selectedModel = model) }
    fun selectThinkingLevel(level: String) = _state.update { it.copy(selectedThinkingLevel = level) }

    // ── Web 桥回调（REVIEW §5：Web Tab 与 Bot 共享登录态） ─────────────

    fun currentAccessToken(): String? = auth.currentTokens()?.access
    fun currentRefreshToken(): String? = auth.currentTokens()?.refresh

    fun onWebTokenUpdate(access: String, refresh: String) {
        if (access.isBlank() || refresh.isBlank()) return
        viewModelScope.launch {
            // tokenUpdate 与当前 pair 全等 → no-op（防回声）
            val current = auth.currentTokens()
            if (current != null && current.access == access && current.refresh == refresh) return@launch
            auth.save(TokenPair(access, refresh))
        }
    }

    fun onWebLogout() {
        logout()
    }

    fun onWebRefreshRequest(id: String) {
        viewModelScope.launch {
            try {
                val pair = auth.refreshTokens()
                _state.update { it.copy(webRefreshResult = WebRefreshResult(id, pair.access, pair.refresh, null)) }
            } catch (e: Exception) {
                _state.update { it.copy(webRefreshResult = WebRefreshResult(id, null, null, "refresh failed")) }
            }
        }
    }

    fun consumeWebRefreshResult(): WebRefreshResult? {
        val result = _state.value.webRefreshResult
        if (result != null) _state.update { it.copy(webRefreshResult = null) }
        return result
    }

    fun onWebDownload(envelope: top.xlaw.fachuan.ui.web.DownloadEnvelope) {
        // 落盘由上层 SAF 负责；Phase 1 先记到状态供界面提示（不落明文到日志）
        _state.update { it.copy(lastDownloadName = envelope.filename) }
    }

    fun openExternal(url: String) {
        _state.update { it.copy(pendingExternalUrl = url) }
    }

    fun consumeExternalUrl(): String? {
        val url = _state.value.pendingExternalUrl
        if (url != null) _state.update { it.copy(pendingExternalUrl = null) }
        return url
    }

    fun refreshStats() {
        val sessionId = _state.value.currentSessionId ?: return
        viewModelScope.launch {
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

    private fun draftBookAccount(): String = "acct-${_state.value.user?.id ?: 0}"
    private fun bookAccount(): String = draftBookAccount()

    private fun errorText(event: AgentStreamEvent): String? {
        val code = event.code
        return when (code) {
            "duplicate_message" -> "该提问已提交，正在核对已有结果。"
            "rate_limited" -> "当前使用人数较多，请稍后重试。"
            else -> event.message ?: "请求失败"
        }
    }

    private fun friendlyError(e: Throwable): String = when (e) {
        is ApiError.Http -> if (e.status == 401) "登录已失效，请重新登录" else "请求失败（${e.status}）"
        is ApiError.Unauthorized -> "登录已失效，请重新登录"
        is ApiError.Transport -> "网络连接失败，请稍后重试"
        is ApiError.Decode -> "服务端返回无法解析"
        is ApiError.Cancelled -> "已取消"
        else -> e.message ?: "操作失败"
    }
}
