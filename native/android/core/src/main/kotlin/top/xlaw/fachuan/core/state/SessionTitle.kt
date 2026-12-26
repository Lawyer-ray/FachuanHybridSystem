package top.xlaw.fachuan.core.state

/**
 * 会话标题展示判定（纯逻辑，对齐后端 `apps/agent/services/chat/stream.py:auto_title`）。
 *
 * 新建会话的标题默认取首条用户消息前 30 字，因此聊天页里若再显示一次标题，
 * 会和首条消息气泡完全重复（截图为「左上角 你认识我吗 + 气泡 你认识我吗」）。
 * 这里只在标题看起来是自动生成时返回 `true`，由 UI 隐藏重复标题；用户手动重命名过的
 * 标题仍会展示。
 */
object SessionTitle {
    /** 与后端 `AUTO_TITLE_LIMIT` 同口径：首条消息前 30 个字符。 */
    const val AUTO_TITLE_LIMIT = 30

    private val ANCHOR_PREFIXES = listOf(
        "[当前业务：",
        "[当前业务:",
        "[当前页面：",
        "[当前页面:",
        "[已引用文件：",
        "[已引用文件:",
        "[已引用目录：",
        "[已引用目录:",
        "[已引用选段：",
        "[已引用选段:",
        "[已上传附件：",
        "[已上传附件:",
    )

    /** 剥掉前端注入的业务锚点首行，和后端 `auto_title` 一致。 */
    fun stripAnchorBlock(message: String): String {
        val src = message.trim()
        for (lead in ANCHOR_PREFIXES) {
            if (src.startsWith(lead)) {
                val newline = src.indexOf('\n')
                return if (newline >= 0) src.substring(newline + 1).trim() else ""
            }
        }
        return src
    }

    /**
     * 聊天页元信息条要不要显示会话标题：标题为空、或只是首条用户消息的自动截断时不显示，
     * 避免它与下方首条用户消息气泡重复；用户手动重命名过的标题照常显示。
     */
    fun shouldShowHeader(title: String, firstUserMessage: String?): Boolean {
        val trimmed = title.trim()
        if (trimmed.isEmpty()) return false
        return !looksAutoDerived(trimmed, firstUserMessage)
    }

    /**
     * 会话标题是否只是首条用户消息的自动截断（而不是用户自定义标题）。
     *
     * - 消息剥掉锚点块后按 30 字截断，与标题完全相同 → 视为自动标题；
     * - 任一为空、或标题不匹配 → 不是自动标题（正常展示）。
     */
    fun looksAutoDerived(title: String, firstUserMessage: String?): Boolean {
        val normalizedTitle = title.trim()
        if (normalizedTitle.isEmpty()) return false
        val message = firstUserMessage?.let(::stripAnchorBlock)?.trim().orEmpty()
        if (message.isEmpty()) return false
        return message.take(AUTO_TITLE_LIMIT).trim() == normalizedTitle
    }
}
