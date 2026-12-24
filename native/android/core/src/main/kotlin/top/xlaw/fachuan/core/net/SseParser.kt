package top.xlaw.fachuan.core.net

import kotlinx.serialization.json.Json
import top.xlaw.fachuan.core.model.AgentStreamEvent
import top.xlaw.fachuan.core.model.SSEFrame

/**
 * 字节级 SSE 解析器（REVIEW §3 不变量、lanes/backend-contract.md §4.1）。
 *
 * 规则（必须逐条成立）：
 * - 只在遇到 `0x0A` 时解一行（跨 chunk 的 UTF-8 多字节字符必须拼完整再解码）
 * - 行尾 `\r` 去掉，行首 BOM 去掉
 * - 空行派发一帧；多行 `data:` 用 `\n` 拼接；`:` 注释忽略；`event:` 忽略（类型以 JSON `type` 为准）
 * - `id:` trim 后解析整数（非数字忽略）
 * - EOF：先 flush 未换行的残行，再 flush 残帧
 * - 坏帧 / 坏 JSON 跳过，不终止流
 * - 未知 `type` 保留为 `type = "unknown"`（raw 仍由上层决定）
 */
class SseParser(
    private val json: Json = Json {
        ignoreUnknownKeys = true
        isLenient = true
    },
    private val onFrame: (SSEFrame) -> Unit,
) {
    private val lineBytes = ArrayList<Byte>(128)
    private var frameId: Long? = null
    private val dataLines = ArrayList<String>(4)

    fun feed(bytes: ByteArray, offset: Int = 0, length: Int = bytes.size) {
        var i = offset
        val end = offset + length
        while (i < end) {
            val b = bytes[i]
            i += 1
            if (b == LF) {
                val line = decodeLine(lineBytes)
                lineBytes.clear()
                consumeLine(line)
            } else {
                lineBytes.add(b)
            }
        }
    }

    fun feed(text: String) = feed(text.toByteArray(Charsets.UTF_8))

    /** 流结束：flush 残行与残帧。 */
    fun finish() {
        if (lineBytes.isNotEmpty()) {
            val line = decodeLine(lineBytes)
            lineBytes.clear()
            consumeLine(line)
        }
        dispatch()
    }

    private fun decodeLine(bytes: List<Byte>): String {
        var size = bytes.size
        if (size > 0 && bytes[size - 1] == CR) size -= 1
        val arr = ByteArray(size)
        for (i in 0 until size) arr[i] = bytes[i]
        var line = String(arr, Charsets.UTF_8)
        if (line.startsWith("\uFEFF")) line = line.substring(1)
        return line
    }

    private fun consumeLine(line: String) {
        if (line.isEmpty()) {
            dispatch()
            return
        }
        if (line.startsWith(":")) return

        val colon = line.indexOf(':')
        val field: String
        val value: String
        if (colon >= 0) {
            field = line.substring(0, colon)
            val rest = line.substring(colon + 1)
            value = if (rest.startsWith(" ")) rest.substring(1) else rest
        } else {
            field = line
            value = ""
        }
        when (field) {
            "id" -> value.trim().toLongOrNull()?.let { frameId = it }
            "data" -> dataLines.add(value)
            else -> Unit // event / retry / 未知字段：忽略
        }
    }

    private fun dispatch() {
        if (dataLines.isEmpty()) {
            frameId = null
            return
        }
        val payload = dataLines.joinToString("\n")
        val id = frameId
        frameId = null
        dataLines.clear()

        val event = try {
            json.decodeFromString(AgentStreamEvent.serializer(), payload)
        } catch (_: Exception) {
            return // 坏帧跳过，不终止流
        }
        val normalized = if (KNOWN_TYPES.contains(event.type)) event else event.copy(type = "unknown")
        onFrame(SSEFrame(id = id, event = normalized))
    }

    companion object {
        val KNOWN_TYPES: Set<String> = setOf(
            "meta", "activity", "delta", "thinking", "tool_call", "tool_result",
            "tool_cancelled", "approval_request", "usage", "question_request",
            "ui_action", "ui_snapshot_request", "compaction", "citations", "error",
            "unknown", "done",
        )
        private const val LF: Byte = 0x0A
        private const val CR: Byte = 0x0D
    }
}
