package top.xlaw.fachuan.core.net

import mockwebserver3.MockResponse
import mockwebserver3.MockWebServer
import mockwebserver3.SocketEffect
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import top.xlaw.fachuan.core.auth.AuthManager
import top.xlaw.fachuan.core.auth.InMemoryTokenStore
import top.xlaw.fachuan.core.model.FachuanJson
import top.xlaw.fachuan.core.model.TaskItem
import top.xlaw.fachuan.core.model.TokenPair
import top.xlaw.fachuan.core.model.UsageSummary

/**
 * 批3 新增 API 契约测试（MockWebServer）：
 * - X1 任务中心：`submitTask` / `taskStatus` / `cancelTask` / `listSubtasks` / `sessionBackground`；
 * - X5 用量：`agentUsage` / `usageDaily` / `usageByModel`（宽松解析）；
 * - X3 数据面：`caseFolderEntries` / `contractFolderEntries` / `listSkills`。
 */
class ApiClientTaskUsageSkillsTest {
    private lateinit var server: MockWebServer
    private lateinit var api: ApiClient

    @Before
    fun setUp() {
        server = MockWebServer()
        server.start()
        val baseUrl = server.url("/api/v1").toString().trimEnd('/')
        val tokens = InMemoryTokenStore().apply {
            save(TokenPair(access = "tok-access", refresh = "tok-refresh"))
        }
        api = ApiClient(baseUrl = baseUrl, auth = AuthManager(store = tokens, baseUrl = baseUrl))
    }

    @After
    fun tearDown() {
        server.close()
    }

    private fun json(body: String): MockResponse = MockResponse(
        code = 200,
        headers = okhttp3.Headers.Companion.headersOf("Content-Type", "application/json"),
        body = body,
    )

    // ── X1 任务中心 ─────────────────────────────────────────────────────

    @Test
    fun submitTaskPostsBodyWithScopeAndBotAndParsesReceipt() {
        server.enqueue(
            json(
                """{"session_id":"s-task-1","task_id":"tq-9","task_state":"queued","title":"梳理案卷"}""",
            ),
        )
        val receipt = api.submitTask(
            message = "把本案材料梳理一遍",
            title = "梳理案卷",
            caseId = 515,
            contractId = null,
            botId = "bot-7",
        )
        val req = server.takeRequest()
        assertEquals("POST", req.method)
        assertEquals("/api/v1/agent/tasks", req.url.encodedPath)
        assertEquals("Bearer tok-access", req.headers["Authorization"])
        val body = req.body?.utf8().orEmpty()
        assertTrue(body, body.contains("\"message\":\"把本案材料梳理一遍\""))
        assertTrue(body, body.contains("\"title\":\"梳理案卷\""))
        assertTrue(body, body.contains("\"case_id\":515"))
        assertTrue(body, body.contains("\"bot_id\":\"bot-7\""))
        assertFalse("contractId 为空不得发送", body.contains("contract_id"))
        assertEquals("s-task-1", receipt.sessionId)
        assertEquals("tq-9", receipt.taskId)
        assertEquals("queued", receipt.taskState)
        assertEquals("梳理案卷", receipt.title)
    }

    @Test
    fun submitTaskOmitsOptionalFieldsWhenBlank() {
        server.enqueue(json("""{"session_id":"s2","task_id":"t2","task_state":"queued"}"""))
        api.submitTask(message = "m", title = "  ")
        val body = server.takeRequest().body?.utf8().orEmpty()
        assertTrue(body, body.contains("\"message\":\"m\""))
        assertFalse("空白 title 不得发送", body.contains("\"title\""))
        assertFalse(body.contains("case_id"))
        assertFalse(body.contains("contract_id"))
        assertFalse(body.contains("bot_id"))
    }

    @Test
    fun taskStatusGetsBySessionId() {
        server.enqueue(json("""{"session_id":"s-1","task_id":"t-1","task_state":"running","title":"T"}"""))
        val status = api.taskStatus("s-1")
        val req = server.takeRequest()
        assertEquals("GET", req.method)
        assertEquals("/api/v1/agent/tasks/s-1", req.url.encodedPath)
        assertEquals("running", status.taskState)
        assertEquals("t-1", status.taskId)
    }

