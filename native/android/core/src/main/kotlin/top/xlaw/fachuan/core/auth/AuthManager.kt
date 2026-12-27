package top.xlaw.fachuan.core.auth

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.isActive
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import okhttp3.Call
import okhttp3.Callback
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response
import top.xlaw.fachuan.core.model.FachuanJson
import top.xlaw.fachuan.core.model.LawyerUser
import top.xlaw.fachuan.core.model.LoginResponse
import top.xlaw.fachuan.core.model.RegisterResponse
import top.xlaw.fachuan.core.model.TokenPair
import top.xlaw.fachuan.core.model.TokenRefreshResponse
import top.xlaw.fachuan.core.net.ApiError
import top.xlaw.fachuan.core.net.CloudflareAccessPolicy
import top.xlaw.fachuan.core.security.CryptoUnavailableException
import java.io.IOException
import java.util.concurrent.TimeUnit
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException

/**
 * 登录 / token 单飞刷新 / epoch（与 Apple `AuthManager.swift` 同口径，lanes §3.1）。
 *
 * 规则：
 * 1. 全进程只有本类能调 `POST /token/refresh`；并发调用 await 同一单飞任务。
 * 2. 结果按 epoch 校验：登出/换号后到达的刷新结果丢弃，不落盘、不「复活」登出。
 * 3. 401 由调用方 refresh 一次后重放（[ApiClient] 负责）；再 401 按登录失效。
 * 4. JWT exp 提前 30 秒视为过期；解析不出不主动刷，交 401 兜底。
 * 5. 落盘失败保留内存副本并优先读它（否则旧 refresh 已被拉黑会清号）。
 * 6. refresh 被拒：只有「当前存的 refresh 仍是失败那把」才清凭证；429/408/5xx 保留凭证。
 * 7. 所有路径不落明文 token（TokenStore 负责加密）。
 * 8. 首次读盘后内存常驻 `TokenPair`（`currentTokens()` 不再每次读盘 + Keystore 解密）；
 *    `persist/clear` 同步更新内存副本。
 *
 * HTTP 全程走 OkHttp 异步回调 + `suspendCancellableCoroutine`，不阻塞调用线程；
 * 响应体读取与凭证落盘/删除在线程池（[Dispatchers.IO]）执行，不阻塞 Main。
 */
