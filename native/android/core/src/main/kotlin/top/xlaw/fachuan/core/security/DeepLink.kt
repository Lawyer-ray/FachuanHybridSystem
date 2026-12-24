package top.xlaw.fachuan.core.security

/**
 * `fachuan://` 深链解析与校验（与 Apple `FachuanDeepLink.swift` 同构）。
 *
 * 外部可触发的攻击面：拒绝百分号编码的分隔符 / 点段，按解码后的单段白名单校验，
 * 只产出导航目的地，不携带任何「动作」参数（REVIEW §3 深链白名单）。
 */
object DeepLink {
    const val SCHEME = "fachuan"
    const val MAX_PATH_LENGTH = 256
    const val MAX_COMPONENTS = 8

    /** 与 `frontend/src/app/paths.ts` 首段对齐的站内路由白名单。 */
    val allowedWebRoots: Set<String> =
        setOf(
            "cases",
            "projects",
            "clients",
            "settings",
            "bot",
            "material-prep",
            "inbox",
            "assistant",
            "demo",
        )

    sealed interface Destination : java.io.Serializable {
        data object TaskCenter : Destination

        data class Session(val sessionId: String) : Destination

        data class CaseDetail(val caseId: Int) : Destination

        data class ContractDetail(val contractId: Int) : Destination

        data class Web(val path: String) : Destination

        data object WechatIntake : Destination

        data object NewChat : Destination

        data class ShareIntake(val batchId: String) : Destination
    }

    /**
     * 解析完整 URL 字符串；非法输入返回 `null`。
     * 仅接受 `fachuan://host[/seg1/seg2...]`，拒绝 query / fragment / userinfo / port。
     */
    fun parse(rawUrl: String): Destination? {
        val prefix = "$SCHEME://"
        if (!rawUrl.startsWith(prefix, ignoreCase = true)) return null
        val rest = rawUrl.substring(prefix.length)
        if (rest.isEmpty() || rest.length > MAX_PATH_LENGTH) return null
        if (rest.contains('?') || rest.contains('#')) return null

        val rawPath = rest.substringBefore('?')
        val lowered = rawPath.lowercase()
        if (lowered.contains("%2f") || lowered.contains("%5c") || lowered.contains("%2e")) return null

        val parts = rawPath.split('/').filter { it.isNotEmpty() }
        val host = parts.firstOrNull()?.lowercase() ?: return null
        val segments = parts.drop(1)
        if (segments.size > MAX_COMPONENTS) return null
        for (segment in segments) {
            if (!isValidSegment(segment)) return null
        }
        if (rawPath.contains("//")) return null
        if (rawPath.contains("@") || rawPath.contains(":")) return null

        return when (host) {
            "task-center", "tasks" -> {
                if (segments.isEmpty()) Destination.TaskCenter else null
            }

            "session" -> {
                segments.singleOrNull()?.let { Destination.Session(it) }
            }

            "case" -> {
                segments
                    .singleOrNull()
                    ?.toIntOrNull()
                    ?.takeIf { it > 0 }
                    ?.let { Destination.CaseDetail(it) }
            }

            "contract" -> {
                segments
                    .singleOrNull()
                    ?.toIntOrNull()
                    ?.takeIf { it > 0 }
                    ?.let { Destination.ContractDetail(it) }
            }

            "web" -> {
                if (segments.isEmpty()) {
                    Destination.Web("/")
                } else if (allowedWebRoots.contains(segments.first())) {
                    Destination.Web("/" + segments.joinToString("/"))
                } else {
                    null
                }
            }

            "wechat-intake" -> {
                if (segments.isEmpty()) Destination.WechatIntake else null
            }

            "new-chat" -> {
                if (segments.isEmpty()) Destination.NewChat else null
            }

            "share-intake" -> {
                segments
                    .singleOrNull()
                    ?.takeIf { isValidBatchId(it) }
                    ?.let { Destination.ShareIntake(it) }
            }

            else -> {
                null
            }
        }
    }

    /** 单段白名单：ASCII 字母数字与 `- . _ ~`，拒绝点段、空段、控制字符。 */
    internal fun isValidSegment(segment: String): Boolean {
        if (segment.isEmpty() || segment == "." || segment == ".." || segment.length > 128) return false
        return segment.all { ch ->
            ch in '0'..'9' || ch in 'A'..'Z' || ch in 'a'..'z' ||
                ch == '-' || ch == '.' || ch == '_' || ch == '~'
        }
    }

    private fun isValidBatchId(batchId: String): Boolean = batchId.length in 1..64 &&
        batchId.all { it in '0'..'9' || it in 'A'..'Z' || it in 'a'..'z' || it == '-' || it == '_' }
}
