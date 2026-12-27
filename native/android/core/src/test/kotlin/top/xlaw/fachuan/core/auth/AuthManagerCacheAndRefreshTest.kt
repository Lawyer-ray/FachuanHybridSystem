package top.xlaw.fachuan.core.auth

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import mockwebserver3.MockResponse
import mockwebserver3.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import top.xlaw.fachuan.core.model.TokenPair
import top.xlaw.fachuan.core.net.ApiError
import top.xlaw.fachuan.core.security.CryptoUnavailableException
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger

/**
 * AuthManager 性能与正确性单测（对应 QUALITY Top #4 / P1 onResponse 泄漏 & 主线程读 body、AUDIT D-13）：
 * - token 内存常驻：首次 load 后不再读盘（`currentTokens()` 不再每次 Keystore 解密）；
 * - save/clear/persist 同步更新内存，落库失败保留内存副本并优先读它；
 * - 429/408/5xx 保留凭证并透传 `retryAfterSeconds`，仅 401/明确 403 无效才清凭证；
 * - joiner 取消抛 `ApiError.Cancelled`；save/clear 取消在飞 refresh 时真正 cancel HTTP，旧结果不覆盖新凭证；
 * - 并发 401 单飞只发一次请求、只清一次凭证。
 */
class AuthManagerCacheAndRefreshTest {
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

    private fun baseUrl(): String = server.url("/api/v1").toString().trimEnd('/')

    private class CountingTokenStore(initial: TokenPair? = null) : TokenStore {
        @Volatile
        var saved: TokenPair? = initial
        val loads = AtomicInteger(0)
        val saves = AtomicInteger(0)
        val clears = AtomicInteger(0)

        @Volatile
        var failSave = false

        override fun load(): TokenPair? {
            loads.incrementAndGet()
            return saved
        }

        override fun save(tokens: TokenPair) {
            saves.incrementAndGet()
            if (failSave) throw RuntimeException("disk full")
            saved = tokens
        }

        override fun clear() {
            clears.incrementAndGet()
            saved = null
        }
    }

    private fun jwtExpired(): String {
        val header = java.util.Base64.getUrlEncoder().withoutPadding().encodeToString(
            """{"alg":"HS256"}""".toByteArray(),
        )
        val exp = System.currentTimeMillis() / 1000 - 3600
        val payload = java.util.Base64.getUrlEncoder().withoutPadding().encodeToString("""{"exp":$exp}""".toByteArray())
        return "$header.$payload.sig"
    }

    // ── Token 内存常驻（性能 P0） ───────────────────────────────────────

    @Test
    fun currentTokensLoadsFromStoreOnlyOnce() {
        val store = CountingTokenStore(TokenPair("access-cached", "refresh-cached"))
        val auth = AuthManager(store, "http://127.0.0.1:1/api/v1")

        assertEquals("refresh-cached", auth.currentTokens()?.refresh)
        assertEquals(1, store.loads.get())

        repeat(100) {
            assertEquals("refresh-cached", auth.currentTokens()?.refresh)
            assertEquals("refresh-cached", auth.refreshToken())
            assertEquals("access-cached", auth.accessToken())
        }
        // 100 次调用仍然只读盘一次
        assertEquals(1, store.loads.get())
    }

    @Test
    fun cachedNullIsRememberedWithoutRepeatedLoading() {
        val store = CountingTokenStore(null)
        val auth = AuthManager(store, "http://127.0.0.1:1/api/v1")
        repeat(10) { assertNull(auth.currentTokens()) }
        assertEquals(1, store.loads.get())
    }

    @Test
    fun saveUpdatesMemoryWithoutReadingStoreAndDoesNotReloadAfterClear() = runBlocking {
        val store = CountingTokenStore(null)
        val auth = AuthManager(store, "http://127.0.0.1:1/api/v1")
        assertNull(auth.currentTokens())
        assertEquals(1, store.loads.get())

        auth.save(TokenPair("a1", "r1"))
        assertEquals("r1", auth.currentTokens()?.refresh)
        assertEquals("r1", store.saved?.refresh)
        assertEquals(1, store.loads.get()) // save 不再读盘

        auth.clear()
        assertNull(auth.currentTokens())
        assertNull(store.saved)
        assertEquals(1, store.loads.get()) // clear 后也不再读盘
        assertEquals(1, store.clears.get())
    }