class AuthManager(
    private val store: TokenStore,
    baseUrl: String,
    private val client: OkHttpClient = defaultClient(),
    private val json: Json = FachuanJson,
    private val tokenChangeHandler: ((TokenPair?) -> Unit)? = null,
) {
    private val apiBase: String = baseUrl.trimEnd('/')
    private val mutex = Mutex()
    private var refreshTask: CompletableDeferred<TokenPair>? = null

    @Volatile
    private var epoch: Long = 0

    /** 落盘失败时的内存兜底：只在 `store.save` 失败时非空，且优先于常驻缓存返回。 */
    @Volatile
    private var memoryFallback: TokenPair? = null

    /** 首次 `load()` 后常驻内存的凭证副本（[tokensLoaded] 为 true 后不再读盘）。 */
    @Volatile
    private var cachedTokens: TokenPair? = null

    @Volatile
    private var tokensLoaded: Boolean = false

    private val tokenCacheLock = Any()
    private val refreshCallLock = Any()
    private var inFlightRefreshCall: Call? = null

    val currentEpoch: Long get() = epoch

    fun accessToken(): String? {
        val tokens = currentTokens() ?: return null
        return if (JwtExpiry.isExpired(tokens.access)) null else tokens.access
    }

    fun refreshToken(): String? = currentTokens()?.refresh

    fun currentTokens(): TokenPair? {
        memoryFallback?.let { return it }
        cachedTokens?.let { return it }
        if (tokensLoaded) return null
        synchronized(tokenCacheLock) {
            memoryFallback?.let { return it }
            cachedTokens?.let { return it }
            if (tokensLoaded) return null
            // 密钥暂不可用（C-16：设备未解锁时 Keystore 拒绝解密）：本次返回 null，但**不**把
            // tokensLoaded 置为 true（否则会永久负缓存，解锁后 restoreSession 仍判未登录）。
            val loaded = try {
                store.load()
            } catch (_: CryptoUnavailableException) {
                return null
            }
            cachedTokens = loaded
            tokensLoaded = true
            return loaded
        }
    }

    /** 保存外部给定的一对 token（登录 / Web 桥同步用）；递增 epoch 并取消在飞刷新。 */
    suspend fun save(tokens: TokenPair) {
        mutex.withLock {
            epoch += 1
            cancelRefreshLocked()
            withContext(Dispatchers.IO) { persist(tokens) }
        }
        tokenChangeHandler?.invoke(tokens)
    }

    suspend fun clear() {
        mutex.withLock {
            epoch += 1
            cancelRefreshLocked()
            clearMemoryTokens()
            withContext(Dispatchers.IO) { store.clear() }
        }
        tokenChangeHandler?.invoke(null)
    }

    // ── Session lifecycle ───────────────────────────────────────────────

    suspend fun login(username: String, password: String): LawyerUser {
        val loginEpoch = epoch
        val body = buildJsonObject {
            put("username", username)
            put("password", password)
        }.toString()
        val response: LoginResponse = postJson("token/pair", body, accessToken = null)
        if (epoch != loginEpoch) throw ApiError.Cancelled
        if (response.access.isEmpty() || response.refresh.isEmpty()) {
            throw ApiError.Decode(IllegalStateException("empty token"))
        }
        val pair = TokenPair(response.access, response.refresh)
        mutex.withLock {
            epoch += 1
            cancelRefreshLocked()
            withContext(Dispatchers.IO) { persist(pair) }
        }
        tokenChangeHandler?.invoke(pair)

        val profileEpoch = epoch
        return try {
            val user: LawyerUser = getJson("organization/me", accessToken = response.access)
            if (profileEpoch != epoch) throw ApiError.Cancelled
            user
        } catch (e: CancellationException) {
            throw e
        } catch (_: ApiError.Cancelled) {
            throw ApiError.Cancelled
        } catch (_: ApiError) {
            // 拉 /organization/me 失败只分配临时内存身份，不猜账号 ID
            LawyerUser(username = response.username ?: username)
        }
    }

    /** 注册账号（匿名接口；不写 TokenStore、不触发 token 回调）。 */
    suspend fun register(
        username: String,
        password: String,
        realName: String? = null,
        phone: String? = null,
    ): RegisterResponse {
        val body = buildJsonObject {
            put("username", username)
            put("password", password)
            if (realName != null) put("real_name", realName)
            if (phone != null) put("phone", phone)
        }.toString()
        return postJson("organization/register", body, accessToken = null)
    }

    suspend fun restoreSession(): LawyerUser? {
        val restoring = epoch
        val tokens = withContext(Dispatchers.IO) { currentTokens() } ?: return null
        val access: String = if (JwtExpiry.isExpired(tokens.access) || tokens.access.isEmpty()) {
            if (tokens.refresh.isEmpty()) return null
            val refreshed = try {
                refreshTokens()
            } catch (e: ApiError.AccessVerificationRequired) {
                throw e
            } catch (_: ApiError) {
                return null
            }
            refreshed.access
        } else {
            tokens.access
        }
        if (access.isEmpty()) return null
        return try {
            val user: LawyerUser = getJson("organization/me", accessToken = access)
            if (epoch == restoring) user else null
        } catch (e: ApiError.AccessVerificationRequired) {
            throw e
        } catch (_: ApiError.Unauthorized) {
            if (epoch != restoring) return null
            val refreshed = try {
                refreshTokens()
            } catch (e: ApiError.AccessVerificationRequired) {
                throw e
            } catch (_: ApiError.Unauthorized) {
                // 只有明确被拒（401 / 403 invalid_token）才清凭证；429/408/5xx/断网保留凭证待下次恢复
                if (epoch == restoring) clear()
                return null
            } catch (_: ApiError) {
                return null
            }
            try {
                val user: LawyerUser = getJson("organization/me", accessToken = refreshed.access)
                if (epoch == restoring) user else null
            } catch (e: ApiError.AccessVerificationRequired) {
                throw e
            } catch (_: ApiError.Unauthorized) {
                if (epoch == restoring) clear()
                null
            } catch (_: ApiError) {
                // 刷新成功后的 /me 遇到 429/5xx/断网：保留已轮换的新凭证，下次启动再恢复
                null
            }
        } catch (_: ApiError) {
            null
        }
    }

    suspend fun logout() = clear()

    // ── Single-flight refresh ──────────────────────────────────────────

    /**
     * 单飞刷新：并发调用共享同一个在飞任务；结果按 epoch 校验。
     * 刷新被轮换/黑名单拒绝（401，或明确 `invalid_token` 的 403）时，只有「当前存的 refresh
     * 仍是失败那把」才清凭证；429/408/5xx 保留凭证并原样抛出错误（含 `retryAfterSeconds`）。
     */
    suspend fun refreshTokens(): TokenPair {
        var existing: CompletableDeferred<TokenPair>? = null
        var created: CompletableDeferred<TokenPair>? = null
        var startEpoch = 0L
        var refreshValue: String? = null

        mutex.withLock {
            startEpoch = epoch
            existing = refreshTask
            if (existing == null) {
                refreshValue = withContext(Dispatchers.IO) { currentTokens() }?.refresh
                if (refreshValue.isNullOrEmpty()) throw ApiError.Unauthorized
                created = CompletableDeferred<TokenPair>().also { refreshTask = it }
            }
        }

        val inFlight = existing
        if (inFlight != null) {
            val joinEpoch = startEpoch
            val pair = try {
                inFlight.await()
            } catch (e: CancellationException) {
                // 登出 / 换号取消单飞任务时，joiner 得到稳定的 ApiError.Cancelled 而不是裸 CancellationException；
                // 若 joiner 自己的协程被取消则原样上抛，保持结构化取消语义。
                if (currentCoroutineContext().isActive) throw ApiError.Cancelled
                throw e
            }
            if (epoch == joinEpoch) return pair
            throw ApiError.Cancelled
        }

        val task = created!!
        val refresh = refreshValue!!
        var refreshCall: Call? = null
        try {
            val pair = requestRefresh(refresh) { call ->
                refreshCall = call
                synchronized(refreshCallLock) {
                    if (epoch != startEpoch) {
                        call.cancel()
                    } else {
                        inFlightRefreshCall = call
                    }
                }
            }
            var persisted = false
            mutex.withLock {
                if (epoch == startEpoch) {
                    refreshTask = null
                    withContext(Dispatchers.IO) { persist(pair) }
                    persisted = true
                }
            }
            if (persisted) {
                task.complete(pair)
                tokenChangeHandler?.invoke(pair)
                return pair
            }
            val cancelled = ApiError.Cancelled
            task.completeExceptionally(cancelled)
            throw cancelled
        } catch (e: CancellationException) {
            mutex.withLock {
                if (epoch == startEpoch) refreshTask = null
            }
            task.completeExceptionally(ApiError.Cancelled)
            throw e
        } catch (e: ApiError) {
            var epochChanged = false
            val propagated: ApiError = when {
                isRejectedRefresh(e) -> ApiError.Unauthorized
                else -> e
            }
            var clearedCredentials = false
            mutex.withLock {
                if (epoch == startEpoch) {
                    refreshTask = null
                    if (isRejectedRefresh(e) && currentTokens()?.refresh == refresh) {
                        clearMemoryTokens()
                        withContext(Dispatchers.IO) { store.clear() }
                        clearedCredentials = true
                    }
                } else {
                    epochChanged = true
                }
            }
            if (clearedCredentials) tokenChangeHandler?.invoke(null)
            val result = if (epochChanged) ApiError.Cancelled else propagated
            task.completeExceptionally(result)
            throw result
        } finally {
            synchronized(refreshCallLock) {
                if (inFlightRefreshCall === refreshCall) inFlightRefreshCall = null
            }
        }
    }

    private suspend fun requestRefresh(refresh: String, onCall: (Call) -> Unit): TokenPair {
        val body = buildJsonObject { put("refresh", refresh) }.toString()
        val response: TokenRefreshResponse =
            postJson("token/refresh", body, accessToken = null, onCall = onCall)
        val access = response.access
        if (access.isNullOrEmpty()) throw ApiError.Unauthorized
        return TokenPair(access = access, refresh = response.refresh?.takeIf { it.isNotEmpty() } ?: refresh)
    }

    // ── HTTP helpers (OkHttp async) ───────────────────────────────────

    private suspend inline fun <reified T> getJson(path: String, accessToken: String?): T =
        decodeJson(executeRaw("GET", path, body = null, accessToken = accessToken))

    private suspend inline fun <reified T> postJson(
        path: String,
        body: String,
        accessToken: String?,
        noinline onCall: ((Call) -> Unit)? = null,
    ): T = decodeJson(executeRaw("POST", path, body = body, accessToken = accessToken, onCall = onCall))

    private inline fun <reified T> decodeJson(text: String): T = try {
        json.decodeFromString(text)
    } catch (e: Exception) {
        throw ApiError.Decode(e)
    }

    internal suspend fun executeRaw(
        method: String,
        path: String,
        body: String?,
        accessToken: String?,
        onCall: ((Call) -> Unit)? = null,
    ): String {
        val builder = Request.Builder().url("$apiBase/$path")
        if (!accessToken.isNullOrEmpty()) builder.header("Authorization", "Bearer $accessToken")
        when (method) {
            "GET" -> builder.get()
            "POST" -> builder.post((body ?: "{}").toRequestBody(JSON_MEDIA_TYPE))
            else -> builder.method(method, (body ?: "{}").toRequestBody(JSON_MEDIA_TYPE))
        }
        val request = builder.build()
        val call = client.newCall(request)
        onCall?.invoke(call)
        val response: Response = suspendCancellableCoroutine { cont ->
            // 协程取消时真正 cancel OkHttp Call（断连接，不只丢结果）
            cont.invokeOnCancellation { call.cancel() }
            call.enqueue(
                object : Callback {
                    override fun onFailure(call: Call, e: IOException) {
                        if (!cont.isActive) return
                        cont.resumeWithException(
                            if (call.isCanceled()) ApiError.Cancelled else ApiError.Transport(e),
                        )
                    }

                    override fun onResponse(call: Call, response: Response) {
                        if (cont.isActive) {
                            // 若恰好在 resume 与取消竞争，onCancellation 回调负责关闭响应体，避免连接泄漏
                            cont.resume(response) { _, value, _ -> value.close() }
                        } else {
                            // 协程已取消：不 resume 就必须关闭响应体，否则 OkHttp 连接泄漏
                            response.close()
                        }
                    }
                },
            )
        }
        // 读响应体是阻塞 IO：切到 IO 线程，避免在 Main（登录 / restoreSession）上阻塞。
        // response.use 放在 withContext 外层：即便协程在进入 IO 前已被取消也会关闭响应体（不泄漏连接）。
        return try {
            response.use { res ->
                withContext(Dispatchers.IO) {
                    if (CloudflareAccessPolicy.isAccessChallenge(res, apiBase)) {
                        throw ApiError.AccessVerificationRequired
                    }
                    val text = res.body.string()
                    if (res.code == 401) throw ApiError.Unauthorized
                    if (!res.isSuccessful) {
                        throw ApiError.Http(
                            res.code,
                            text.take(2048),
                            parseRetryAfterSeconds(res.header("Retry-After")),
                        )
                    }
                    text
                }
            }
        } catch (e: IOException) {
            if (call.isCanceled()) throw ApiError.Cancelled else throw ApiError.Transport(e)
        }
    }

    private fun persist(tokens: TokenPair) {
        synchronized(tokenCacheLock) {
            cachedTokens = tokens
            tokensLoaded = true
            memoryFallback = null
        }
        try {
            store.save(tokens)
        } catch (_: RuntimeException) {
            memoryFallback = tokens
        }
    }

    private fun clearMemoryTokens() {
        synchronized(tokenCacheLock) {
            memoryFallback = null
            cachedTokens = null
            tokensLoaded = true
        }
    }

    /** 取消在飞刷新（`refreshTask` 的等待者 + 真正在飞的 OkHttp Call）。调用方必须持有 [mutex]。 */
    private fun cancelRefreshLocked() {
        refreshTask?.cancel()
        refreshTask = null
        synchronized(refreshCallLock) {
            inFlightRefreshCall?.cancel()
            inFlightRefreshCall = null
        }
    }

    private fun isRejectedRefresh(e: ApiError): Boolean = when (e) {
        is ApiError.Unauthorized -> true
        is ApiError.Http -> e.status == 401 || (e.status == 403 && hasExplicitInvalidTokenSignal(e.body))
        else -> false
    }

    private fun hasExplicitInvalidTokenSignal(body: String): Boolean {
        val normalized = body.lowercase()
        return INVALID_TOKEN_MARKERS.any { it in normalized }
    }

    private fun parseRetryAfterSeconds(header: String?): Int? {
        val trimmed = header?.trim()?.takeIf { it.isNotEmpty() } ?: return null
        trimmed.toIntOrNull()?.let { return it.takeIf { seconds -> seconds > 0 } }
        return try {
            val instant = java.time.ZonedDateTime.parse(trimmed, java.time.format.DateTimeFormatter.RFC_1123_DATE_TIME)
                .toInstant()
            val delta = java.time.Duration.between(java.time.Instant.now(), instant).seconds
            delta.toInt().takeIf { it > 0 }
        } catch (_: Exception) {
            null
        }
    }

    companion object {
        private val JSON_MEDIA_TYPE = "application/json; charset=utf-8".toMediaType()

        /** 403 响应体里明确表示「refresh 凭证无效」的信号（权限不足 403 不在此列）。 */
        private val INVALID_TOKEN_MARKERS = listOf(
            "invalid_token",
            "token_not_valid",
            "blacklisted",
            "令牌无效",
            "令牌已失效",
            "登录态已失效",
        )

        fun defaultClient(): OkHttpClient = OkHttpClient.Builder()
            .followRedirects(false)
            .followSslRedirects(false)
            .connectTimeout(15, TimeUnit.SECONDS)
            .readTimeout(60, TimeUnit.SECONDS)
            .writeTimeout(60, TimeUnit.SECONDS)
            .build()
    }
}
