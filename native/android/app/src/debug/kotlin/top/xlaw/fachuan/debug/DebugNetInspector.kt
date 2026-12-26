package top.xlaw.fachuan.debug

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import okhttp3.HttpUrl
import okhttp3.Interceptor
import okhttp3.Request
import okhttp3.Response
import java.io.IOException

/** 脱敏 HTTP/SSE 元数据记录（绝不记录 Authorization / Cookie / 请求体 / 响应正文）。 */
data class DebugHttpRecord(
    val id: Long,
    val timestampMs: Long,
    val method: String,
    val path: String,
    val statusCode: Int?,
    val durationMs: Long,
    val isSse: Boolean,
    val contentType: String?,
    val errorSummary: String?,
)

/**
 * 仅 Debug 变体：零第三方依赖的 OkHttp 内存 RingBuffer 检查器。
 * - 自动识别并直通 SSE 长流（`/stream` 或 `Accept: text/event-stream`），绝不缓冲流式字节；
 * - 严格脱敏：不碰 Body，且对查询参数中的敏感键（`token`/`ticket`/`password`/`key`/`code`）打码。
 */
object DebugNetInspector {
    private const val MAX_RECORDS = 50
    private val SENSITIVE_QUERY_KEYS =
        setOf("token", "access_token", "refresh_token", "ticket", "password", "key", "secret", "code")

    private val lock = Any()
    private val ring = ArrayDeque<DebugHttpRecord>(MAX_RECORDS)
    private var nextId = 1L

    private val _records = MutableStateFlow<List<DebugHttpRecord>>(emptyList())
    val records: StateFlow<List<DebugHttpRecord>> = _records.asStateFlow()

    val interceptor: Interceptor = Interceptor { chain ->
        val request = chain.request()
        val isSse = isSseRequest(request)
        val redactedPath = redactUrlPath(request.url)
        val startedNs = System.nanoTime()
        try {
            val response: Response = chain.proceed(request)
            val durationMs = (System.nanoTime() - startedNs) / 1_000_000L
            record(
                method = request.method,
                path = redactedPath,
                statusCode = response.code,
                durationMs = durationMs,
                isSse = isSse,
                contentType = response.header("Content-Type")?.substringBefore(';'),
                errorSummary = null,
            )
            response
        } catch (e: IOException) {
            val durationMs = (System.nanoTime() - startedNs) / 1_000_000L
            record(
                method = request.method,
                path = redactedPath,
                statusCode = null,
                durationMs = durationMs,
                isSse = isSse,
                contentType = null,
                errorSummary = e::class.simpleName ?: "IOException",
            )
            throw e
        }
    }

    internal fun isSseRequest(request: Request): Boolean {
        val accept = request.header("Accept").orEmpty()
        if (accept.contains("text/event-stream", ignoreCase = true)) return true
        val path = request.url.encodedPath
        return path.endsWith("/stream") || path.contains("/stream/")
    }

    internal fun redactUrlPath(url: HttpUrl): String {
        val basePath = url.encodedPath
        if (url.querySize == 0) return basePath
        val safePairs = (0 until url.querySize).map { i ->
            val key = url.queryParameterName(i)
            val value = if (key.lowercase() in SENSITIVE_QUERY_KEYS) "***" else url.queryParameterValue(i).orEmpty()
            "$key=$value"
        }
        return "$basePath?${safePairs.joinToString("&")}"
    }

    fun clear() {
        synchronized(lock) {
            ring.clear()
            _records.value = emptyList()
        }
    }

    private fun record(
        method: String,
        path: String,
        statusCode: Int?,
        durationMs: Long,
        isSse: Boolean,
        contentType: String?,
        errorSummary: String?,
    ) {
        synchronized(lock) {
            val entry = DebugHttpRecord(
                id = nextId++,
                timestampMs = System.currentTimeMillis(),
                method = method,
                path = path,
                statusCode = statusCode,
                durationMs = durationMs,
                isSse = isSse,
                contentType = contentType,
                errorSummary = errorSummary,
            )
            if (ring.size >= MAX_RECORDS) ring.removeLast()
            ring.addFirst(entry)
            _records.value = ring.toList()
        }
    }
}