    @Test
    fun persistFailureKeepsMemoryCopyAndPrefersItOverStaleStore() = runBlocking {
        val stale = TokenPair("old-access", "old-refresh")
        val store = CountingTokenStore(stale)
        val auth = AuthManager(store, "http://127.0.0.1:1/api/v1")
        // 先读一次缓存旧值
        assertEquals("old-refresh", auth.currentTokens()?.refresh)
        assertEquals(1, store.loads.get())

        store.failSave = true
        auth.save(TokenPair("new-access", "new-refresh"))

        // 落盘失败：内存副本必须优先于内存缓存与磁盘旧值
        assertEquals("new-refresh", auth.currentTokens()?.refresh)
        assertEquals("new-refresh", auth.refreshToken())
        assertEquals("old-refresh", store.saved?.refresh)
        assertEquals(1, store.loads.get())
    }

    @Test
    fun persistSuccessAfterFailureClearsMemoryFallback() = runBlocking {
        val store = CountingTokenStore(TokenPair("a0", "r0"))
        val auth = AuthManager(store, "http://127.0.0.1:1/api/v1")
        assertEquals("r0", auth.currentTokens()?.refresh)
        assertEquals(1, store.loads.get())
        store.failSave = true
        auth.save(TokenPair("a1", "r1"))
        assertEquals("r1", auth.currentTokens()?.refresh)

        store.failSave = false
        auth.save(TokenPair("a2", "r2"))
        assertEquals("r2", auth.currentTokens()?.refresh)
        assertEquals("r2", store.saved?.refresh)
        assertEquals(1, store.loads.get())
    }

    @Test
    fun storeCallsRunOffCallerThreadOnIoDispatcher() = runBlocking {
        val callerThread = Thread.currentThread().name
        val threads = mutableListOf<String>()
        val store = object : TokenStore {
            @Volatile
            var saved: TokenPair? = TokenPair("a0", "r0")
            override fun load(): TokenPair? {
                synchronized(threads) { threads.add("load@" + Thread.currentThread().name) }
                return saved
            }

            override fun save(tokens: TokenPair) {
                synchronized(threads) { threads.add("save@" + Thread.currentThread().name) }
                saved = tokens
            }

            override fun clear() {
                synchronized(threads) { threads.add("clear@" + Thread.currentThread().name) }
                saved = null
            }
        }
        server.enqueue(MockResponse(code = 429, body = "rl"))
        val auth = AuthManager(store, baseUrl())
        // refreshTokens 内首次读取凭证在 IO 线程
        val ignored = runCatching { auth.refreshTokens() }
        assertEquals(true, ignored.isFailure)
        auth.save(TokenPair("a1", "r1"))
        auth.clear()

        val ops = threads.map { it.substringBefore('@') }
        assertTrue("应覆盖 load/save/clear：$threads", ops.containsAll(listOf("load", "save", "clear")))
        assertTrue(
            "store 调用不应阻塞在调用方线程（$callerThread）：$threads",
            threads.none { it.endsWith("@$callerThread") },
        )
    }

    // ── 429/408/5xx 不清凭证（P1） ─────────────────────────────────────

