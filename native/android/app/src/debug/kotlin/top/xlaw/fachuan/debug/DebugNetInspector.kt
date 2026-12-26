package top.xlaw.fachuan.debug

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import okhttp3.Call
import okhttp3.EventListener
import okhttp3.Handshake
import okhttp3.HttpUrl
import okhttp3.Interceptor
import okhttp3.Request
import okhttp3.Response
import java.io.IOException
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.Proxy
import java.util.concurrent.ConcurrentHashMap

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
    val dnsMs: Long? = null,
    val connectMs: Long? = null,
    val tlsMs: Long? = null,
)

/** 脱敏 SSE 流式帧级元数据时间线（绝不采消息文本、思考内容或工具参数）。 */
data class DebugSseRecord(
    val runId: String,
    val startedAtMs: Long,
    val firstEventMs: Long? = null,
    val totalMs: Long? = null,
    val frameCount: Int = 0,
    val eventCounts: Map<String, Int> = emptyMap(),
    val status: String = "streaming",
)

private class CallPhaseTimings {
    @Volatile var dnsStartNs: Long = 0L

    @Volatile var dnsMs: Long? = null

    @Volatile var connectStartNs: Long = 0L

    @Volatile var connectMs: Long? = null

    @Volatile var tlsStartNs: Long = 0L

    @Volatile var tlsMs: Long? = null
}

/**
 * 仅 Debug 变体：零第三方依赖的 OkHttp + SSE 内存 RingBuffer 检查器。
 * - 自动识别并直通 SSE 长流（`/stream` 或 `Accept: text/event-stream`），绝不缓冲流式字节；
 * - 挂接 OkHttp [EventListener.Factory] 统计 DNS / TCP / TLS 阶段耗时；
 * - 检测本机 `127.0.0.1` 连不通时点亮 [adbReverseSuspected]，提醒宿主机重跑 `dev-device.sh reverse all`；
 * - 严格脱敏：不碰 Body，且对查询参数中的敏感键（`token`/`ticket`/`password`/`key`/`code`）打码。
 */
object DebugNetInspector {
    private const val MAX_RECORDS = 50
    private const val MAX_SSE_RECORDS = 20
    private val SENSITIVE_QUERY_KEYS =
        setOf("token", "access_token", "refresh_token", "ticket", "password", "key", "secret", "code")

    private val lock = Any()
    private val ring = ArrayDeque<DebugHttpRecord>(MAX_RECORDS)
    private val sseRing = ArrayDeque<DebugSseRecord>(MAX_SSE_RECORDS)
    private val sseStartNs = ConcurrentHashMap<String, Long>()
    private val callTimings = ConcurrentHashMap<Call, CallPhaseTimings>()
    private var nextId = 1L

    private val _records = MutableStateFlow<List<DebugHttpRecord>>(emptyList())
    val records: StateFlow<List<DebugHttpRecord>> = _records.asStateFlow()

    private val _sseRecords = MutableStateFlow<List<DebugSseRecord>>(emptyList())
    val sseRecords: StateFlow<List<DebugSseRecord>> = _sseRecords.asStateFlow()

    private val _adbReverseSuspected = MutableStateFlow(false)
    val adbReverseSuspected: StateFlow<Boolean> = _adbReverseSuspected.asStateFlow()

    val eventListenerFactory: EventListener.Factory = EventListener.Factory { call ->
        val timings = CallPhaseTimings()
        callTimings[call] = timings
        object : EventListener() {
            override fun dnsStart(call: Call, domainName: String) {
                timings.dnsStartNs = System.nanoTime()
            }

            override fun dnsEnd(call: Call, domainName: String, inetAddressList: List<InetAddress>) {
                if (timings.dnsStartNs > 0L) {
                    timings.dnsMs = (System.nanoTime() - timings.dnsStartNs) / 1_000_000L
                }
            }

            override fun connectStart(call: Call, inetSocketAddress: InetSocketAddress, proxy: Proxy) {
                timings.connectStartNs = System.nanoTime()
            }

            override fun secureConnectStart(call: Call) {
                timings.tlsStartNs = System.nanoTime()
            }

            override fun secureConnectEnd(call: Call, handshake: Handshake?) {
                if (timings.tlsStartNs > 0L) {
                    timings.tlsMs = (System.nanoTime() - timings.tlsStartNs) / 1_000_000L
                }
            }

            override fun connectEnd(
                call: Call,
                inetSocketAddress: InetSocketAddress,
                proxy: Proxy,
                protocol: okhttp3.Protocol?,
            ) {
                if (timings.connectStartNs > 0L) {
                    timings.connectMs = (System.nanoTime() - timings.connectStartNs) / 1_000_000L
                }
            }

            override fun callEnd(call: Call) {
                callTimings.remove(call)
            }

            override fun callFailed(call: Call, ioe: IOException) {
                callTimings.remove(call)
            }
        }
    }

