package top.xlaw.fachuan.core.auth

import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.runBlocking
import mockwebserver3.MockResponse
import mockwebserver3.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import top.xlaw.fachuan.core.model.TokenPair
import top.xlaw.fachuan.core.net.ApiError
import java.util.Base64

class AuthManagerTest {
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

    private fun jwtWithExp(expSeconds: Long): String {
        val header = Base64.getUrlEncoder().withoutPadding().encodeToString("""{"alg":"HS256"}""".toByteArray())
        val payload = Base64.getUrlEncoder().withoutPadding().encodeToString("""{"exp":$expSeconds}""".toByteArray())
        return "$header.$payload.sig"
    }

    @Test
    fun jwtExpiryBoundary() {
        val now = 1_000_000L
        assertTrue(JwtExpiry.isExpired(jwtWithExp(now + 29), now))
        assertTrue(!JwtExpiry.isExpired(jwtWithExp(now + 31), now))
        assertTrue(!JwtExpiry.isExpired("not-a-jwt", now))
    }

    @Test
    fun loginPersistsAndCallsMe() = runBlocking {
        val access = jwtWithExp(System.currentTimeMillis() / 1000 + 3600)
        server.enqueue(MockResponse(code = 200, body = """{"access":"$access","refresh":"r1","username":"lawyer1"}"""))
        server.enqueue(MockResponse(code = 200, body = """{"id":7,"username":"lawyer1","real_name":"张三"}"""))
        val store = InMemoryTokenStore()
        val notifications = ArrayList<TokenPair?>()
        val auth =
            AuthManager(store, server.url("/api/v1").toString().trimEnd('/'), tokenChangeHandler = {
                notifications.add(it)
            })
        val user = auth.login("lawyer1", "pw")
        assertEquals(7, user.id)
        assertEquals("r1", store.load()?.refresh)
        assertEquals(1, notifications.size)
        assertEquals("/api/v1/token/pair", server.takeRequest().url.encodedPath)
        assertEquals("/api/v1/organization/me", server.takeRequest().url.encodedPath)
    }

    @Test
    fun loginMeFailureFallsBackToTemporaryIdentity() = runBlocking {
        val access = jwtWithExp(System.currentTimeMillis() / 1000 + 3600)
        server.enqueue(MockResponse(code = 200, body = """{"access":"$access","refresh":"r1","username":"lawyer1"}"""))
        server.enqueue(MockResponse(code = 500, body = "boom"))
        val auth = AuthManager(InMemoryTokenStore(), server.url("/api/v1").toString().trimEnd('/'))
        val user = auth.login("lawyer1", "pw")
        assertEquals("lawyer1", user.username)
        assertNull(user.id)
    }

    @Test
    fun singleFlightRefreshSharesOneRequest() = runBlocking {
        val oldAccess = jwtWithExp(System.currentTimeMillis() / 1000 - 10)
        val newAccess = jwtWithExp(System.currentTimeMillis() / 1000 + 3600)
        val store = InMemoryTokenStore(TokenPair(oldAccess, "r1"))
        server.enqueue(MockResponse(code = 200, body = """{"access":"$newAccess","refresh":"r2"}"""))
        val auth = AuthManager(store, server.url("/api/v1").toString().trimEnd('/'))
        val results = (1..5).map { async { auth.refreshTokens() } }.awaitAll()
        assertEquals(1, server.requestCount)
        assertTrue(results.all { it.access == newAccess && it.refresh == "r2" })
        assertEquals("r2", store.load()?.refresh)
    }

    @Test
    fun refresh401ClearsOnlyWhenSameFailedRefresh() = runBlocking {
        val oldAccess = jwtWithExp(System.currentTimeMillis() / 1000 - 10)
        val store = InMemoryTokenStore(TokenPair(oldAccess, "bad-refresh"))
        server.enqueue(MockResponse(code = 401, body = "blacklisted"))
        val auth = AuthManager(store, server.url("/api/v1").toString().trimEnd('/'))
        try {
            auth.refreshTokens()
        } catch (_: ApiError.Unauthorized) {
        }
        assertNull(store.load())
        assertNull(auth.currentTokens())
    }

    @Test
    fun refreshResultDroppedIfEpochChangedDuringRequest() = runBlocking {
        val oldAccess = jwtWithExp(System.currentTimeMillis() / 1000 - 10)
        val newAccess = jwtWithExp(System.currentTimeMillis() / 1000 + 3600)
        val store = InMemoryTokenStore(TokenPair(oldAccess, "r1"))
        server.enqueue(MockResponse(code = 200, body = """{"access":"$newAccess","refresh":"r2"}"""))
        val auth = AuthManager(store, server.url("/api/v1").toString().trimEnd('/'))
        val job = async { runCatching { auth.refreshTokens() } }
        auth.clear()
        val result = job.await()
        assertTrue(result.isFailure)
        assertNull(store.load())
        assertNull(auth.currentTokens())
    }

    @Test
    fun saveIncrementsEpochAndPersists() = runBlocking {
        val store = InMemoryTokenStore()
        val auth = AuthManager(store, server.url("/api/v1").toString().trimEnd('/'))
        val before = auth.currentEpoch
        auth.save(TokenPair("a", "b"))
        assertEquals(before + 1, auth.currentEpoch)
        assertNotNull(auth.currentTokens())
        assertEquals("b", store.load()?.refresh)
    }

    @Test
    fun storeWriteFailureKeepsMemoryFallback() = runBlocking {
        val access = jwtWithExp(System.currentTimeMillis() / 1000 + 3600)
        val failing = object : TokenStore {
            var fail = false
            private var saved: TokenPair? = null
            override fun load(): TokenPair? = saved
            override fun save(tokens: TokenPair) {
                if (fail) throw RuntimeException("disk full")
                saved = tokens
            }
            override fun clear() {
                saved = null
            }
        }
        server.enqueue(MockResponse(code = 200, body = """{"access":"$access","refresh":"r1","username":"u"}"""))
        server.enqueue(MockResponse(code = 200, body = """{"username":"u"}"""))
        failing.fail = true
        val auth = AuthManager(failing, server.url("/api/v1").toString().trimEnd('/'))
        auth.login("u", "p")
        assertEquals("r1", auth.currentTokens()?.refresh)
        assertEquals("r1", auth.refreshToken())
    }
}
