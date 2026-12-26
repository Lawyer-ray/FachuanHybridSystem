package top.xlaw.fachuan.debug

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

/** 脱敏 WebView 双桥与加载错误元数据记录（绝不记录 token / cookie / 控制台业务正文）。 */
data class DebugWebRecord(
    val id: Long,
    val timestampMs: Long,
    val kind: String,
    val detail: String,
    val durationMs: Long? = null,
    val isError: Boolean = false,
)

object DebugWebInspector {
    private const val MAX_RECORDS = 30
    private val lock = Any()
    private val ring = ArrayDeque<DebugWebRecord>(MAX_RECORDS)
    private var nextId = 1L

    private val _records = MutableStateFlow<List<DebugWebRecord>>(emptyList())
    val records: StateFlow<List<DebugWebRecord>> = _records.asStateFlow()

    fun record(kind: String, detail: String, durationMs: Long? = null, isError: Boolean = false) {
        val safeKind = kind.trim().ifEmpty { "web" }.take(24)
        // 剥除查询参数，防意外泄漏 ticket / token
        val safeDetail = detail.substringBefore('?').trim().take(120)
        synchronized(lock) {
            val entry = DebugWebRecord(
                id = nextId++,
                timestampMs = System.currentTimeMillis(),
                kind = safeKind,
                detail = safeDetail,
                durationMs = durationMs,
                isError = isError,
            )
            if (ring.size >= MAX_RECORDS) ring.removeLast()
            ring.addFirst(entry)
            _records.value = ring.toList()
        }
    }

    fun clear() {
        synchronized(lock) {
            ring.clear()
            _records.value = emptyList()
        }
    }
}