    @Test
    fun refresh429KeepsCredentialsAndPropagatesRetryAfter() = runBlocking {
        val store = InMemoryTokenStore(TokenPair("old-access", "r1"))
        val notifications = ArrayList<TokenPair?>()
        server.enqueue(
            MockResponse.Builder()
                .code(429)
                .addHeader("Retry-After", "17")
                .body("""{"detail":"too many requests","code":"RATE_LIMITED"}""")
                .build(),
        )
        val auth = AuthManager(store, baseUrl(), tokenChangeHandler = { notifications.add(it) })

        val error = runCatching { auth.refreshTokens() }.exceptionOrNull()

        assertTrue("实际错误：$error", error is ApiError.Http)
        error as ApiError.Http
        assertEquals(429, error.status)
        assertEquals(17, error.retryAfterSeconds)
        assertEquals("r1", auth.currentTokens()?.refresh)
        assertEquals("r1", store.load()?.refresh)
        assertTrue(notifications.isEmpty())
        assertEquals(1, server.requestCount)
    }

    @Test
    fun refresh500And408KeepCredentials() = runBlocking {
        val store = InMemoryTokenStore(TokenPair("old-access", "r1"))
        // OkHttp 默认会对 408 自动重试一次（MockWebServer 队列耗尽会挂到 readTimeout）；
        // 这里关闭连接失败重试，精确验证「收到 408 时保留凭证并原样抛出」。
        val client = AuthManager.defaultClient().newBuilder().retryOnConnectionFailure(false).build()
        val auth = AuthManager(store, baseUrl(), client = client)
        server.enqueue(MockResponse(code = 500, body = "boom"))
        server.enqueue(MockResponse(code = 408, body = "timeout"))

        val e500 = runCatching { auth.refreshTokens() }.exceptionOrNull()
        assertTrue(e500 is ApiError.Http)
        assertEquals(500, (e500 as ApiError.Http).status)
        assertEquals("r1", store.load()?.refresh)
        assertEquals("r1", auth.currentTokens()?.refresh)

        val e408 = runCatching { auth.refreshTokens() }.exceptionOrNull()
        assertTrue(e408 is ApiError.Http)
        assertEquals(408, (e408 as ApiError.Http).status)
        assertEquals("r1", store.load()?.refresh)
        assertEquals("r1", auth.currentTokens()?.refresh)
    }

    @Test
    fun refresh401ClearsCredentialsAndNotifiesOnce() = runBlocking {
        val store = InMemoryTokenStore(TokenPair("old-access", "bad-refresh"))
        val notifications = ArrayList<TokenPair?>()
        server.enqueue(MockResponse(code = 401, body = "blacklisted"))
        val auth = AuthManager(store, baseUrl(), tokenChangeHandler = { notifications.add(it) })
        // 预热内存缓存，确认清号也会清掉缓存
        assertEquals("bad-refresh", auth.currentTokens()?.refresh)

        val error = runCatching { auth.refreshTokens() }.exceptionOrNull()

        assertTrue(error is ApiError.Unauthorized)
        assertNull(store.load())
        assertNull(auth.currentTokens())
        assertEquals(listOf<TokenPair?>(null), notifications)
    }

    @Test
    fun refresh403GenericPermissionDeniedKeepsCredentials() = runBlocking {
        val store = InMemoryTokenStore(TokenPair("old-access", "r1"))
        server.enqueue(MockResponse(code = 403, body = """{"code":"PERMISSION_DENIED","message":"无权限访问"}"""))
        val auth = AuthManager(store, baseUrl())

        val error = runCatching { auth.refreshTokens() }.exceptionOrNull()

        assertTrue(error is ApiError.Http)
        assertEquals(403, (error as ApiError.Http).status)
        assertEquals("r1", store.load()?.refresh)
        assertEquals("r1", auth.currentTokens()?.refresh)
    }

    @Test
    fun refresh403ExplicitInvalidTokenClearsCredentials() = runBlocking {
        val store = InMemoryTokenStore(TokenPair("old-access", "r1"))
        server.enqueue(MockResponse(code = 403, body = """{"code":"INVALID_TOKEN","message":"令牌无效或已过期"}"""))
        val auth = AuthManager(store, baseUrl())

        val error = runCatching { auth.refreshTokens() }.exceptionOrNull()

        assertTrue(error is ApiError.Unauthorized)
        assertNull(store.load())
        assertNull(auth.currentTokens())
    }

