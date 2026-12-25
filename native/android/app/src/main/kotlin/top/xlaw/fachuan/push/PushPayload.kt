package top.xlaw.fachuan.push

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import top.xlaw.fachuan.core.model.FachuanJson

/**
 * UnifiedPush 远程推送的最小脱敏载荷（REVIEW §6「隐私红线」）。
 *
 * 后端经 Cloudflare 边缘发来的 JSON（decrypted=false 也按明文解析）：
 * `{v:1, kind, session_id, ts}`。**绝不携带会话标题、案名、当事人、工具参数、错误详情**。
 * 未知字段忽略；未知 kind 直接丢弃（不弹通知）。
 */
@Serializable
data class PushPayload(
    val v: Int = 1,
    val kind: String = "",
    @SerialName("session_id") val sessionId: String = "",
    val ts: Long = 0,
) {
    val notifyKind: PushKind?
        get() = PushKind.fromWire(kind)
}

enum class PushKind(val wire: String) {
    ApprovalPending("approval_pending"),
    TaskDone("task_done"),
    TaskFailed("task_failed"),
    ;

    companion object {
        fun fromWire(raw: String): PushKind? = entries.firstOrNull { it.wire == raw }
    }
}

object PushPayloadParser {
    /** 解析后端推送 JSON；非法/未知 kind/空 session_id 返回 null（不抛）。 */
    fun parse(raw: ByteArray): PushPayload? {
        if (raw.isEmpty() || raw.size > MAX_BYTES) return null
        return try {
            val text = String(raw, Charsets.UTF_8)
            val payload = FachuanJson.decodeFromString(PushPayload.serializer(), text)
            if (payload.notifyKind == null) return null
            if (payload.sessionId.isBlank()) return null
            payload
        } catch (_: Exception) {
            null
        }
    }

    const val MAX_BYTES = 4096
}
