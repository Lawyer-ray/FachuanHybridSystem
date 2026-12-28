package top.xlaw.fachuan.core.net

import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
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
import top.xlaw.fachuan.core.model.TokenPair

/** `ApiClient.submitUiActionResult` / `submitUiSnapshot`（D-21）的 MockWebServer 契约测试。 */
class ApiClientUiActionTest {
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
    fun submitUiActionResultPostsSnakeCaseBodyAndParsesReceipt() {
        server.enqueue(
            MockResponse(
                code = 200,
                body = """{"accepted":true,"success":true,"note":""}""",
            ),
        )
        val receipt = api.submitUiActionResult(
            callId = "call-abc",
            outcome = "aborted",
            code = "unsupported",
            detail = "原生端暂不直接执行该页面动作，可切到 Web 标签打开",
            observedLocation = "native",
        )
        assertTrue(receipt.accepted == true)
        assertTrue(receipt.success == true)
        assertEquals("", receipt.note)
        val req = server.takeRequest()
        assertEquals("POST", req.method)
        assertEquals("/api/v1/agent/ui-action-results", req.url.encodedPath)
        assertEquals("Bearer tok-access", req.headers["Authorization"])
        val body = req.body?.utf8().orEmpty()
        assertTrue(body, body.contains("\"call_id\":\"call-abc\""))
        assertTrue(body, body.contains("\"outcome\":\"aborted\""))
        assertTrue(body, body.contains("\"code\":\"unsupported\""))
        assertTrue(body, body.contains("\"observed_location\":\"native\""))
        assertTrue(body, body.contains("\"detail\":"))
    }

    @Test
    fun submitUiActionResultSuccessFalseIsNotError() {
        server.enqueue(
            MockResponse(
                code = 200,
                body = """{"accepted":true,"success":false,"note":"回执已记录，但等待方已超时"}""",
            ),
        )
        val receipt = api.submitUiActionResult("call-1", "ok")
        assertTrue(receipt.accepted == true)
        assertFalse("success=false 不是错误", receipt.success == true)
        assertEquals("回执已记录，但等待方已超时", receipt.note)
    }

    @Test
    fun submitUiActionResultTolerantOnMissingFields() {
        server.enqueue(MockResponse(code = 200, body = """{}"""))
        val receipt = api.submitUiActionResult("call-2", "error", code = "route_unreachable")
        assertNull(receipt.accepted)
        assertNull(receipt.success)
        assertNull(receipt.note)
    }

    @Test
    fun submitUiActionResult401RefreshesOnceAndReplays() {
        val baseUrl = server.url("/api/v1").toString().trimEnd('/')
        val tokens = InMemoryTokenStore().apply {
            save(TokenPair(access = "expired", refresh = "tok-refresh"))
        }
        val freshApi = ApiClient(baseUrl = baseUrl, auth = AuthManager(store = tokens, baseUrl = baseUrl))
        server.enqueue(MockResponse(code = 401, body = "expired"))
        server.enqueue(MockResponse(code = 200, body = """{"access":"fresh-access","refresh":"fresh-refresh"}"""))
        server.enqueue(MockResponse(code = 200, body = """{"accepted":true,"success":true}"""))
        val receipt = freshApi.submitUiActionResult("call-3", "ok")
        assertTrue(receipt.success == true)
        val first = server.takeRequest()
        assertEquals("Bearer expired", first.headers["Authorization"])
        val refresh = server.takeRequest()
        assertTrue(refresh.url.encodedPath.contains("token"))
        val replay = server.takeRequest()
        assertEquals("Bearer fresh-access", replay.headers["Authorization"])
        assertEquals("/api/v1/agent/ui-action-results", replay.url.encodedPath)
    }

    @Test
    fun submitUiSnapshotPostsSnakeCaseFieldsAndParsesReceipt() {
        server.enqueue(
            MockResponse(
                code = 200,
                body = """{"accepted":true,"success":true,"note":""}""",
            ),
        )
        val receipt = api.submitUiSnapshot(
            requestId = "req-1",
            state = buildJsonObject { put("tab", JsonPrimitive("web")) },
            route = "native",
            note = "原生端无页面状态",
            availableActions = listOf("ui_copilot_open"),
            blockedActions = listOf("ui_print"),
            privateState = buildJsonObject { put("draft", JsonPrimitive("x")) },
        )
        assertTrue(receipt.accepted == true)
        assertTrue(receipt.success == true)
        val req = server.takeRequest()
        assertEquals("POST", req.method)
        assertEquals("/api/v1/agent/ui-snapshots/req-1", req.url.encodedPath)
        assertEquals("Bearer tok-access", req.headers["Authorization"])
        val body = req.body?.utf8().orEmpty()
        assertTrue(body, body.contains("\"state\":{\"tab\":\"web\"}"))
        assertTrue(body, body.contains("\"route\":\"native\""))
        assertTrue(body, body.contains("\"note\":\"原生端无页面状态\""))
        assertTrue(body, body.contains("\"available_actions\":[\"ui_copilot_open\"]"))
        assertTrue(body, body.contains("\"blocked_actions\":[\"ui_print\"]"))
        assertTrue(body, body.contains("\"private_state\":{\"draft\":\"x\"}"))
    }

    @Test
    fun submitUiSnapshotDefaultsEmitEmptyMapsAndLists() {
        server.enqueue(MockResponse(code = 200, body = """{"accepted":true,"success":false,"note":"超时"}"""))
        val receipt = api.submitUiSnapshot("req-2")
        assertFalse(receipt.success == true)
        val body = server.takeRequest().body?.utf8().orEmpty()
        assertTrue(body, body.contains("\"state\":{}"))
        assertTrue(body, body.contains("\"available_actions\":[]"))
        assertTrue(body, body.contains("\"blocked_actions\":[]"))
        assertTrue(body, body.contains("\"private_state\":{}"))
    }

    @Test
    fun submitUiSnapshotEncodesRequestIdSegment() {
        server.enqueue(MockResponse(code = 200, body = """{"accepted":true,"success":true}"""))
        api.submitUiSnapshot("req/../x y")
        val req = server.takeRequest()
        assertEquals("/api/v1/agent/ui-snapshots/req%2F..%2Fx%20y", req.url.encodedPath)
    }

    @Test
    fun submitUiSnapshot401RefreshesOnceAndReplays() {
        val baseUrl = server.url("/api/v1").toString().trimEnd('/')
        val tokens = InMemoryTokenStore().apply {
            save(TokenPair(access = "expired", refresh = "tok-refresh"))
        }
        val freshApi = ApiClient(baseUrl = baseUrl, auth = AuthManager(store = tokens, baseUrl = baseUrl))
        server.enqueue(MockResponse(code = 401, body = "expired"))
        server.enqueue(MockResponse(code = 200, body = """{"access":"fresh-access","refresh":"fresh-refresh"}"""))
        server.enqueue(MockResponse(code = 200, body = """{"accepted":true,"success":true}"""))
        val receipt = freshApi.submitUiSnapshot("req-3")
        assertTrue(receipt.success == true)
        assertEquals("Bearer expired", server.takeRequest().headers["Authorization"])
        assertTrue(server.takeRequest().url.encodedPath.contains("token"))
        val replay = server.takeRequest()
        assertEquals("Bearer fresh-access", replay.headers["Authorization"])
        assertEquals("/api/v1/agent/ui-snapshots/req-3", replay.url.encodedPath)
    }
}