    val interceptor: Interceptor = Interceptor { chain ->
        val request = chain.request()
        val call = chain.call()
        val isSse = isSseRequest(request)
        val redactedPath = redactUrlPath(request.url)
        val startedNs = System.nanoTime()
        try {
            val response: Response = chain.proceed(request)
            val durationMs = (System.nanoTime() - startedNs) / 1_000_000L
            val timings = callTimings[call]
            if (isLoopbackHost(request.url.host)) {
                _adbReverseSuspected.value = false
            }
            record(
                method = request.method,
                path = redactedPath,
                statusCode = response.code,
                durationMs = durationMs,
                isSse = isSse,
                contentType = response.header("Content-Type")?.substringBefore(';'),
                errorSummary = null,
                dnsMs = timings?.dnsMs,
                connectMs = timings?.connectMs,
                tlsMs = timings?.tlsMs,
            )
            response
        } catch (e: IOException) {
            val durationMs = (System.nanoTime() - startedNs) / 1_000_000L
            val timings = callTimings[call]
            if (isLoopbackHost(request.url.host)) {
                _adbReverseSuspected.value = true
            }
            record(
                method = request.method,
                path = redactedPath,
                statusCode = null,
                durationMs = durationMs,
                isSse = isSse,
                contentType = null,
                errorSummary = e::class.simpleName ?: "IOException",
                dnsMs = timings?.dnsMs,
                connectMs = timings?.connectMs,
                tlsMs = timings?.tlsMs,
            )
            throw e
        }
    }

    fun onSseStart(runId: String) {
        val nowNs = System.nanoTime()
        sseStartNs[runId] = nowNs
        synchronized(lock) {
            sseRing.removeAll { it.runId == runId }
            if (sseRing.size >= MAX_SSE_RECORDS) sseRing.removeLast()
            sseRing.addFirst(
                DebugSseRecord(
                    runId = runId,
                    startedAtMs = System.currentTimeMillis(),
                ),
            )
            _sseRecords.value = sseRing.toList()
        }
    }

    fun onSseEvent(runId: String, eventType: String) {
        val safeType = eventType.trim().ifEmpty { "unknown" }.take(32)
        val startNs = sseStartNs[runId]
        val elapsedMs = startNs?.let { (System.nanoTime() - it) / 1_000_000L }
        synchronized(lock) {
            val idx = sseRing.indexOfFirst { it.runId == runId }
            if (idx < 0) return
            val cur = sseRing[idx]
            val updatedCounts = cur.eventCounts.toMutableMap()
            updatedCounts[safeType] = (updatedCounts[safeType] ?: 0) + 1
            sseRing[idx] = cur.copy(
                firstEventMs = cur.firstEventMs ?: elapsedMs,
                frameCount = cur.frameCount + 1,
                eventCounts = updatedCounts,
            )
            _sseRecords.value = sseRing.toList()
        }
    }

    fun onSseEnd(runId: String, status: String) {
        val startNs = sseStartNs.remove(runId)
        val totalMs = startNs?.let { (System.nanoTime() - it) / 1_000_000L }
        synchronized(lock) {
            val idx = sseRing.indexOfFirst { it.runId == runId }
            if (idx < 0) return
            val cur = sseRing[idx]
            sseRing[idx] = cur.copy(
                totalMs = totalMs ?: cur.totalMs,
                status = status.trim().ifEmpty { "eof" }.take(32),
            )
            _sseRecords.value = sseRing.toList()
        }
    }

    internal fun isLoopbackHost(host: String): Boolean = host == "127.0.0.1" || host == "localhost"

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
            sseRing.clear()
            sseStartNs.clear()
            _records.value = emptyList()
            _sseRecords.value = emptyList()
            _adbReverseSuspected.value = false
        }
    }

    @Suppress("LongParameterList")
    private fun record(
        method: String,
        path: String,
        statusCode: Int?,
        durationMs: Long,
        isSse: Boolean,
        contentType: String?,
        errorSummary: String?,
        dnsMs: Long?,
        connectMs: Long?,
        tlsMs: Long?,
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
                dnsMs = dnsMs,
                connectMs = connectMs,
                tlsMs = tlsMs,
            )
            if (ring.size >= MAX_RECORDS) ring.removeLast()
            ring.addFirst(entry)
            _records.value = ring.toList()
        }
    }
}
