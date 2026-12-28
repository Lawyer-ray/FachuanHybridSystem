package top.xlaw.fachuan.core.state

import top.xlaw.fachuan.core.model.ChatRole
import top.xlaw.fachuan.core.model.CopilotMessage

/**
 * 会话内查找的单条命中（对齐 Apple `SessionFindHit`）：
 * `messageId` 用于跳转到对应消息，`snippet` 为命中词前后上下文的单行摘要，`isUser` 区分角色小标。
 */
data class SessionFindHit(val messageId: String, val snippet: String, val isUser: Boolean)

/** 查找命中的高亮分段（保留原文大小写，对齐 Apple `SessionFindHighlightSegment`）。 */
data class SessionFindSegment(val text: String, val isMatch: Boolean)

/**
 * 会话内查找（Ctrl+F / ⌘F）纯逻辑，对齐 Apple `SessionFindLayout` 与 `SessionFindNavigation`：
 * - 只查当前已加载消息的 `content`（不查 thinking/tool），每消息最多 1 个命中，保持消息顺序；
 * - 信息条文案明确标注「已加载 N 条 · 仅当前会话」，不冒充服务端全文搜索；
 * - 命中词大小写不敏感，snippet 保留原文大小写并把换行折成空格。
 */
object SessionFindPolicy {
    const val DEFAULT_LEADING: Int = 24
    const val DEFAULT_TRAILING: Int = 36

    /** 在正文中截取命中词前后上下文；关键词空白或正文不含（大小写不敏感）返回 null。 */
    fun snippet(
        body: String,
        keyword: String,
        leading: Int = DEFAULT_LEADING,
        trailing: Int = DEFAULT_TRAILING,
    ): String? {
        val trimmed = keyword.trim()
        if (trimmed.isEmpty()) return null
        val matchStart = body.indexOf(trimmed, ignoreCase = true)
        if (matchStart < 0) return null
        val matchEnd = matchStart + trimmed.length
        val start = maxOf(0, matchStart - leading.coerceAtLeast(0))
        val end = minOf(body.length, matchEnd + trailing.coerceAtLeast(0))
        return body.substring(start, end).replace('\n', ' ')
    }

    /** 在当前已加载消息中查找：只查 [CopilotMessage.content]，每消息最多 1 个命中，保持消息顺序。 */
    fun findHits(messages: List<CopilotMessage>, keyword: String): List<SessionFindHit> {
        val trimmed = keyword.trim()
        if (trimmed.isEmpty()) return emptyList()
        return messages.mapNotNull { message ->
            val snippet = snippet(message.content, trimmed) ?: return@mapNotNull null
            SessionFindHit(
                messageId = message.id,
                snippet = snippet,
                isUser = message.role == ChatRole.User,
            )
        }
    }

    /** 把 snippet 拆成普通/命中交替段（大小写不敏感，保留原文大小写）；空 snippet 返回空列表。 */
    fun highlightedSegments(snippet: String, keyword: String): List<SessionFindSegment> {
        if (snippet.isEmpty()) return emptyList()
        val trimmed = keyword.trim()
        if (trimmed.isEmpty()) return listOf(SessionFindSegment(snippet, isMatch = false))
        val segments = ArrayList<SessionFindSegment>()
        var cursor = 0
        while (cursor < snippet.length) {
            val matchStart = snippet.indexOf(trimmed, startIndex = cursor, ignoreCase = true)
            if (matchStart < 0) break
            if (matchStart > cursor) {
                segments.add(SessionFindSegment(snippet.substring(cursor, matchStart), isMatch = false))
            }
            val matchEnd = matchStart + trimmed.length
            segments.add(SessionFindSegment(snippet.substring(matchStart, matchEnd), isMatch = true))
            cursor = matchEnd
        }
        if (cursor < snippet.length) {
            segments.add(SessionFindSegment(snippet.substring(cursor), isMatch = false))
        }
        return segments
    }

    /** 命中序号步进：空列表恒为 0，否则钳制在 `0..count-1`。 */
    fun stepped(index: Int, delta: Int, count: Int): Int {
        if (count <= 0) return 0
        return (index + delta).coerceIn(0, count - 1)
    }

    fun scopeText(loadedCount: Int): String = "已加载 ${loadedCount.coerceAtLeast(0)} 条 · 仅当前会话"

    fun hitCountText(count: Int): String = "找到 ${count.coerceAtLeast(0)} 处"

    fun indexBadgeText(index: Int, count: Int): String? {
        if (count <= 0) return null
        val clamped = index.coerceIn(0, count - 1)
        return "${clamped + 1} / $count"
    }

    fun emptyHint(hasKeyword: Boolean): String = if (hasKeyword) "当前已加载内容中没有找到匹配" else "输入关键词开始查找"

    fun emptyHintDetail(loadedCount: Int): String = "在当前已加载的 ${loadedCount.coerceAtLeast(0)} 条消息中查找"
}
