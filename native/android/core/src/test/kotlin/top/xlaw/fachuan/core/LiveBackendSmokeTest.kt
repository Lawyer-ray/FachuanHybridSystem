package top.xlaw.fachuan.core

import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Test
import top.xlaw.fachuan.core.auth.AuthManager
import top.xlaw.fachuan.core.auth.InMemoryTokenStore
import top.xlaw.fachuan.core.model.AgentSpec
import top.xlaw.fachuan.core.model.SendMode
import top.xlaw.fachuan.core.model.SessionScope
import top.xlaw.fachuan.core.net.ApiClient
import top.xlaw.fachuan.core.state.DraftBook
import top.xlaw.fachuan.core.state.InMemoryDraftStorage
import top.xlaw.fachuan.core.stream.OutgoingBuilder
import top.xlaw.fachuan.core.stream.StreamAccumulator

/**
 * 真后端联调 smoke（只在设置环境变量 `FACHUAN_LIVE_BASE_URL` 时运行；默认 skip 保持 CI 离线）。
 *
 * 运行：
 *   FACHUAN_LIVE_BASE_URL=http://127.0.0.1:8002/api/v1 \
 *   FACHUAN_LIVE_USERNAME=... FACHUAN_LIVE_PASSWORD=... \
 *   ./gradlew :core:test --tests '*LiveBackendSmokeTest*'
 *
 * 覆盖主流程：登录 → /organization/me → backends → 会话 CRUD → 历史 → 真实 SSE 发送 →
 * done 确认（message_id > 0、finish_reason=ok）→ 历史里能看到刚发的消息 → 删除。
 */
class LiveBackendSmokeTest {
    private val baseUrl: String? = System.getenv("FACHUAN_LIVE_BASE_URL")?.takeIf { it.isNotBlank() }
    private val username: String? = System.getenv("FACHUAN_LIVE_USERNAME")
    private val password: String? = System.getenv("FACHUAN_LIVE_PASSWORD")

    private fun requireLive() {
        assumeTrue("FACHUAN_LIVE_BASE_URL 未设置，跳过真后端联调", baseUrl != null)
        assumeTrue("FACHUAN_LIVE_USERNAME/PASSWORD 未设置，跳过", !username.isNullOrBlank() && !password.isNullOrBlank())
    }

    @Test
    fun loginAndSessionCrudAgainstRealBackend() = runBlocking {
        requireLive()
        val auth = AuthManager(InMemoryTokenStore(), baseUrl!!)
        val user = auth.login(username!!, password!!)
        assertNotNull("登录应返回用户", user.username)
        assertTrue(auth.currentTokens() != null)

        val api = ApiClient(baseUrl, auth)
        val backends = api.fetchBackends()
        assertTrue("backends 应非空", backends.isNotEmpty())
        assertTrue("backend 应有 thinking_levels", backends.any { !it.thinkingLevels.isNullOrEmpty() })

        val created = api.createSession("android-core-smoke", "pydantic-ai", SessionScope.chat)
        assertTrue(created.sessionId.isNotBlank())
        try {
            val renamed = api.renameSession(created.sessionId, "android-core-smoke-renamed")
            assertEquals("android-core-smoke-renamed", renamed.title)

            val history = api.fetchHistory(created.sessionId, limit = 10)
            assertTrue("新会话历史应为空", history.isEmpty())

            val stats = api.sessionStats(created.sessionId)
            assertTrue(stats.inputTokens >= 0)

            val pendingA = api.pendingApprovals()
            assertNotNull(pendingA)
            val pendingQ = api.pendingQuestions()
            assertNotNull(pendingQ)
        } finally {
            api.deleteSession(created.sessionId)
        }
    }

    @Test
    fun realSseSendAndDoneConfirmation() = runBlocking {
        requireLive()
        val auth = AuthManager(InMemoryTokenStore(), baseUrl!!)
        auth.login(username!!, password!!)
        val api = ApiClient(baseUrl, auth)

        val session = api.createSession("android-sse-smoke", "pydantic-ai", SessionScope.chat)
        try {
            // 用 AppSessionStore 同一套发送链路：DraftBook.stage → OutgoingBuilder.message → SSE
            val book = DraftBook("acct-smoke", InMemoryDraftStorage())
            val scope = SessionScope.chat
            book.select(top.xlaw.fachuan.core.model.DraftKey.local("acct-smoke", scope, "l1"), scope)
            book.edit(book.owner) { it.copy(text = "请只回复两个字：收到") }
            val snapshot = OutgoingBuilder.snapshot(
                book.current,
                scope,
                listOf(AgentSpec("pydantic-ai")),
                SendMode.Message,
            )
            book.stage(snapshot)
            val body = OutgoingBuilder.message(snapshot, emptyMap())

            val frames = ArrayList<Pair<Long?, top.xlaw.fachuan.core.model.AgentStreamEvent>>()
            api.sendMessage(
                sessionId = session.sessionId,
                message = body,
                agents = listOf(AgentSpec("pydantic-ai")),
                idempotencyKey = snapshot.idempotencyKey,
                onFrame = { f -> frames.add(f.id to f.event) },
            )
            val types = frames.map { it.second.type }
            assertTrue("应收到 meta: $types", types.contains("meta"))
            assertTrue("应收到 delta: $types", types.contains("delta"))
            assertTrue("应收到 done: $types", types.contains("done"))
            val done = frames.first { it.second.type == "done" }.second
            assertEquals("ok", done.finishReason)
            assertTrue("done.messageId > 0", (done.messageId ?: 0) > 0)

            // 转录归并（同一套 StreamAccumulator）
            var msgs =
                listOf(
                    top.xlaw.fachuan.core.model.CopilotMessage(
                        id = "a1",
                        role = top.xlaw.fachuan.core.model.ChatRole.Assistant,
                        streaming = true,
                        agentKind = "pydantic-ai",
                    ),
                )
            for ((_, ev) in frames) {
                msgs = StreamAccumulator.apply(ev, msgs, emptyList(), emptyList()).messages
            }
            assertTrue("助手气泡应有正文", msgs[0].content.isNotBlank())
            assertEquals(done.messageId, msgs[0].serverId)

            // 历史里能看到刚发的消息
            val history = api.fetchHistory(session.sessionId, limit = 10)
            assertTrue("历史应含 user+assistant", history.size >= 2)
            assertTrue("历史中有助手正文", history.any { it.role == "assistant" && it.content.isNotBlank() })
        } finally {
            api.deleteSession(session.sessionId)
        }
    }
}