    @Test
    fun cancelTaskDeletesAndParsesHonestRefusalReceipt() {
        server.enqueue(json("""{"success":false,"task_state":"running","message":"任务正在运行，暂不支持中途终止"}"""))
        val receipt = api.cancelTask("s-run")
        val req = server.takeRequest()
        assertEquals("DELETE", req.method)
        assertEquals("/api/v1/agent/tasks/s-run", req.url.encodedPath)
        assertFalse(receipt.success)
        assertEquals("running", receipt.taskState)
        assertEquals("任务正在运行，暂不支持中途终止", receipt.message)
    }

    @Test
    fun cancelTaskParsesSuccessReceipt() {
        server.enqueue(json("""{"success":true,"task_state":"cancelled","message":"已取消排队中的任务"}"""))
        val receipt = api.cancelTask("s-q")
        assertTrue(receipt.success)
        assertEquals("cancelled", receipt.taskState)
        assertEquals("已取消排队中的任务", receipt.message)
    }

    @Test
    fun listSubtasksParsesArrayAndClampsLimit() {
        server.enqueue(
            json(
                """[{"subtask_id":"st-1","kind":"research","status":"failed","label":"查类案",""" +
                    """"result_excerpt":"","tokens":123,"duration_ms":4500,"created_at":"2026-12-27T00:00:00Z","finished_at":""}]""",
            ),
        )
        val rows = api.listSubtasks("s-1", limit = 999)
        val req = server.takeRequest()
        assertEquals("GET", req.method)
        assertEquals("/api/v1/agent/sessions/s-1/subtasks", req.url.encodedPath)
        assertEquals("50", req.url.queryParameter("limit"))
        assertEquals(1, rows.size)
        val row = rows.single()
        assertEquals("st-1", row.subtaskId)
        assertEquals("failed", row.status)
        assertEquals("查类案", row.label)
        assertEquals(123L, row.tokens)
        assertEquals(4500L, row.durationMs)
    }

    @Test
    fun sessionBackgroundParsesItemsAndRunning() {
        val turnItem = """{"kind":"turn","id":"r1","label":"断线续跑","status":"running","agent":"pi"}"""
        server.enqueue(
            json("""{"session_id":"s-1","running":2,"items":[$turnItem,{"kind":"task","id":"t1"}]}"""),
        )
        val info = api.sessionBackground("s-1")
        assertEquals("/api/v1/agent/sessions/s-1/background", server.takeRequest().url.encodedPath)
        assertEquals("s-1", info.sessionId)
        assertEquals(2, info.running)
        assertEquals(2, info.items.size)
        assertEquals("turn", info.items[0].kind)
        assertEquals("pi", info.items[0].agent)
        assertEquals("task", info.items[1].kind)
    }

    // ── X5 用量 ────────────────────────────────────────────────────────

    @Test
    fun agentUsageParsesFullSummaryAndMissingFieldsFallbackToZero() {
        server.enqueue(
            json(
                """{"runs":5,"ok_runs":4,"error_runs":1,"cancelled_runs":0,"input_tokens":100,"output_tokens":200,""" +
                    """"total_tokens":300,"cache_read_tokens":50,"cache_write_tokens":10,"cache_hit_rate":0.25,""" +
                    """"tool_calls":7,"avg_duration_ms":900,"error_rate":0.2,"month_tokens":300,"budget_tokens":1000,"budget_warn":true}""",
            ),
        )
        val summary = api.agentUsage(days = 7)
        val req = server.takeRequest()
        assertEquals("/api/v1/agent/usage", req.url.encodedPath)
        assertEquals("7", req.url.queryParameter("days"))
        assertEquals(5, summary.runs)
        assertEquals(300L, summary.totalTokens)
        assertEquals(0.25, summary.cacheHitRate, 0.0001)
        assertTrue(summary.budgetWarn)

        // 仅必填字段的极简响应也能解析（宽松 DTO：可选字段全有默认值）
        server.enqueue(
            json(
                """{"runs":1,"ok_runs":1,"error_runs":0,"cancelled_runs":0,"input_tokens":1,"output_tokens":2,""" +
                    """"total_tokens":3,"tool_calls":0,"avg_duration_ms":0,"error_rate":0.0}""",
            ),
        )
        val minimal = api.agentUsage()
        assertEquals(3L, minimal.totalTokens)
        assertEquals(0L, minimal.monthTokens)
        assertFalse(minimal.budgetWarn)
    }

