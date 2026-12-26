package top.xlaw.fachuan.core.net

import mockwebserver3.MockResponse
import mockwebserver3.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Before
import org.junit.Test
import top.xlaw.fachuan.core.auth.AuthManager
import top.xlaw.fachuan.core.auth.InMemoryTokenStore
import top.xlaw.fachuan.core.model.AgentSpec
import top.xlaw.fachuan.core.model.RegenerateMode
import top.xlaw.fachuan.core.model.SSEFrame
import top.xlaw.fachuan.core.model.TokenPair

/** `ApiClient.regenerate`（N1）与 `cancelTool`（N4）的 MockWebServer 契约测试。 */
class ApiClientRegenerateCancelToolTest {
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

    private fun sseBody(vararg lines: String): String = lines.joinToString("\n") + "\n"

    @Test
    fun regeneratePostsBodyAndParsesSseFrames() {
        server.enqueue(
            MockResponse(
                code = 200,
                headers = okhttp3.Headers.Companion.headersOf("Content-Type", "text/event-stream"),
                body = sseBody(
                    "id: 1",
                    "data: {\"type\":\"meta\",\"session_id\":\"s1\",\"run_id\":\"r1\"}",
                    "",
                    "data: {\"type\":\"delta\",\"session_id\":\"s1\",\"content\":\"新答\"}",
                    "",
                    "id: 7",
                    "data: {\"type\":\"done\",\"session_id\":\"s1\",\"message_id\":12,\"finish_reason\":\"ok\"}",
                    "",
                ),
            ),
        )
        val frames = ArrayList<SSEFrame>()
        var callSeen = false
        api.regenerate(
            sessionId = "s1",
            fromMessageId = 10,
            mode = RegenerateMode.Regenerate,
            agents = listOf("pi"),
            onFrame = { frames.add(it) },
            onCall = { callSeen = true },
        )
        assertTrue("onCall 应收到 OkHttp Call", callSeen)
        val req = server.takeRequest()
        assertEquals("POST", req.method)
        assertEquals("/api/v1/agent/sessions/s1/regenerate", req.url.encodedPath)
        assertEquals("Bearer tok-access", req.headers["Authorization"])
        assertEquals("text/event-stream", req.headers["Accept"])
        val body = req.body?.utf8().orEmpty()
        assertTrue(body, body.contains("\"from_message_id\":10"))
        assertTrue(body, body.contains("\"mode\":\"regenerate\""))
        assertTrue(body, body.contains("\"agents\":[\"pi\"]"))
        assertEquals(listOf("meta", "delta", "done"), frames.map { it.event.type })
        assertEquals("新答", frames[1].event.content)
        assertEquals(7L, frames[2].id)
        assertEquals(12, frames[2].event.messageId)
    }

    @Test
    fun regenerateContinueOmitsAgentsWhenNotSpecified() {
        server.enqueue(
            MockResponse(
                code = 200,
                headers = okhttp3.Headers.Companion.headersOf("Content-Type", "text/event-stream"),
                body = sseBody(
                    "id: 2",
                    "data: {\"type\":\"done\",\"session_id\":\"s2\",\"message_id\":22,\"finish_reason\":\"ok\"}",
                    "",
                ),
            ),
        )
        val frames = ArrayList<SSEFrame>()
        api.regenerate(
            sessionId = "s2",
            fromMessageId = 21,
            mode = RegenerateMode.Continue,
            agents = emptyList(),
            onFrame = { frames.add(it) },
        )
        val body = server.takeRequest().body?.utf8().orEmpty()
        assertTrue(body.contains("\"from_message_id\":21"))
        assertTrue(body.contains("\"mode\":\"continue\""))
        assertFalse("空 agents 不得发送", body.contains("\"agents\""))
        assertEquals(22, frames.single().event.messageId)
    }

    @Test
    fun regenerateErrorFrameIsPassedThroughAsFrame() {
        server.enqueue(
            MockResponse(
                code = 200,
                headers = okhttp3.Headers.Companion.headersOf("Content-Type", "text/event-stream"),
                body = sseBody(
                    "data: {\"type\":\"error\",\"session_id\":\"s1\",\"code\":\"regenerate_target_missing\",\"message\":\"找不到这条消息或它对应的提问\"}",
                    "",
                ),
            ),
        )
        val frames = ArrayList<SSEFrame>()
        api.regenerate(
            sessionId = "s1",
            fromMessageId = 999,
            mode = RegenerateMode.Regenerate,
            agents = null,
            onFrame = { frames.add(it) },
        )
        assertEquals("error", frames.single().event.type)
        assertEquals("regenerate_target_missing", frames.single().event.code)
    }

    @Test
    fun regenerateHttp429CarriesRetryAfter() {
        server.enqueue(
            MockResponse(code = 429, headers = okhttp3.Headers.Companion.headersOf("Retry-After", "30"), body = "rl"),
        )
        try {
            api.regenerate("s1", 10, RegenerateMode.Regenerate, null, onFrame = {})
            fail("预期抛出 ApiError.Http")
        } catch (e: ApiError.Http) {
            assertEquals(429, e.status)
            assertEquals(30, e.retryAfterSeconds)
        }
    }

