package top.xlaw.fachuan.core.sms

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
import top.xlaw.fachuan.core.net.ApiClient

class CourtSmsApiClientTest {
    private lateinit var server: MockWebServer

    @Before
    fun setUp() {
        server = MockWebServer()
        server.start()
    }

    @After
    fun tearDown() {
        server.close()
    }

    @Test
    fun submitCourtSmsPostsProvenanceAndDigitsWithBearerToken() {
        server.enqueue(
            MockResponse(
                code = 200,
                body = """{"success":true,"data":{"id":321,"status":"pending","created_at":"2026-12-26T06:00:00Z"}}""",
            ),
        )
        val baseUrl = server.url("/api/v1").toString().trimEnd('/')
        val store = InMemoryTokenStore().apply {
            save(TokenPair(access = "tok-access-1", refresh = "tok-refresh-1"))
        }
        val auth = AuthManager(store = store, baseUrl = baseUrl)
        val api = ApiClient(baseUrl = baseUrl, auth = auth)

        val resp = api.submitCourtSms(
            content = "【某法院】请查阅送达文书",
            receivedAtIso = "2026-12-26T06:00:00Z",
            sender = "12368",
            device = "Redmi-Test",
            digits = "0615",
        )

        assertTrue(resp.success)
        assertEquals(321, resp.data?.id)
        assertEquals("pending", resp.data?.status)

        val req = server.takeRequest()
        assertEquals("POST", req.method)
        assertEquals("/api/v1/automation/court-sms", req.target)
        assertEquals("Bearer tok-access-1", req.headers["Authorization"])
        val bodyText = req.body?.utf8().orEmpty()
        assertTrue(bodyText.contains(""""sender":"12368""""))
        assertTrue(bodyText.contains(""""device":"Redmi-Test""""))
        assertTrue(bodyText.contains(""""digits":"0615""""))
        assertTrue(bodyText.contains(""""source_channel":"device_forwarder""""))
    }
}
