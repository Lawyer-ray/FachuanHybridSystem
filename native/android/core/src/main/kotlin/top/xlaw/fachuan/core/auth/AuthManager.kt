package top.xlaw.fachuan.core.auth

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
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
 * 6. refresh 被拒：只有「当前存的 refresh 仍是失败那把」才清凭证。
 * 7. 所有路径不落明文 token（TokenStore 负责加密）。
 *
 * HTTP 全程走 OkHttp 异步回调 + `suspendCancellableCoroutine`，不阻塞调用线程。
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

    @Volatile
    private var memoryFallback: TokenPair? = null

    val currentEpoch: Long get() = epoch

    fun accessToken(): String? {
        val tokens = currentTokens() ?: return null
        return if (JwtExpiry.isExpired(tokens.access)) null else tokens.access
    }

    fun refreshToken(): String? = currentTokens()?.refresh

    fun currentTokens(): TokenPair? = memoryFallback ?: store.load()

    /** 保存外部给定的一对 token（登录 / Web 桥同步用）；递增 epoch 并取消在飞刷新。 */
    suspend fun save(tokens: TokenPair) {
        mutex.withLock {
            epoch += 1
            refreshTask?.cancel()
            refreshTask = null
            persist(tokens)
        }
        tokenChangeHandler?.invoke(tokens)
    }

    suspend fun clear() {
        mutex.withLock {
            epoch += 1
            refreshTask?.cancel()
            refreshTask = null
            memoryFallback = null
            store.clear()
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
            refreshTask?.cancel()
            refreshTask = null
            persist(pair)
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
        val tokens = currentTokens() ?: return null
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
            } catch (_: ApiError) {
                if (epoch == restoring) clear()
                return null
            }
            try {
                val user: LawyerUser = getJson("organization/me", accessToken = refreshed.access)
                if (epoch == restoring) user else null
            } catch (e: ApiError.AccessVerificationRequired) {
                throw e
            } catch (_: ApiError) {
                if (epoch == restoring) clear()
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
     * 刷新被轮换/黑名单拒绝（401）时，只有「当前存的 refresh 仍是失败那把」才清凭证。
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
                refreshValue = currentTokens()?.refresh
                if (refreshValue.isNullOrEmpty()) throw ApiError.Unauthorized
                created = CompletableDeferred<TokenPair>().also { refreshTask = it }
            }
        }

        val inFlight = existing
        if (inFlight != null) {
            val joinEpoch = startEpoch
            val pair = inFlight.await()
            if (epoch == joinEpoch) return pair
            throw ApiError.Cancelled
        }

        val task = created!!
        val refresh = refreshValue!!
        try {
            val pair = requestRefresh(refresh)
            var stillSameEpoch = false
            mutex.withLock {
                if (epoch == startEpoch) {
                    stillSameEpoch = true
                    refreshTask = null
                    persist(pair)
                }
            }
            if (stillSameEpoch) {
                task.complete(pair)
                tokenChangeHandler?.invoke(pair)
                return pair
            }
            val cancelled = ApiError.Cancelled
            task.completeExceptionally(cancelled)
            throw cancelled
        } catch (e: ApiError) {
            val rejectedRefresh = e is ApiError.Unauthorized || (e is ApiError.Http && e.status in 400..499)
            val propagated: ApiError = if (rejectedRefresh) ApiError.Unauthorized else e
            mutex.withLock {
                if (epoch == startEpoch) {
                    refreshTask = null
                    if (rejectedRefresh && currentTokens()?.refresh == refresh) {
                        memoryFallback = null
                        store.clear()
                        tokenChangeHandler?.invoke(null)
                    }
                }
            }
            task.completeExceptionally(propagated)
            throw propagated
        } catch (e: CancellationException) {
            mutex.withLock {
                if (epoch == startEpoch) refreshTask = null
            }
            task.completeExceptionally(ApiError.Cancelled)
            throw e
        }
    }

    private suspend fun requestRefresh(refresh: String): TokenPair {
        val body = buildJsonObject { put("refresh", refresh) }.toString()
        val response: TokenRefreshResponse = postJson("token/refresh", body, accessToken = null)
        val access = response.access
        if (access.isNullOrEmpty()) throw ApiError.Unauthorized
        return TokenPair(access = access, refresh = response.refresh?.takeIf { it.isNotEmpty() } ?: refresh)
    }

    // ── HTTP helpers (OkHttp async) ───────────────────────────────────

    private suspend inline fun <reified T> getJson(path: String, accessToken: String?): T =
        decodeJson(executeRaw("GET", path, body = null, accessToken = accessToken))

    private suspend inline fun <reified T> postJson(path: String, body: String, accessToken: String?): T =
        decodeJson(executeRaw("POST", path, body = body, accessToken = accessToken))

    private inline fun <reified T> decodeJson(text: String): T = try {
        json.decodeFromString(text)
    } catch (e: Exception) {
        throw ApiError.Decode(e)
    }

    internal suspend fun executeRaw(method: String, path: String, body: String?, accessToken: String?): String {
        val builder = Request.Builder().url("$apiBase/$path")
        if (!accessToken.isNullOrEmpty()) builder.header("Authorization", "Bearer $accessToken")
        when (method) {
            "GET" -> builder.get()
            "POST" -> builder.post((body ?: "{}").toRequestBody(JSON_MEDIA_TYPE))
            else -> builder.method(method, (body ?: "{}").toRequestBody(JSON_MEDIA_TYPE))
        }
        val request = builder.build()
        val response: Response = suspendCancellableCoroutine { cont ->
            val call = client.newCall(request)
            cont.invokeOnCancellation { call.cancel() }
            call.enqueue(
                object : Callback {
                    override fun onFailure(call: Call, e: IOException) {
                        if (cont.isActive) cont.resumeWithException(ApiError.Transport(e))
                    }

                    override fun onResponse(call: Call, response: Response) {
                        cont.resume(response)
                    }
                },
            )
        }
        response.use { res ->
            if (CloudflareAccessPolicy.isAccessChallenge(res, apiBase)) {
                throw ApiError.AccessVerificationRequired
            }
            val text = res.body.string()
            if (res.code == 401) throw ApiError.Unauthorized
            if (!res.isSuccessful) throw ApiError.Http(res.code, text.take(2048))
            return text
        }
    }

    private fun persist(tokens: TokenPair) {
        try {
            store.save(tokens)
            memoryFallback = null
        } catch (_: RuntimeException) {
            memoryFallback = tokens
        }
    }

    companion object {
        private val JSON_MEDIA_TYPE = "application/json; charset=utf-8".toMediaType()

        fun defaultClient(): OkHttpClient = OkHttpClient.Builder()
            .followRedirects(false)
            .followSslRedirects(false)
            .connectTimeout(15, TimeUnit.SECONDS)
            .readTimeout(60, TimeUnit.SECONDS)
            .writeTimeout(60, TimeUnit.SECONDS)
            .build()
    }
}
