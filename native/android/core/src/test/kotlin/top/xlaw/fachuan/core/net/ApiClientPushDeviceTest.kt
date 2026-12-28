package top.xlaw.fachuan.core.net

import mockwebserver3.MockResponse
import mockwebserver3.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import top.xlaw.fachuan.core.auth.AuthManager
import top.xlaw.fachuan.core.auth.InMemoryTokenStore
import top.xlaw.fachuan.core.model.TokenPair

/** `ApiClient.registerPushDevice` / `revokePushDevice` 对后端 `/agent/devices/push`（PR #988）的契约测试。 */
class ApiClientPushDeviceTest {
    private lateinit var server: MockWebServer
    private lateinit var api: ApiClient

    private val endpoint = "https://ntfy.example.com/up/abcdef123456"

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
    fun registerPushDevicePostsSnakeCaseBodyAndParsesAck() {
        server.enqueue(MockResponse(code = 200, body = """{"ok":true}"""))
        val ack = api.registerPushDevice(
            token = endpoint,
            platform = "android",
            bundleId = "top.xlaw.fachuan.debug",
        )
        assertTrue(ack.ok)
        val req = server.takeRequest()
        assertEquals("POST", req.method)
        assertEquals("/api/v1/agent/devices/push", req.url.encodedPath)
        assertEquals("Bearer tok-access", req.headers["Authorization"])
        val body = req.body?.utf8().orEmpty()
        assertTrue(body, body.contains("\"token\":\"$endpoint\""))
        assertTrue(body, body.contains("\"platform\":\"android\""))
        assertTrue(body, body.contains("\"bundle_id\":\"top.xlaw.fachuan.debug\""))
        assertTrue(body, body.contains("\"bundle_id\":"))
    }

    @Test
    fun registerPushDeviceDefaultsToAndroidAndEmptyBundleId() {
        server.enqueue(MockResponse(code = 200, body = """{"ok":true}"""))
        api.registerPushDevice(token = "abcdefgh12345678")
        val body = server.takeRequest().body?.utf8().orEmpty()
        assertTrue(body, body.contains("\"platform\":\"android\""))
        assertTrue(body, body.contains("\"bundle_id\":\"\""))
    }

    @Test
    fun registerPushDeviceEscapesTokenSafely() {
        server.enqueue(MockResponse(code = 200, body = """{"ok":true}"""))
        api.registerPushDevice(token = "https://ntfy.example.com/up/a\"b\\c", platform = "android")
        val body = server.takeRequest().body?.utf8().orEmpty()
        assertTrue(body, body.contains("\\\"b\\\\c"))
        assertTrue(body, body.contains("\"platform\":\"android\""))
    }

    @Test
    fun registerPushDeviceTolerantOnEmptyObject() {
        server.enqueue(MockResponse(code = 200, body = """{}"""))
        assertTrue(api.registerPushDevice(token = "abcdefgh12345678").ok)
    }

    @Test
    fun registerPushDevice401RefreshesOnceAndReplays() {
        val baseUrl = server.url("/api/v1").toString().trimEnd('/')
        val tokens = InMemoryTokenStore().apply {
            save(TokenPair(access = "expired", refresh = "tok-refresh"))
        }
        val freshApi = ApiClient(baseUrl = baseUrl, auth = AuthManager(store = tokens, baseUrl = baseUrl))
        server.enqueue(MockResponse(code = 401, body = "expired"))
        server.enqueue(MockResponse(code = 200, body = """{"access":"fresh-access","refresh":"fresh-refresh"}"""))
        server.enqueue(MockResponse(code = 200, body = """{"ok":true}"""))
        val ack = freshApi.registerPushDevice(token = endpoint, platform = "android", bundleId = "top.xlaw.fachuan")
        assertTrue(ack.ok)
        val first = server.takeRequest()
        assertEquals("Bearer expired", first.headers["Authorization"])
        val refresh = server.takeRequest()
        assertTrue(refresh.url.encodedPath.contains("token"))
        val replay = server.takeRequest()
        assertEquals("Bearer fresh-access", replay.headers["Authorization"])
        assertEquals("/api/v1/agent/devices/push", replay.url.encodedPath)
        assertTrue(replay.body?.utf8().orEmpty().contains("\"token\":\"$endpoint\""))
    }

    @Test
    fun registerPushDeviceHttpErrorThrowsHttp() {
        server.enqueue(MockResponse(code = 422, body = """{"detail":"invalid"}"""))
        val error = runCatching { api.registerPushDevice(token = "short") }.exceptionOrNull()
        assertTrue(error is ApiError.Http)
        assertEquals(422, (error as ApiError.Http).status)
    }

    @Test
    fun revokePushDeviceDeletesTokenSegment() {
        server.enqueue(MockResponse(code = 200, body = """{"ok":true}"""))
        val ack = api.revokePushDevice(token = "a1b2c3d4e5f6")
        assertTrue(ack.ok)
        val req = server.takeRequest()
        assertEquals("DELETE", req.method)
        assertEquals("/api/v1/agent/devices/push/a1b2c3d4e5f6", req.url.encodedPath)
        assertEquals("Bearer tok-access", req.headers["Authorization"])
    }
}
