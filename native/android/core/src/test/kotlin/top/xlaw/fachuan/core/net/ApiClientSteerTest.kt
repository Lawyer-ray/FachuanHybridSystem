package top.xlaw.fachuan.core.net

import mockwebserver3.MockResponse
import mockwebserver3.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Before
import org.junit.Test
import top.xlaw.fachuan.core.auth.AuthManager
import top.xlaw.fachuan.core.auth.InMemoryTokenStore
import top.xlaw.fachuan.core.model.TokenPair

/** `ApiClient.steer` / `followUp` / `clearQueue`（L2）的 MockWebServer 契约测试。 */
class ApiClientSteerTest {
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

    @Test
    fun steerPostsEscapedMessageAndParsesQueuedReceipt() {
        server.enqueue(MockResponse(code = 200, body = """{"success":true,"disposition":"queued"}"""))
        val receipt = api.steer("s1", "先看\"违约\"条款\n再看第2条")
        assertEquals(true, receipt.success)
        assertEquals("queued", receipt.disposition)
        val req = server.takeRequest()
        assertEquals("POST", req.method)
        assertEquals("/api/v1/agent/sessions/s1/steer", req.url.encodedPath)
        assertEquals("Bearer tok-access", req.headers["Authorization"])
        val body = req.body?.utf8().orEmpty()
        assertTrue(body, body.contains("\"message\":\"先看\\\"违约\\\"条款\\n再看第2条\""))
    }

    @Test
    fun followUpPostsToFollowUpPathAndParsesHandledReceipt() {
        server.enqueue(MockResponse(code = 200, body = """{"success":true,"disposition":"handled"}"""))
        val receipt = api.followUp("s-2", "追加一条")
        assertEquals(true, receipt.success)
        assertEquals("handled", receipt.disposition)
        val req = server.takeRequest()
        assertEquals("POST", req.method)
        assertEquals("/api/v1/agent/sessions/s-2/follow-up", req.url.encodedPath)
        assertTrue(req.body?.utf8().orEmpty().contains("\"message\":\"追加一条\""))
    }

    @Test
    fun steer409ThrowsHttpConflict() {
        server.enqueue(MockResponse(code = 409, body = """{"detail":"会话当前没有运行中的对话"}"""))
        try {
            api.steer("s1", "插话")
            fail("409 应抛 ApiError.Http")
        } catch (e: ApiError.Http) {
            assertEquals(409, e.status)
        }
    }

    @Test
    fun clearQueueDeletesQueueAndParsesMessages() {
        server.enqueue(MockResponse(code = 200, body = """{"success":true,"messages":["先看违约","再看看管辖"]}"""))
        val receipt = api.clearQueue("s-3")
        assertEquals(true, receipt.success)
        assertEquals(listOf("先看违约", "再看看管辖"), receipt.messages)
        val req = server.takeRequest()
        assertEquals("DELETE", req.method)
        assertEquals("/api/v1/agent/sessions/s-3/queue", req.url.encodedPath)
        assertEquals("Bearer tok-access", req.headers["Authorization"])
    }

    @Test
    fun clearQueueEmptyReceiptDefaults() {
        server.enqueue(MockResponse(code = 200, body = """{"success":true,"messages":[]}"""))
        val receipt = api.clearQueue("s-4")
        assertEquals(true, receipt.success)
        assertTrue(receipt.messages.isEmpty())
        assertEquals("DELETE", server.takeRequest().method)
    }

    @Test
    fun steer401RefreshesOnceAndReplays() {
        val baseUrl = server.url("/api/v1").toString().trimEnd('/')
        val tokens = InMemoryTokenStore().apply {
            save(TokenPair(access = "expired", refresh = "tok-refresh"))
        }
        val auth = AuthManager(store = tokens, baseUrl = baseUrl)
        api = ApiClient(baseUrl = baseUrl, auth = auth)
        server.enqueue(MockResponse(code = 401, body = "unauthorized"))
        server.enqueue(
            MockResponse(
                code = 200,
                body = """{"access":"fresh-access","refresh":"fresh-refresh"}""",
            ),
        )
        server.enqueue(MockResponse(code = 200, body = """{"success":true,"disposition":"handled"}"""))
        val receipt = api.steer("s-5", "插话")
        assertEquals("handled", receipt.disposition)
        val first = server.takeRequest()
        assertEquals("Bearer expired", first.headers["Authorization"])
        val refresh = server.takeRequest()
        assertTrue(refresh.url.encodedPath.contains("token"))
        val replay = server.takeRequest()
        assertEquals("Bearer fresh-access", replay.headers["Authorization"])
        assertEquals("/api/v1/agent/sessions/s-5/steer", replay.url.encodedPath)
    }
}