    @Test
    fun restoreSessionRefresh429KeepsCredentialsInsteadOfLoggingOut() = runBlocking {
        val expiredAccess = jwtExpired()
        val store = InMemoryTokenStore(TokenPair(expiredAccess, "r-valid"))
        server.enqueue(
            MockResponse.Builder()
                .code(429)
                .addHeader("Retry-After", "30")
                .body("""{"detail":"too many requests"}""")
                .build(),
        )
        val notifications = ArrayList<TokenPair?>()
        val auth = AuthManager(store, baseUrl(), tokenChangeHandler = { notifications.add(it) })

        val user = auth.restoreSession()

        assertNull(user)
        assertEquals("r-valid", auth.currentTokens()?.refresh)
        assertEquals("r-valid", store.load()?.refresh)
        assertTrue("429 不得触发登出回调：$notifications", notifications.isEmpty())
    }

    @Test
    fun restoreSessionRefresh401ClearsCredentials() = runBlocking {
        val expiredAccess = jwtExpired()
        val store = InMemoryTokenStore(TokenPair(expiredAccess, "r-blacklisted"))
        server.enqueue(MockResponse(code = 401, body = "blacklisted"))
        val notifications = ArrayList<TokenPair?>()
        val auth = AuthManager(store, baseUrl(), tokenChangeHandler = { notifications.add(it) })

        val user = auth.restoreSession()

        assertNull(user)
        assertNull(auth.currentTokens())
        assertNull(store.load())
        assertEquals(listOf<TokenPair?>(null), notifications)
    }

    // ── 单飞与 joiner 取消语义（P1） ───────────────────────────────────

    @Test
    fun concurrent401SingleFlightClearsOnceAndNotifiesOnce() = runBlocking {
        val store = InMemoryTokenStore(TokenPair("old-access", "bad-refresh"))
        val notifications = ArrayList<TokenPair?>()
        server.enqueue(MockResponse(code = 401, body = "blacklisted"))
        val auth = AuthManager(store, baseUrl(), tokenChangeHandler = { notifications.add(it) })

        val results = (1..6).map { async { runCatching { auth.refreshTokens() }.exceptionOrNull() } }.awaitAll()

        assertEquals(1, server.requestCount)
        assertTrue(results.all { it is ApiError.Unauthorized })
        assertNull(store.load())
        assertEquals(1, notifications.size)
        assertNull(notifications.single())
    }

    @Test
    fun joinerGetsApiErrorCancelledWhenSaveCancelsInFlightRefresh() = runBlocking {
        val store = InMemoryTokenStore(TokenPair("old-access", "r-old"))
        server.enqueue(
            MockResponse.Builder()
                .code(200)
                .body("""{"access":"new-access","refresh":"r-from-old-refresh"}""")
                .headersDelay(10, TimeUnit.SECONDS)
                .build(),
        )
        val notifications = ArrayList<TokenPair?>()
        val auth = AuthManager(store, baseUrl(), tokenChangeHandler = { notifications.add(it) })

        val primary = async(Dispatchers.Default) { runCatching { auth.refreshTokens() } }
        // 等 refresh 请求真正到达服务端（refreshTask 已登记）
        assertEquals("/api/v1/token/refresh", server.takeRequest(3, TimeUnit.SECONDS)?.url?.encodedPath)
        val joiner = async(Dispatchers.Default) { runCatching { auth.refreshTokens() } }
        // 给 joiner 一点时间进入 inFlight.await()；随后 save() 递增 epoch 并取消在飞刷新
        Thread.sleep(150)

        auth.save(TokenPair("saved-access", "saved-refresh"))

        val primaryError = primary.await().exceptionOrNull()
        val joinerError = joiner.await().exceptionOrNull()
        assertTrue("primary=$primaryError", primaryError is ApiError.Cancelled)
        assertTrue("joiner=$joinerError", joinerError is ApiError.Cancelled)
        // 旧 refresh 结果绝不覆盖新保存的凭证
        assertEquals("saved-refresh", auth.currentTokens()?.refresh)
        assertEquals("saved-refresh", store.load()?.refresh)
        // 通知只应包含 save 的新凭证
        assertEquals(listOf<TokenPair?>(TokenPair("saved-access", "saved-refresh")), notifications)
    }