    @Test
    fun usageDailyAndByModelParseLooseDictRows() {
        server.enqueue(
            json(
                """[{"day":"2026-12-26","runs":2,"input_tokens":10,"output_tokens":20,"cache_read_tokens":3,""" +
                    """"cache_write_tokens":1,"errors":0,"future_field":"ignored"}]""",
            ),
        )
        val daily = api.usageDaily(days = 14)
        val dailyReq = server.takeRequest()
        assertEquals("/api/v1/agent/usage/daily", dailyReq.url.encodedPath)
        assertEquals("14", dailyReq.url.queryParameter("days"))
        assertEquals("2026-12-26", daily.single().day)
        assertEquals(10L, daily.single().inputTokens)
        assertEquals(20L, daily.single().outputTokens)

        // by-model 后端只回部分键（model/runs/input/output），缺 rate 等字段用默认值
        server.enqueue(json("""[{"model":"kimi-2.6","runs":3,"input_tokens":11,"output_tokens":22}]"""))
        val byModel = api.usageByModel(days = 30)
        assertEquals("/api/v1/agent/usage/by-model", server.takeRequest().url.encodedPath)
        assertEquals("kimi-2.6", byModel.single().model)
        assertEquals(3, byModel.single().runs)
        assertEquals(11L, byModel.single().inputTokens)
        assertEquals(0.0, byModel.single().cacheHitRate, 0.0001)
    }

    // ── X3 @ 引用 / 技能数据面 ──────────────────────────────────────────

    @Test
    fun caseFolderEntriesFlattensFoldersThenFilesAsCandidates() {
        server.enqueue(
            json(
                """{"browsable":true,"message":null,"path_display":"案件根","subpath":"" ,"parent_subpath":"",""" +
                    """"folders":[{"name":"证据","subpath":"证据"}],""" +
                    """"files":[{"name":"起诉状.pdf","subpath":"起诉状.pdf","size":1024,"modified_at":"2026-12-26T10:00:00Z"}]}""",
            ),
        )
        val page = api.caseFolderEntries(515, subpath = "证据/一审")
        val req = server.takeRequest()
        assertEquals("/api/v1/cases/515/folder-entries", req.url.encodedPath)
        assertEquals("证据/一审", req.url.queryParameter("subpath"))
        assertTrue(page.browsable)
        val candidates = page.candidates()
        assertEquals(listOf("folder", "document"), candidates.map { it.kind })
        assertEquals("证据", candidates[0].subpath)
        assertEquals("起诉状.pdf", candidates[1].name)
    }

    @Test
    fun contractFolderEntriesUsesContractPathAndNoQueryWhenRoot() {
        server.enqueue(json("""{"browsable":false,"message":"未绑定文件夹"}"""))
        val page = api.contractFolderEntries(477)
        val req = server.takeRequest()
        assertEquals("/api/v1/contracts/477/folder-entries", req.url.encodedPath)
        assertEquals(null, req.url.queryParameter("subpath"))
        assertFalse(page.browsable)
        assertEquals("未绑定文件夹", page.message)
        assertTrue(page.candidates().isEmpty())
    }

    @Test
    fun listSkillsParsesEnvelopeAndSelectableFilter() {
        val visible =
            """{"key":"contract-review","name":"contract-review","title":"合同审查",""" +
                """"description":"d","scope":"builtin","source":"builtin","enabled":true,""" +
                """"effective":true,"can_edit":false,"version":1}"""
        val shadowed =
            """{"key":"shadowed","name":"shadowed","title":"被遮蔽","description":"","scope":"team",""" +
                """"source":"team","enabled":true,"effective":false}"""
        val disabled =
            """{"key":"off","name":"off","title":"停用","description":"","scope":"lawyer",""" +
                """"source":"user","enabled":false,"effective":true}"""
        server.enqueue(json("""{"skills":[$visible,$shadowed,$disabled]}"""))
        val skills = api.listSkills(scope = "all")
        val req = server.takeRequest()
        assertEquals("/api/v1/agent/skills", req.url.encodedPath)
        assertEquals("all", req.url.queryParameter("scope"))
        assertEquals(3, skills.size)
        assertEquals("contract-review", skills[0].key)
        assertTrue(skills[0].selectable)
        assertFalse("被遮蔽的技能不可选", skills[1].selectable)
        assertFalse("停用的技能不可选", skills[2].selectable)
    }

