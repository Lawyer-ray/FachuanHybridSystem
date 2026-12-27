package top.xlaw.fachuan.core.net

import mockwebserver3.MockResponse
import mockwebserver3.MockWebServer
import okhttp3.Headers.Companion.headersOf
import okio.Buffer
import org.junit.After
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import top.xlaw.fachuan.core.auth.AuthManager
import top.xlaw.fachuan.core.auth.InMemoryTokenStore
import top.xlaw.fachuan.core.model.TokenPair

/** `ApiClient.downloadAttachment`（X4 历史附件预览）的 MockWebServer 契约测试。 */
class ApiClientAttachmentDownloadTest {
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
    fun downloadReturnsRawBinaryBytesNotJsonDecoded() {
        // 非 UTF-8 的二进制载荷（PDF 头 + 任意字节）必须原样返回，不走 JSON 解码
        val payload =
            byteArrayOf(
                '%'.code.toByte(),
                'P'.code.toByte(),
                'D'.code.toByte(),
                'F'.code.toByte(),
                0,
                0x89.toByte(),
                0xFF.toByte(),
            )
        server.enqueue(
            MockResponse.Builder()
                .code(200)
                .headers(headersOf("Content-Type", "application/octet-stream"))
                .body(Buffer().write(payload))
                .build(),
        )
        val out = api.downloadAttachment("s-1", "att-9")
        assertArrayEquals(payload, out)
        val req = server.takeRequest()
        assertEquals("GET", req.method)
        assertEquals("/api/v1/agent/sessions/s-1/attachments/att-9/download", req.url.encodedPath)
        assertEquals("Bearer tok-access", req.headers["Authorization"])
        assertEquals("application/octet-stream", req.headers["Accept"])
    }

    @Test
    fun downloadEncodesPathSegments() {
        server.enqueue(MockResponse.Builder().code(200).body("x").build())
        api.downloadAttachment("s/weird id", "att-1")
        val req = server.takeRequest()
        assertTrue(req.url.encodedPath, req.url.encodedPath.contains("s%2Fweird%20id"))
    }

    @Test
    fun download404BecomesHttpErrorWithStatus() {
        server.enqueue(MockResponse.Builder().code(404).body("文件不存在或已失效").build())
        val err = runCatching { api.downloadAttachment("s-1", "missing") }.exceptionOrNull()
        assertTrue("404 应映射 ApiError.Http，实际 $err", err is ApiError.Http)
        assertEquals(404, (err as ApiError.Http).status)
    }

    @Test
    fun download401RefreshesOnceAndReplays() {
        val payload = byteArrayOf(1, 2, 3, 4)
        server.enqueue(MockResponse.Builder().code(401).body("expired").build())
        server.enqueue(
            MockResponse.Builder().code(200).body("""{"access":"tok-new","refresh":"tok-refresh-2"}""").build(),
        )
        server.enqueue(MockResponse.Builder().code(200).body(Buffer().write(payload)).build())
        val out = api.downloadAttachment("s-1", "att-1")
        assertArrayEquals(payload, out)
        server.takeRequest()
        val refresh = server.takeRequest()
        assertEquals("/api/v1/token/refresh", refresh.url.encodedPath)
        val replay = server.takeRequest()
        assertEquals("Bearer tok-new", replay.headers["Authorization"])
    }
}