    @Test
    fun regenerate401RefreshesOnceAndReplays() {
        server.enqueue(MockResponse(code = 401, body = "expired"))
        server.enqueue(MockResponse(code = 200, body = """{"access":"tok-new","refresh":"tok-refresh-2"}"""))
        server.enqueue(
            MockResponse(
                code = 200,
                headers = okhttp3.Headers.Companion.headersOf("Content-Type", "text/event-stream"),
                body = sseBody(
                    "data: {\"type\":\"delta\",\"session_id\":\"s1\",\"content\":\"重放后\"}",
                    "",
                ),
            ),
        )
        val frames = ArrayList<SSEFrame>()
        api.regenerate("s1", 10, RegenerateMode.Regenerate, null, onFrame = { frames.add(it) })
        val first = server.takeRequest()
        val refresh = server.takeRequest()
        val replay = server.takeRequest()
        assertEquals("/api/v1/agent/sessions/s1/regenerate", first.url.encodedPath)
        assertEquals("/api/v1/token/refresh", refresh.url.encodedPath)
        assertEquals("Bearer tok-access", first.headers["Authorization"])
        assertEquals("Bearer tok-new", replay.headers["Authorization"])
        assertEquals("重放后", frames.single().event.content)
    }

    @Test
    fun cancelToolPostsEmptyJsonAndParsesReceipt() {
        server.enqueue(
            MockResponse(
                code = 200,
                body = """{"ok":true,"reason":"已请求取消，工具将在下一个检查点停下","tool_call_id":"call-7"}""",
            ),
        )
        val receipt = api.cancelTool("s1", "call-7")
        assertTrue(receipt.ok)
        assertEquals("call-7", receipt.toolCallId)
        assertTrue(receipt.reason.contains("已请求取消"))
        val req = server.takeRequest()
        assertEquals("POST", req.method)
        assertEquals("/api/v1/agent/sessions/s1/tools/call-7/cancel", req.url.encodedPath)
        assertEquals("Bearer tok-access", req.headers["Authorization"])
        assertEquals("{}", req.body?.utf8())
    }

    @Test
    fun cancelToolOkFalseIsNormalReceiptNotHttpError() {
        server.enqueue(
            MockResponse(
                code = 200,
                body = """{"ok":false,"reason":"该会话当前没有正在运行的一轮，没有可取消的工具","tool_call_id":"call-9"}""",
            ),
        )
        val receipt = api.cancelTool("s1", "call-9")
        assertFalse(receipt.ok)
        assertEquals("call-9", receipt.toolCallId)
        assertTrue(receipt.reason.contains("没有正在运行的一轮"))
    }

    @Test
    fun cancelToolEncodesToolCallIdSegment() {
        server.enqueue(MockResponse(code = 200, body = """{"ok":false,"reason":"x","tool_call_id":"a/b"}"""))
        api.cancelTool("s 1", "a/b")
        val req = server.takeRequest()
        // 路径段必须编码：s 1 → s%201，a/b → a%2Fb
        assertEquals("/api/v1/agent/sessions/s%201/tools/a%2Fb/cancel", req.url.encodedPath)
    }

    @Test
    fun cancelToolMissingFieldsDefaultSanely() {
        server.enqueue(MockResponse(code = 200, body = """{}"""))
        val receipt = api.cancelTool("s1", "c1")
        assertFalse(receipt.ok)
        assertEquals("", receipt.reason)
        assertEquals("", receipt.toolCallId)
    }

    @Test
    fun sendMessageStillParsesSseAfterRefactor() {
        server.enqueue(
            MockResponse(
                code = 200,
                headers = okhttp3.Headers.Companion.headersOf("Content-Type", "text/event-stream"),
                body = sseBody(
                    "data: {\"type\":\"delta\",\"session_id\":\"s1\",\"content\":\"旧路\"}",
                    "",
                ),
            ),
        )
        val frames = ArrayList<SSEFrame>()
        api.sendMessage(
            sessionId = "s1",
            message = "问题",
            agents = listOf(AgentSpec("pi")),
            idempotencyKey = "ikey-1",
            onFrame = { frames.add(it) },
        )
        val req = server.takeRequest()
        assertEquals("/api/v1/agent/sessions/s1/messages", req.url.encodedPath)
        val body = req.body?.utf8().orEmpty()
        assertTrue(body.contains("\"message\":\"问题\""))
        assertTrue(body.contains("\"idempotency_key\":\"ikey-1\""))
        assertEquals("旧路", frames.single().event.content)
        assertNotNull(req.headers["Accept"])
    }

    @Test
    fun regenerateEscapesSpecialCharactersInAgents() {
        server.enqueue(
            MockResponse(
                code = 200,
                headers = okhttp3.Headers.Companion.headersOf("Content-Type", "text/event-stream"),
                body = "",
            ),
        )
        api.regenerate("s1", 1, RegenerateMode.Regenerate, listOf("pi\"x"), onFrame = {})
        val body = server.takeRequest().body?.utf8().orEmpty()
        assertTrue(body, body.contains("\"agents\":[\"pi\\\"x\"]"))
    }
}