    @Test
    fun clearCancelsInFlightRefreshHttpCallAndRejectsNewRefresh() = runBlocking {
        val store = InMemoryTokenStore(TokenPair("old-access", "r-old"))
        server.enqueue(
            MockResponse.Builder()
                .code(200)
                .body("""{"access":"new-access","refresh":"r-new"}""")
                .headersDelay(10, TimeUnit.SECONDS)
                .build(),
        )
        val auth = AuthManager(store, baseUrl())
        val primary = async(Dispatchers.Default) { runCatching { auth.refreshTokens() } }
        assertEquals("/api/v1/token/refresh", server.takeRequest(3, TimeUnit.SECONDS)?.url?.encodedPath)

        auth.clear()

        val error = primary.await().exceptionOrNull()
        assertTrue("错误应是 ApiError.Cancelled，实际：$error", error is ApiError.Cancelled)
        assertNull(auth.currentTokens())
        assertNull(store.load())
        // 登出后没有 refresh 凭证：再次刷新直接 Unauthorized，不发请求
        val afterClear = runCatching { auth.refreshTokens() }.exceptionOrNull()
        assertTrue(afterClear is ApiError.Unauthorized)
        assertEquals(1, server.requestCount)
    }

    @Test
    fun lockedDeviceKeyUnavailableIsNotCachedAsLoggedOutAndRecoversWithoutRestart() {
        // C-16：设备未解锁时 Keystore 拒绝解密，TokenStore 抛 CryptoUnavailableException；
        // AuthManager 本次返回 null，但不能把 tokensLoaded 永久置 true（否则解锁后仍判未登录）。
        val locked = AtomicInteger(1)
        val store = object : TokenStore {
            val loads = AtomicInteger(0)
            override fun load(): TokenPair? {
                loads.incrementAndGet()
                if (locked.get() == 1) throw CryptoUnavailableException("device locked")
                return TokenPair("access-after-unlock", "refresh-after-unlock")
            }

            override fun save(tokens: TokenPair) = Unit
            override fun clear() = Unit
        }
        val auth = AuthManager(store, "http://127.0.0.1:1/api/v1")
        assertNull(auth.currentTokens())
        assertEquals(1, store.loads.get())
        // 仍未解锁：再次调用仍尝试读盘（不复用错误的负缓存）
        assertNull(auth.currentTokens())
        assertEquals(2, store.loads.get())
        // 解锁后同一 AuthManager 实例直接恢复凭证
        locked.set(0)
        assertEquals("refresh-after-unlock", auth.currentTokens()?.refresh)
        assertEquals(3, store.loads.get())
        // 恢复后仍保持正常的内存缓存（不再反复读盘）
        assertEquals("refresh-after-unlock", auth.currentTokens()?.refresh)
        assertEquals(3, store.loads.get())
    }

    @Test
    fun timedOutExecuteRawIsCancelledPromptly() = runBlocking {
        server.enqueue(
            MockResponse.Builder()
                .code(200)
                .body("late")
                .headersDelay(10, TimeUnit.SECONDS)
                .build(),
        )
        val auth = AuthManager(InMemoryTokenStore(TokenPair("a", "r")), baseUrl())
        val started = System.currentTimeMillis()
        val error = runCatching {
            withTimeout(300) { auth.executeRaw("GET", "slow", body = null, accessToken = null) }
        }.exceptionOrNull()
        val elapsed = System.currentTimeMillis() - started
        assertTrue("应被 withTimeout 取消，实际：$error", error is kotlinx.coroutines.TimeoutCancellationException)
        assertTrue("应在超时附近返回，实际耗时 ${elapsed}ms", elapsed < 3_000)
    }
}