    // ── 纯模型单测（TaskItem / TaskCenterModel / UsageSummary） ──────────

    @Test
    fun taskStateParseIsLenientAndCancelOnlyForQueued() {
        assertEquals(TaskItem.TaskState.Queued, TaskItem.TaskState.parse("QUEUED"))
        assertEquals(TaskItem.TaskState.Running, TaskItem.TaskState.parse(" running "))
        assertEquals(TaskItem.TaskState.Failed, TaskItem.TaskState.parse("failed"))
        assertEquals(TaskItem.TaskState.Unknown, TaskItem.TaskState.parse("blah"))
        assertEquals(TaskItem.TaskState.Unknown, TaskItem.TaskState.parse(null))

        val queued = TaskItem(sessionId = "s", state = TaskItem.TaskState.Queued)
        val running = TaskItem(sessionId = "s", state = TaskItem.TaskState.Running)
        val failed = TaskItem(sessionId = "s", state = TaskItem.TaskState.Failed, taskError = "模型超时")
        assertTrue(queued.supportsCancel)
        assertFalse("运行中不支持强停", running.supportsCancel)
        assertFalse(failed.supportsCancel)
        assertEquals("模型超时", failed.failureText)
        assertEquals(
            null,
            TaskItem(sessionId = "s", state = TaskItem.TaskState.Succeeded, taskError = "旧错").failureText,
        )
    }

    // ── R2 N-05：refresh 网络失败不得归一为 Unauthorized（会误登出） ──

    @Test
    fun refreshTransportFailurePropagatesTransportNotUnauthorized() {
        // 业务接口 401 → 需要刷新，但刷新请求在断网下失败（socket 断开）→ 必须抛 Transport。
        server.enqueue(MockResponse(code = 401, body = "expired"))
        server.enqueue(
            MockResponse.Builder()
                .onRequestStart(SocketEffect.CloseSocket())
                .build(),
        )
        val err = runCatching { api.pendingApprovals() }.exceptionOrNull()
        assertTrue("期望 Transport（不得判登录失效），实际 $err", err is ApiError.Transport)
        val first = server.takeRequest()
        assertEquals("/api/v1/agent/approvals/pending", first.url.encodedPath)
        // 刷新请求已发出（close socket 发生在服务端读请求前，录制的路径可能为空，故只数请求数）
        assertTrue("应已发起刷新请求", server.requestCount >= 2)
    }

    @Test
    fun refreshRejected401StillBecomesUnauthorized() {
        server.enqueue(MockResponse(code = 401, body = "expired"))
        server.enqueue(MockResponse(code = 401, body = "blacklisted"))
        val err = runCatching { api.pendingApprovals() }.exceptionOrNull()
        assertTrue("refresh 被拒 401 才是 Unauthorized，实际 $err", err is ApiError.Unauthorized)
    }

    @Test
    fun refreshHttp500PropagatesHttpNotUnauthorized() {
        server.enqueue(MockResponse(code = 401, body = "expired"))
        server.enqueue(MockResponse(code = 500, body = "boom"))
        val err = runCatching { api.pendingApprovals() }.exceptionOrNull()
        assertTrue("refresh 5xx 不得判登录失效，实际 $err", err is ApiError.Http)
        assertEquals(500, (err as ApiError.Http).status)
    }

    @Test
    fun usageSummaryDeserializesFromLenientJson() {
        val summary = FachuanJson.decodeFromString(
            UsageSummary.serializer(),
            """{"total_tokens":15,"runs":2}""",
        )
        assertEquals(15L, summary.totalTokens)
        assertEquals(2, summary.runs)
        assertEquals(0L, summary.inputTokens)
    }
}
