package top.xlaw.fachuan.core.net

import kotlinx.coroutines.runBlocking
import kotlinx.serialization.KSerializer
import kotlinx.serialization.builtins.ListSerializer
import kotlinx.serialization.builtins.serializer
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.MultipartBody
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody
import okhttp3.RequestBody.Companion.toRequestBody
import top.xlaw.fachuan.core.auth.AuthManager
import top.xlaw.fachuan.core.model.AbortReceipt
import top.xlaw.fachuan.core.model.AgentBot
import top.xlaw.fachuan.core.model.AgentHistoryMessage
import top.xlaw.fachuan.core.model.AgentSession
import top.xlaw.fachuan.core.model.AgentSpec
import top.xlaw.fachuan.core.model.AgentStreamEvent
import top.xlaw.fachuan.core.model.ApprovalDecideResult
import top.xlaw.fachuan.core.model.AttachmentReceipt
import top.xlaw.fachuan.core.model.BackendOption
import top.xlaw.fachuan.core.model.BackgroundInfo
import top.xlaw.fachuan.core.model.CaseSlimDto
import top.xlaw.fachuan.core.model.ClearQueueReceipt
import top.xlaw.fachuan.core.model.CompactReceipt
import top.xlaw.fachuan.core.model.ContractListPageDto
import top.xlaw.fachuan.core.model.FachuanJson
import top.xlaw.fachuan.core.model.FolderEntriesPage
import top.xlaw.fachuan.core.model.PendingApproval
import top.xlaw.fachuan.core.model.PendingQuestion
import top.xlaw.fachuan.core.model.PushDeviceAck
import top.xlaw.fachuan.core.model.QuestionAnswerItem
import top.xlaw.fachuan.core.model.QuestionAnswerReceipt
import top.xlaw.fachuan.core.model.RatingReceipt
import top.xlaw.fachuan.core.model.RegenerateMode
import top.xlaw.fachuan.core.model.SSEFrame
import top.xlaw.fachuan.core.model.ScopeOption
import top.xlaw.fachuan.core.model.SessionScope
import top.xlaw.fachuan.core.model.SessionStats
import top.xlaw.fachuan.core.model.SkillListDto
import top.xlaw.fachuan.core.model.SkillSummary
import top.xlaw.fachuan.core.model.SteerReceipt
import top.xlaw.fachuan.core.model.Subtask
import top.xlaw.fachuan.core.model.TaskCancelReceipt
import top.xlaw.fachuan.core.model.TaskReceipt
import top.xlaw.fachuan.core.model.TaskStatus
import top.xlaw.fachuan.core.model.TokenPair
import top.xlaw.fachuan.core.model.ToolCancelReceipt
import top.xlaw.fachuan.core.model.UiActionReceipt
import top.xlaw.fachuan.core.model.UiSnapshotReceipt
import top.xlaw.fachuan.core.model.UsageByModelRow
import top.xlaw.fachuan.core.model.UsageDailyRow
import top.xlaw.fachuan.core.model.UsageSummary
import top.xlaw.fachuan.core.sms.CourtSmsSubmitResponse

/**
 * 后端 `CopilotAPI` 的 OkHttp 实现（`backend/openapi.json` + 源码校正，lanes/backend-contract.md §2）。
 *
 * 规则：
 * - 所有业务请求带 `Authorization: Bearer <access>`；401 刷新后重放一次（再 401 → [ApiError.Unauthorized]）
 * - 不自动重连 / 自动重发（SSE 也一样）
 * - 不记录 token / 正文 / 文件路径到日志
 */
