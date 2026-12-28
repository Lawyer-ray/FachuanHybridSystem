package top.xlaw.fachuan.core.net

import mockwebserver3.MockResponse
import mockwebserver3.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import top.xlaw.fachuan.core.auth.AuthManager
import top.xlaw.fachuan.core.auth.InMemoryTokenStore
import top.xlaw.fachuan.core.model.SessionScope
import top.xlaw.fachuan.core.model.TokenPair

/** 专业 Bot 收件人选择契约（MockWebServer）：`GET /agent/bots` + `POST /agent/sessions` 的 `bot_id`。 */
class ApiClientBotsTest {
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

    @Test
    fun fetchBotsParsesBotListWithScopeAndBuiltinFlags() {
        server.enqueue(
            json(
                """[
                    {"bot_id":"bot-1","name":"合同审查专家","agent_kind":"pi","model":"kimi",
                     "scope_origin":"contract","scope_ref_id":18,"scope_title":"设备采购",
                     "approval_tier":"strict","skills":["contract-review"],"instructions":"逐条核对",
                     "is_builtin":true,"owner_id":3,"created_at":"2026-01-01T00:00:00Z",
                     "updated_at":"2026-01-02T00:00:00Z"},
                    {"bot_id":"bot-2","name":"通用助手","agent_kind":"claude","model":"",
                     "scope_origin":"global","scope_ref_id":null,"scope_title":"",
                     "approval_tier":"default","skills":[],"instructions":"",
                     "is_builtin":false,"owner_id":null,"created_at":"","updated_at":""}
                ]""",
            ),
        )
        val bots = api.fetchBots()
        val req = server.takeRequest()
        assertEquals("GET", req.method)
        assertEquals("/api/v1/agent/bots", req.url.encodedPath)
        assertEquals("Bearer tok-access", req.headers["Authorization"])
        assertEquals(2, bots.size)
        val first = bots[0]
        assertEquals("bot-1", first.botId)
        assertEquals("合同审查专家", first.name)
        assertEquals("pi", first.agentKind)
        assertEquals("kimi", first.model)
        assertEquals("contract", first.scopeOrigin)
        assertEquals(18, first.scopeRefId)
        assertEquals("设备采购", first.scopeTitle)
        assertEquals("strict", first.approvalTier)
        assertEquals(listOf("contract-review"), first.skills)
        assertEquals("逐条核对", first.instructions)
        assertTrue(first.isBuiltin)
        assertEquals(3, first.ownerId)
        val second = bots[1]
        assertEquals("claude", second.agentKind)
        assertEquals("global", second.scopeOrigin)
        assertNull(second.scopeRefId)
        assertFalse(second.isBuiltin)
        assertNull(second.ownerId)
    }

    @Test
    fun createSessionWithBotIdSendsBotIdKey() {
        server.enqueue(
            json("""{"session_id":"s-bot","title":"审查合同","bot_id":"bot-7","origin":"chat"}"""),
        )
        val session = api.createSession(
            title = "审查合同",
            agentKind = "pi",
            scope = SessionScope.chat,
            botId = "bot-7",
        )
        val req = server.takeRequest()
        assertEquals("POST", req.method)
        assertEquals("/api/v1/agent/sessions", req.url.encodedPath)
        val body = req.body?.utf8().orEmpty()
        assertTrue(body, body.contains("\"bot_id\":\"bot-7\""))
        assertTrue(body, body.contains("\"title\":\"审查合同\""))
        assertEquals("s-bot", session.sessionId)
        assertEquals("bot-7", session.botId)
    }

    @Test
    fun createSessionWithBotIdTrimsAndEscapes() {
        server.enqueue(json("""{"session_id":"s-trim","title":"t","bot_id":"bot-7"}"""))
        api.createSession(title = "t", agentKind = "pi", scope = SessionScope.chat, botId = "  bot-7  ")
        val body = server.takeRequest().body?.utf8().orEmpty()
        assertTrue(body, body.contains("\"bot_id\":\"bot-7\""))
    }

    @Test
    fun createSessionOmitsBotIdWhenNullBlankOrThreeArgCall() {
        server.enqueue(json("""{"session_id":"s1","title":"a"}"""))
        api.createSession(title = "a", agentKind = "pi", scope = SessionScope.chat, botId = null)
        var body = server.takeRequest().body?.utf8().orEmpty()
        assertFalse("null 不得发送 bot_id", body.contains("bot_id"))

        server.enqueue(json("""{"session_id":"s2","title":"b"}"""))
        api.createSession(title = "b", agentKind = "pi", scope = SessionScope.chat, botId = "   ")
        body = server.takeRequest().body?.utf8().orEmpty()
        assertFalse("空白不得发送 bot_id", body.contains("bot_id"))

        server.enqueue(json("""{"session_id":"s3","title":"c"}"""))
        api.createSession("c", "pi", SessionScope(SessionScope.Kind.Case, 5, "案件"))
        body = server.takeRequest().body?.utf8().orEmpty()
        assertFalse("三参调用不得发送 bot_id", body.contains("bot_id"))
        assertTrue(body, body.contains("\"case_id\":5"))
    }
}