class ApiClient(
    baseUrl: String,
    private val auth: AuthManager,
    private val client: OkHttpClient = defaultClient(),
    private val json: Json = FachuanJson,
) {
    /**
     * SSE 专用客户端：审批等待（默认 300s / 紧急 900s）或长工具调用期间流上没有任何字节，
     * 默认 60s 空闲超时会掐断连接（Apple `LiveCopilotAPI.defaultSSEIdleTimeout = 3600` 同口径）。
     * 这是空闲读超时不是总时长：收到任何字节即重置。
     */
    private val sseClient: OkHttpClient by lazy {
        client.newBuilder().readTimeout(SSE_IDLE_TIMEOUT_SECONDS, java.util.concurrent.TimeUnit.SECONDS).build()
    }
    private val apiBase = baseUrl.trimEnd('/')

    // ── Session CRUD ───────────────────────────────────────────────────

    fun listSessions(
        limit: Int = 200,
        origin: String? = null,
        caseId: Int? = null,
        contractId: Int? = null,
    ): List<AgentSession> {
        val query = buildList {
            add("limit=$limit")
            if (origin != null) add("origin=$origin")
            if (caseId != null) add("case_id=$caseId")
            if (contractId != null) add("contract_id=$contractId")
        }.joinToString("&")
        return authorized { token -> getList("agent/sessions?$query", token, AgentSession.serializer()) }
    }

    fun createSession(title: String, agentKind: String?, scope: SessionScope, botId: String? = null): AgentSession {
        val body = buildString {
            append("{\"title\":\"").append(escape(title)).append("\",")
            append("\"origin\":\"").append(escape(scope.origin)).append("\"")
            if (scope.kind == SessionScope.Kind.Case && scope.refId != null) append(",\"case_id\":${scope.refId}")
            if (scope.kind == SessionScope.Kind.Contract &&
                scope.refId != null
            ) {
                append(",\"contract_id\":${scope.refId}")
            }
            if (!agentKind.isNullOrEmpty()) append(",\"agent_kind\":\"").append(escape(agentKind)).append("\"")
            val normalizedBotId = botId?.trim().orEmpty()
            if (normalizedBotId.isNotEmpty()) {
                append(",\"bot_id\":\"").append(escape(normalizedBotId)).append("\"")
            }
            append("}")
        }
        return authorized { token -> postJson("agent/sessions", body, token, AgentSession.serializer()) }
    }

    fun renameSession(sessionId: String, title: String): AgentSession = authorized { token ->
        patchJson(
            "agent/sessions/${encodeSegment(sessionId)}",
            "{\"title\":\"${escape(title)}\"}",
            token,
            AgentSession.serializer(),
        )
    }

    fun deleteSession(sessionId: String): Boolean {
        authorized { token -> deleteRaw("agent/sessions/${encodeSegment(sessionId)}", token) }
        return true
    }

    fun fetchHistory(sessionId: String, limit: Int = 200, beforeId: Int? = null): List<AgentHistoryMessage> {
        val query = buildString {
            append("limit=$limit")
            if (beforeId != null) append("&before_id=$beforeId")
        }
        return authorized { token ->
            getList(
                "agent/sessions/${encodeSegment(sessionId)}/messages?$query",
                token,
                AgentHistoryMessage.serializer(),
            )
        }
    }

    fun fetchBackends(): List<BackendOption> =
        authorized { token -> getList("agent/backends", token, BackendOption.serializer()) }

    fun fetchBots(): List<AgentBot> = authorized { token -> getList("agent/bots", token, AgentBot.serializer()) }

    fun sessionStats(sessionId: String): SessionStats = authorized { token ->
        getJson("agent/sessions/${encodeSegment(sessionId)}/stats", token, SessionStats.serializer())
    }

    fun compact(sessionId: String): CompactReceipt = authorized { token ->
        postJson("agent/sessions/${encodeSegment(sessionId)}/compact", "{}", token, CompactReceipt.serializer())
    }

    /**
     * 新建会话的归属候选：项目（合同）列表（分页信封 `{items,total}`）+ 子项目（案件）列表（裸数组）。
     * 某一类失败不阻塞另一类（Apple/Linux 同口径）。
     */
    fun fetchScopeOptions(): List<ScopeOption> {
        val options = ArrayList<ScopeOption>()
        try {
            val page = authorized { token ->
                getJson(
                    "contracts/contracts?page_size=200&slim=true&include_facets=false",
                    token,
                    ContractListPageDto.serializer(),
                )
            }
            for (item in page.items) {
                val id = item.id ?: continue
                options.add(
                    ScopeOption(id = "contract:$id", kind = "contract", name = item.name, status = item.status),
                )
            }
        } catch (_: ApiError) {
            // 合同列表失败不阻塞案件
        }
        try {
            val cases = authorized { token ->
                getList("cases/cases?slim=true&limit=200", token, CaseSlimDto.serializer())
            }
            for (item in cases) {
                val id = item.id ?: continue
                options.add(
                    ScopeOption(
                        id = "case:$id",
                        kind = "case",
                        name = item.name,
                        contractId = item.contractId,
                        status = item.status,
                    ),
                )
            }
        } catch (_: ApiError) {
            // 案件列表失败不阻塞：能拿到哪一类展示哪一类
        }
        return options
    }

    // ── Send / abort / approvals / questions ───────────────────────────

    fun abort(sessionId: String): AbortReceipt = authorized { token ->
        postJson("agent/sessions/${encodeSegment(sessionId)}/abort", "{}", token, AbortReceipt.serializer())
    }

    /**
     * 运行中插话（`POST /agent/sessions/{id}/steer`，L2）：当前 turn 的工具调用之后、下次模型调用之前生效。
     * 回执 `disposition`：`queued` / `handled` / `dropped` / `queue_full`；409 = 本轮刚结束。
     */
    fun steer(sessionId: String, message: String): SteerReceipt = authorized { token ->
        postJson(
            "agent/sessions/${encodeSegment(sessionId)}/steer",
            "{\"message\":\"${escape(message)}\"}",
            token,
            SteerReceipt.serializer(),
        )
    }

    /** 追加一轮（`POST /agent/sessions/{id}/follow-up`）：agent 干完当前所有活后再跑这条。 */
    fun followUp(sessionId: String, message: String): SteerReceipt = authorized { token ->
        postJson(
            "agent/sessions/${encodeSegment(sessionId)}/follow-up",
            "{\"message\":\"${escape(message)}\"}",
            token,
            SteerReceipt.serializer(),
        )
    }

    /** 撤回已排队但尚未生效的插话/追加消息（`DELETE /agent/sessions/{id}/queue`，L2）。 */
    fun clearQueue(sessionId: String): ClearQueueReceipt = authorized { token ->
        deleteJson("agent/sessions/${encodeSegment(sessionId)}/queue", token, ClearQueueReceipt.serializer())
    }

    fun decideApproval(approvalId: String, approved: Boolean, reason: String = ""): ApprovalDecideResult =
        authorized { token ->
            postJson(
                "agent/approval/${encodeSegment(approvalId)}/decide",
                "{\"approved\":$approved,\"reason\":\"${escape(reason)}\"}",
                token,
                ApprovalDecideResult.serializer(),
            )
        }

    fun pendingApprovals(): List<PendingApproval> =
        authorized { token -> getList("agent/approvals/pending", token, PendingApproval.serializer()) }

    fun answerQuestion(
        questionId: String,
        answers: List<QuestionAnswerItem>,
        skipped: Boolean = false,
    ): QuestionAnswerReceipt {
        val items = answers.joinToString(",") { item ->
            val selections = item.selections.joinToString(",") { "\"${escape(it)}\"" }
            "{\"id\":\"${escape(item.id)}\",\"selections\":[$selections]," +
                "\"text\":\"${escape(item.text)}\",\"comment\":\"${escape(item.comment)}\"}"
        }
        val body = "{\"answers\":[$items],\"skipped\":$skipped}"
        return authorized { token ->
            postJson(
                "agent/question/${encodeSegment(questionId)}/answer",
                body,
                token,
                QuestionAnswerReceipt.serializer(),
            )
        }
    }

    fun pendingQuestions(): List<PendingQuestion> =
        authorized { token -> getList("agent/questions/pending", token, PendingQuestion.serializer()) }

    fun rateMessage(messageId: Int, rating: String): RatingReceipt = authorized { token ->
        postJson(
            "agent/messages/$messageId/rating",
            "{\"rating\":\"${escape(rating)}\"}",
            token,
            RatingReceipt.serializer(),
        )
    }

    /**
     * 单点取消一个运行中的工具调用（`POST /agent/sessions/{id}/tools/{tool_call_id}/cancel`）。
     * `ok=false` 不是 HTTP 错误：这一轮没在跑/缓存不可用时如实返回一句 `reason`，由调用方就地展示。
     */
    fun cancelTool(sessionId: String, toolCallId: String): ToolCancelReceipt = authorized { token ->
        postJson(
            "agent/sessions/${encodeSegment(sessionId)}/tools/${encodeSegment(toolCallId)}/cancel",
            "{}",
            token,
            ToolCancelReceipt.serializer(),
        )
    }

    fun replayEvents(sessionId: String, lastEventId: Long): List<AgentStreamEvent> {
        val text = authorized { token ->
            rawGet("agent/sessions/${encodeSegment(sessionId)}/events/replay?last_event_id=$lastEventId", token)
        }
        return try {
            json.decodeFromString(ListSerializer(AgentStreamEvent.serializer()), text)
        } catch (_: Exception) {
            emptyList()
        }
    }

    /** 上传附件（multipart 字段 `file`）；返回 `{attachment_id, filename, size, mime}`。 */
    fun uploadAttachment(sessionId: String, filename: String, mime: String, data: ByteArray): AttachmentReceipt =
        authorized { token ->
            val body = MultipartBody.Builder()
                .setType(MultipartBody.FORM)
                .addFormDataPart("file", filename, data.toRequestBody(mime.toMediaType()))
                .build()
            execute(
                "POST",
                "agent/sessions/${encodeSegment(sessionId)}/attachments",
                body,
                token,
                AttachmentReceipt.serializer(),
            )
        }

    /**
     * 下载本会话附件原件/生成文件（`GET /agent/sessions/{id}/attachments/{aid}/download`）。
     *
     * 响应是二进制流（后端 `FileResponse`，`Content-Type: application/octet-stream` + `Content-Disposition`），
     * 不能走 `getJson`；2xx 直接返回原始字节，非 2xx/401 走与其他接口同一套 [ApiError] 处理
     * （`authorized` 负责 401 单次刷新重放）。`/agent/attachments/{aid}/content` 是 base64 JSON 且文档
     * 注明「mcp_server 专用、前端不应消费」，故不提供客户端封装。
     */
    fun downloadAttachment(sessionId: String, attachmentId: String): ByteArray = authorized { token ->
        val request = Request.Builder()
            .url(
                "$apiBase/agent/sessions/${encodeSegment(
                    sessionId,
                )}/attachments/${encodeSegment(attachmentId)}/download",
            )
            .header("Authorization", "Bearer $token")
            .header("Accept", "application/octet-stream")
            .get()
            .build()
        try {
            client.newCall(request).execute().use { response ->
                if (CloudflareAccessPolicy.isAccessChallenge(response, apiBase)) {
                    throw ApiError.AccessVerificationRequired
                }
                if (response.code == 401) throw ApiError.Unauthorized
                if (!response.isSuccessful) {
                    val retryAfter = parseRetryAfterSeconds(response.header("Retry-After"))
                    throw ApiError.Http(response.code, response.body.string().take(2048), retryAfter)
                }
                response.body.bytes()
            }
        } catch (e: ApiError) {
            throw e
        } catch (e: java.io.IOException) {
            throw ApiError.Transport(e)
        }
    }

    // ── SSE: send message / regenerate ─────────────────────────────────

    /**
     * 发消息并读 SSE。401 会 refresh 后重放一次（重放前旧连接已随 `use` 关闭）；
     * 不做自动重连/自动重发；流正常 EOF 不是错误。
     */
    fun sendMessage(
        sessionId: String,
        message: String,
        agents: List<AgentSpec>?,
        idempotencyKey: String?,
        onFrame: (SSEFrame) -> Unit,
        onCall: ((okhttp3.Call) -> Unit)? = null,
    ) {
        val body = buildMessageBody(message, agents, idempotencyKey)
        postSse("agent/sessions/${encodeSegment(sessionId)}/messages", body, onFrame, onCall)
    }

    /**
     * 重生成 / 续写（`POST /agent/sessions/{id}/regenerate`，SSE，与 [sendMessage] 同构）。
     * `fromMessageId` 可以是这一轮里的任意一条（提问 / 回答 / 工具行），服务端按「同一轮」定位；
     * 不新建会话、不落新用户消息、不自增轮次，旧回答由服务端标 `metadata.superseded`。
     */
    fun regenerate(
        sessionId: String,
        fromMessageId: Int,
        mode: RegenerateMode,
        agents: List<String>? = null,
        onFrame: (SSEFrame) -> Unit,
        onCall: ((okhttp3.Call) -> Unit)? = null,
    ) {
        val lanes = agents?.map { it.trim() }?.filter { it.isNotEmpty() }.orEmpty()
        val lanesJson = if (lanes.isEmpty()) {
            ""
        } else {
            ",\"agents\":[" + lanes.joinToString(",") { "\"${escape(it)}\"" } + "]"
        }
        val body = "{\"from_message_id\":$fromMessageId,\"mode\":\"${escape(mode.wire)}\"$lanesJson}"
        postSse("agent/sessions/${encodeSegment(sessionId)}/regenerate", body, onFrame, onCall)
    }

    /** 所有 SSE POST 的共用实现：单次 401 refresh 重放、Cloudflare 拦截、错误体截断、取消判定。 */
    private fun postSse(path: String, body: String, onFrame: (SSEFrame) -> Unit, onCall: ((okhttp3.Call) -> Unit)?) {
        var retried = false
        while (true) {
            val token = requireToken()
            val request = Request.Builder()
                .url("$apiBase/$path")
                .header("Authorization", "Bearer $token")
                .header("Accept", "text/event-stream")
                .post(body.toRequestBody(JSON_MEDIA_TYPE))
                .build()
            var retryNeeded = false
            val call = sseClient.newCall(request)
            onCall?.invoke(call)
            try {
                call.execute().use { response ->
                    if (CloudflareAccessPolicy.isAccessChallenge(response, apiBase)) {
                        throw ApiError.AccessVerificationRequired
                    }
                    if (response.code == 401) {
                        if (!retried) {
                            retried = true
                            retryNeeded = true
                            return@use
                        }
                        throw ApiError.Unauthorized
                    }
                    if (!response.isSuccessful) {
                        val errorBody = response.body.string().take(2048)
                        val retryAfter = parseRetryAfterSeconds(response.header("Retry-After"))
                        throw ApiError.Http(response.code, errorBody, retryAfter)
                    }
                    val parser = SseParser(json) { frame -> onFrame(frame) }
                    val source = response.body.source()
                    val buffer = ByteArray(8192)
                    while (true) {
                        val read = source.read(buffer)
                        if (read <= 0) break
                        parser.feed(buffer, 0, read)
                    }
                    parser.finish()
                    return
                }
            } catch (e: ApiError) {
                throw e
            } catch (e: java.io.IOException) {
                if (call.isCanceled()) throw ApiError.Cancelled
                throw ApiError.Transport(e)
            }
            if (retryNeeded) {
                refreshBlocking()
                continue
            }
        }
    }

    // ── Tasks / background (X1 / E4) ───────────────────────────────────

    /** 提交后台任务（`POST /agent/tasks`）：立即返回受理回执，agent 在后台跑。 */
    fun submitTask(
        message: String,
        title: String = "",
        caseId: Int? = null,
        contractId: Int? = null,
        botId: String? = null,
    ): TaskReceipt {
        val body = buildString {
            append("{\"message\":\"").append(escape(message)).append("\"")
            if (title.isNotBlank()) append(",\"title\":\"").append(escape(title)).append("\"")
            caseId?.let { append(",\"case_id\":$it") }
            contractId?.let { append(",\"contract_id\":$it") }
            botId?.takeIf { it.isNotBlank() }?.let {
                append(",\"bot_id\":\"").append(escape(it)).append("\"")
            }
            append("}")
        }
        return authorized { token -> postJson("agent/tasks", body, token, TaskReceipt.serializer()) }
    }

    /** 查询后台任务进度（`GET /agent/tasks/{session_id}`）。 */
    fun taskStatus(sessionId: String): TaskStatus = authorized { token ->
        getJson("agent/tasks/${encodeSegment(sessionId)}", token, TaskStatus.serializer())
    }

    /**
     * 取消后台任务（`DELETE /agent/tasks/{session_id}`）。
     * `success=false` 不是传输错误（例如运行中暂不支持中途终止），由调用方用 `message` 就地提示。
     */
    fun cancelTask(sessionId: String): TaskCancelReceipt = authorized { token ->
        deleteJson("agent/tasks/${encodeSegment(sessionId)}", token, TaskCancelReceipt.serializer())
    }

    /** 本会话派出的子任务（`GET /agent/sessions/{session_id}/subtasks`，limit 1..50）。 */
    fun listSubtasks(sessionId: String, limit: Int = 20): List<Subtask> = authorized { token ->
        getList(
            "agent/sessions/${encodeSegment(sessionId)}/subtasks?limit=${limit.coerceIn(1, 50)}",
            token,
            Subtask.serializer(),
        )
    }

    /** 本会话后台仍在跑的工作清单（`GET /agent/sessions/{session_id}/background`）。 */
    fun sessionBackground(sessionId: String): BackgroundInfo = authorized { token ->
        getJson("agent/sessions/${encodeSegment(sessionId)}/background", token, BackgroundInfo.serializer())
    }

    // ── Usage (X5) ─────────────────────────────────────────────────────

    /** 当前用户成本/耗时汇总（`GET /agent/usage?days=`）。 */
    fun agentUsage(days: Int = 30): UsageSummary = authorized { token ->
        getJson("agent/usage?days=$days", token, UsageSummary.serializer())
    }

    /** 按天用量趋势（`GET /agent/usage/daily?days=`）。 */
    fun usageDaily(days: Int = 30): List<UsageDailyRow> = authorized { token ->
        getList("agent/usage/daily?days=$days", token, UsageDailyRow.serializer())
    }

    /** 按模型用量分布（`GET /agent/usage/by-model?days=`）。 */
    fun usageByModel(days: Int = 30): List<UsageByModelRow> = authorized { token ->
        getList("agent/usage/by-model?days=$days", token, UsageByModelRow.serializer())
    }

    // ── @ 引用与 / 技能数据面 (X3) ─────────────────────────────────────

    /** 案件绑定文件夹某层的子文件夹与文书（`GET /cases/{id}/folder-entries`）。 */
    fun caseFolderEntries(caseId: Int, subpath: String = ""): FolderEntriesPage =
        folderEntries("cases/$caseId/folder-entries", subpath)

    /** 合同绑定文件夹某层的子文件夹与文书（`GET /contracts/{id}/folder-entries`）。 */
    fun contractFolderEntries(contractId: Int, subpath: String = ""): FolderEntriesPage =
        folderEntries("contracts/$contractId/folder-entries", subpath)

    private fun folderEntries(path: String, subpath: String): FolderEntriesPage {
        val query = if (subpath.isBlank()) "" else "?subpath=${encodeSegment(subpath)}"
        return authorized { token -> getJson("$path$query", token, FolderEntriesPage.serializer()) }
    }

    /** 当前用户可见技能清单（`GET /agent/skills?scope=`，`/` 菜单用）。 */
    fun listSkills(scope: String = "all"): List<SkillSummary> = authorized { token ->
        val query = if (scope.isBlank()) "" else "?scope=${encodeSegment(scope)}"
        getJson("agent/skills$query", token, SkillListDto.serializer()).skills
    }

    // ── Court SMS ──────────────────────────────────────────────────────

    /**
     * 上报法院短信到后端 `POST /api/v1/automation/court-sms`（走现有 JWT 单飞鉴权）。
     *
     * 默认携带 `source_channel=device_forwarder` 以便后台按来源筛选并跳过无插件机型的强制后四位拦截；
     * 若用户在设置页填写了本机 4 位尾号，会一并透传给一张网身份核验。
     */
    fun submitCourtSms(
        content: String,
        receivedAtIso: String? = null,
        sender: String = "",
        device: String = "",
        digits: String? = null,
        sourceChannel: String = "device_forwarder",
    ): CourtSmsSubmitResponse {
        val body = buildString {
            append("{\"content\":\"").append(escape(content)).append("\"")
            if (!receivedAtIso.isNullOrBlank()) {
                append(",\"received_at\":\"").append(escape(receivedAtIso)).append("\"")
            }
            if (sender.isNotBlank()) {
                append(",\"sender\":\"").append(escape(sender.take(64))).append("\"")
            }
            if (device.isNotBlank()) {
                append(",\"device\":\"").append(escape(device.take(64))).append("\"")
            }
            if (!digits.isNullOrBlank()) {
                append(",\"digits\":\"").append(escape(digits)).append("\"")
            }
            if (sourceChannel.isNotBlank()) {
                append(",\"source_channel\":\"").append(escape(sourceChannel)).append("\"")
            }
            append("}")
        }
        return authorized { token ->
            postJson("automation/court-sms", body, token, CourtSmsSubmitResponse.serializer())
        }
    }

    // ── UI 动作回执 / 页面状态快照（D-21，对齐 Apple `handleUIFrame`） ────────────

    /**
     * 回传一次 `ui_action` 的执行结果（`POST /agent/ui-action-results`）。
     *
     * `success=false` 不是错误（等待方可能已超时，后端把回执记进积压表）：照常返回 [UiActionReceipt]，
     * 不抛异常。401 刷新重放沿用 [authorized]。
     */
    fun submitUiActionResult(
        callId: String,
        outcome: String,
        code: String = "",
        detail: String = "",
        observedLocation: String = "native",
    ): UiActionReceipt {
        val body = buildString {
            append("{\"call_id\":\"").append(escape(callId)).append("\"")
            append(",\"outcome\":\"").append(escape(outcome)).append("\"")
            append(",\"code\":\"").append(escape(code)).append("\"")
            append(",\"detail\":\"").append(escape(detail)).append("\"")
            append(",\"observed_location\":\"").append(escape(observedLocation)).append("\"")
            append("}")
        }
        return authorized { token ->
            postJson("agent/ui-action-results", body, token, UiActionReceipt.serializer())
        }
    }

    /**
     * 回传一次页面状态快照（`POST /agent/ui-snapshots/{request_id}`）。
     *
     * 字段名按后端 `UiSnapshotIn` 用 snake_case（`available_actions` / `blocked_actions` / `private_state`）；
     * 路径参数经 [encodeSegment] 防注入。`success=false` 不是错误（同上）。
     */
    fun submitUiSnapshot(
        requestId: String,
        state: Map<String, JsonElement> = emptyMap(),
        route: String = "native",
        note: String = "原生端无页面状态",
        availableActions: List<String> = emptyList(),
        blockedActions: List<String> = emptyList(),
        privateState: Map<String, JsonElement> = emptyMap(),
    ): UiSnapshotReceipt {
        val body = buildString {
            append("{\"state\":").append(FachuanJson.encodeToString(JsonObject.serializer(), JsonObject(state)))
            append(",\"route\":\"").append(escape(route)).append("\"")
            append(",\"note\":\"").append(escape(note)).append("\"")
            append(",\"available_actions\":")
                .append(FachuanJson.encodeToString(ListSerializer(String.serializer()), availableActions))
            append(",\"blocked_actions\":")
                .append(FachuanJson.encodeToString(ListSerializer(String.serializer()), blockedActions))
            append(",\"private_state\":")
                .append(FachuanJson.encodeToString(JsonObject.serializer(), JsonObject(privateState)))
            append("}")
        }
        return authorized { token ->
            postJson(
                "agent/ui-snapshots/${encodeSegment(requestId)}",
                body,
                token,
                UiSnapshotReceipt.serializer(),
            )
        }
    }

    // ── 推送设备登记 / 吊销（对齐后端 `/agent/devices/push`，PR #988） ──

    /**
     * 登记 / 刷新当前用户的推送设备（`POST /agent/devices/push`）。
     *
     * 后端 `PushDeviceIn`：`token`（8–512 可打印 ASCII 无空白）、`platform`（会 lower，Android 传 `"android"`）、
     * `bundle_id`（≤128；Android 传 `context.packageName`）。响应 `{"ok": true}`。
     * 401 刷新重放沿用 [authorized]。**不记录 token 到日志**。
     */
    fun registerPushDevice(token: String, platform: String = "android", bundleId: String = ""): PushDeviceAck {
        val body = buildString {
            append("{\"token\":\"").append(escape(token)).append("\"")
            append(",\"platform\":\"").append(escape(platform)).append("\"")
            append(",\"bundle_id\":\"").append(escape(bundleId)).append("\"")
            append("}")
        }
        return authorized { tokenValue ->
            postJson("agent/devices/push", body, tokenValue, PushDeviceAck.serializer())
        }
    }

    /**
     * 吊销当前用户的推送设备（`DELETE /agent/devices/push/{token}`）。
     *
     * 契约缺口：后端路径参数为单段 `{token}`（APNs hex 不含 `/`）；Android UnifiedPush endpoint 是含 `/` 的 URL，
     * 后端注释明说「Android endpoint 含 `/` 时未来需单独的吊销契约（本批不做）」。调用方须先判 `token` 不含 `/` 才可调用。
     */
    fun revokePushDevice(token: String): PushDeviceAck = authorized { tokenValue ->
        deleteJson("agent/devices/push/${encodeSegment(token)}", tokenValue, PushDeviceAck.serializer())
    }

    // ── Internals ──────────────────────────────────────────────────────

    private fun <T> authorized(block: (String) -> T): T {
        val token = requireToken()
        return try {
            block(token)
        } catch (_: ApiError.Unauthorized) {
            refreshBlocking()
            val retryToken = requireToken()
            try {
                block(retryToken)
            } catch (_: ApiError.Unauthorized) {
                throw ApiError.Unauthorized
            }
        }
    }

    private fun requireToken(): String {
        auth.accessToken()?.let { if (it.isNotEmpty()) return it }
        val pair = auth.currentTokens() ?: throw ApiError.Unauthorized
        if (pair.refresh.isNotEmpty()) {
            refreshBlocking()
            auth.currentTokens()?.access?.takeIf { it.isNotEmpty() }?.let { return it }
        }
        return pair.access
    }

    /**
     * 同步刷新 token：**只**把「refresh 被拒（401 / 明确 invalid_token）」归一为 [ApiError.Unauthorized]。
     *
     * 网络断开 / 超时（[ApiError.Transport]）、429/5xx（[ApiError.Http]）等**不是**登录失效：
     * 必须原样上抛，让调用方提示网络错误并保留草稿/会话，绝不能触发全局登出（真机 R2 N-05）。
     * 旧实现在这里吞掉全部 `ApiError` 再抛 `Unauthorized`，导致「token 过期 + 断网发送」直接跳登录页。
     */
    private fun refreshBlocking(): TokenPair {
        val pair = runBlocking { auth.refreshTokens() }
        if (pair.access.isEmpty()) throw ApiError.Unauthorized
        return pair
    }

    private fun <T> getJson(path: String, token: String, serializer: KSerializer<T>): T {
        val text = rawGet(path, token)
        return try {
            json.decodeFromString(serializer, text)
        } catch (e: Exception) {
            throw ApiError.Decode(e)
        }
    }

    private fun <T> getList(path: String, token: String, serializer: KSerializer<T>): List<T> =
        getJson(path, token, ListSerializer(serializer))

    private fun <T> postJson(path: String, body: String, token: String, serializer: KSerializer<T>): T =
        decode(text = rawBody("POST", path, body.toRequestBody(JSON_MEDIA_TYPE), token), serializer = serializer)

    private fun <T> patchJson(path: String, body: String, token: String, serializer: KSerializer<T>): T =
        decode(text = rawBody("PATCH", path, body.toRequestBody(JSON_MEDIA_TYPE), token), serializer = serializer)

    private fun <T> execute(
        method: String,
        path: String,
        body: RequestBody,
        token: String,
        serializer: KSerializer<T>,
    ): T = decode(text = rawBody(method, path, body, token), serializer = serializer)

    private fun <T> deleteJson(path: String, token: String, serializer: KSerializer<T>): T {
        val request = Request.Builder()
            .url("$apiBase/$path")
            .header("Authorization", "Bearer $token")
            .delete()
            .build()
        return decode(text = executeRaw(request), serializer = serializer)
    }

    private fun <T> decode(text: String, serializer: KSerializer<T>): T = try {
        json.decodeFromString(serializer, text)
    } catch (e: Exception) {
        throw ApiError.Decode(e)
    }

    private fun deleteRaw(path: String, token: String): Int {
        val request = Request.Builder()
            .url("$apiBase/$path")
            .header("Authorization", "Bearer $token")
            .delete()
            .build()
        return try {
            client.newCall(request).execute().use { response ->
                if (CloudflareAccessPolicy.isAccessChallenge(response, apiBase)) {
                    throw ApiError.AccessVerificationRequired
                }
                val text = response.body.string()
                if (response.code == 401) throw ApiError.Unauthorized
                if (!response.isSuccessful) throw ApiError.Http(response.code, text.take(2048))
                response.code
            }
        } catch (e: ApiError) {
            throw e
        } catch (e: java.io.IOException) {
            throw ApiError.Transport(e)
        }
    }

    private fun rawGet(path: String, token: String): String {
        val request = Request.Builder()
            .url("$apiBase/$path")
            .header("Authorization", "Bearer $token")
            .get()
            .build()
        return executeRaw(request)
    }

    private fun rawBody(method: String, path: String, body: RequestBody, token: String): String {
        val request = Request.Builder()
            .url("$apiBase/$path")
            .header("Authorization", "Bearer $token")
            .method(method, body)
            .build()
        return executeRaw(request)
    }

    private fun executeRaw(request: Request): String {
        try {
            client.newCall(request).execute().use { response ->
                if (CloudflareAccessPolicy.isAccessChallenge(response, apiBase)) {
                    throw ApiError.AccessVerificationRequired
                }
                val text = response.body.string()
                if (response.code == 401) throw ApiError.Unauthorized
                if (!response.isSuccessful) {
                    val retryAfter = parseRetryAfterSeconds(response.header("Retry-After"))
                    throw ApiError.Http(response.code, text.take(2048), retryAfter)
                }
                return text
            }
        } catch (e: ApiError) {
            throw e
        } catch (e: java.io.IOException) {
            throw ApiError.Transport(e)
        }
    }

    private fun parseRetryAfterSeconds(header: String?): Int? {
        val trimmed = header?.trim()?.takeIf { it.isNotEmpty() } ?: return null
        trimmed.toIntOrNull()?.let { return it.takeIf { seconds -> seconds > 0 } }
        return try {
            val instant = java.time.ZonedDateTime.parse(trimmed, java.time.format.DateTimeFormatter.RFC_1123_DATE_TIME)
                .toInstant()
            val delta = java.time.Duration.between(java.time.Instant.now(), instant).seconds
            delta.toInt().takeIf { it > 0 }
        } catch (_: Exception) {
            null
        }
    }

    private fun buildMessageBody(message: String, agents: List<AgentSpec>?, idempotencyKey: String?): String {
        val sb = StringBuilder()
        sb.append("{\"message\":\"").append(escape(message)).append("\"")
        if (!agents.isNullOrEmpty()) {
            sb.append(",\"agents\":[")
            sb.append(
                agents.joinToString(",") { spec ->
                    buildString {
                        append("{\"kind\":\"").append(escape(spec.kind)).append("\"")
                        spec.model?.takeIf {
                            it.isNotEmpty()
                        }?.let { append(",\"model\":\"").append(escape(it)).append("\"") }
                        spec.thinkingLevel?.takeIf { it.isNotEmpty() }?.let {
                            append(",\"thinking_level\":\"").append(escape(it)).append("\"")
                        }
                        append("}")
                    }
                },
            )
            sb.append("]")
        }
        if (!idempotencyKey.isNullOrEmpty()) {
            sb.append(",\"idempotency_key\":\"").append(escape(idempotencyKey)).append("\"")
        }
        sb.append("}")
        return sb.toString()
    }

    private fun escape(value: String): String = buildString(value.length + 8) {
        for (ch in value) {
            when (ch) {
                '\\' -> append("\\\\")
                '"' -> append("\\\"")
                '\n' -> append("\\n")
                '\r' -> append("\\r")
                '\t' -> append("\\t")
                else -> if (ch.code < 0x20) append(String.format("\\u%04x", ch.code)) else append(ch)
            }
        }
    }

    private fun encodeSegment(value: String): String = java.net.URLEncoder.encode(value, "UTF-8").replace("+", "%20")

    companion object {
        private const val SSE_IDLE_TIMEOUT_SECONDS = 3600L
        private val JSON_MEDIA_TYPE = "application/json; charset=utf-8".toMediaType()

        fun defaultClient(): OkHttpClient = AuthManager.defaultClient()

        @Suppress("unused")
        private val stringSerializer = String.serializer()
    }
}
