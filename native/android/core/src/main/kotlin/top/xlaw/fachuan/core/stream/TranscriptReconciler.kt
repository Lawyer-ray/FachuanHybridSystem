package top.xlaw.fachuan.core.stream

import top.xlaw.fachuan.core.model.AgentHistoryMessage
import top.xlaw.fachuan.core.model.ChatRole
import top.xlaw.fachuan.core.model.CopilotMessage
import top.xlaw.fachuan.core.model.bool

/**
 * 历史对账：把服务端历史行合并进当前已展示的转录。
 *
 * 与 Apple `TranscriptReconciler.swift` 同口径：调用者先校验账号、归属、订阅与请求代次；
 * 分页只补缺，最新页也绝不代表完整会话。
 */
object TranscriptReconciler {
    fun merge(shown: List<CopilotMessage>, rows: List<AgentHistoryMessage>): List<CopilotMessage> {
        val adopted = adoptUserServerIDs(shown, rows)
        val incoming = Transcript.historyToMessages(
            rows.filter { it.messageId > 0 && it.metadata?.bool("superseded") != true },
        )
        val byServerId = HashMap<Int, CopilotMessage>()
        for (message in incoming) {
            val id = message.serverId ?: continue
            if (!byServerId.containsKey(id)) byServerId[id] = message
        }
        val seen = HashSet<Int>()
        val prior = adopted.mapNotNull { old ->
            val id = old.serverId ?: return@mapNotNull old
            if (!seen.add(id)) return@mapNotNull null
            val fresh = byServerId[id] ?: return@mapNotNull old
            val agentKindConflict =
                old.agentKind != null && fresh.agentKind != null && old.agentKind != fresh.agentKind
            if (old.role != fresh.role || agentKindConflict) return@mapNotNull old
            updating(old, fresh)
        }
        val newRows = incoming.filter { row ->
            val id = row.serverId ?: return@filter false
            seen.add(id)
        }.sortedBy { it.serverId ?: Int.MAX_VALUE }

        val result = ArrayList<CopilotMessage>(prior.size + newRows.size)
        var next = 0
        for (old in prior) {
            val id = old.serverId
            if (id != null) {
                while (next < newRows.size) {
                    val earlier = newRows[next].serverId
                    if (earlier != null && earlier < id) {
                        result.add(newRows[next])
                        next += 1
                    } else {
                        break
                    }
                }
            }
            result.add(old)
        }
        while (next < newRows.size) {
            result.add(newRows[next])
            next += 1
        }
        return result
    }

    /**
     * 把服务端历史里的 user 消息主键回填到本地刚发送的 user 气泡上（只补 `serverId`，
     * 不改稳定 `id`、不插重复行）。按 messageId 先序、每个服务端 user 行只用一次。
     */
    fun adoptUserServerIDs(shown: List<CopilotMessage>, rows: List<AgentHistoryMessage>): List<CopilotMessage> {
        val serverUsers = rows
            .filter { it.messageId > 0 && it.role.lowercase() == "user" }
            .sortedBy { it.messageId }
            .map { row ->
                val body = Transcript.userBubble("db-${row.messageId}", row.content).content
                row.messageId to body
            }
        if (serverUsers.isEmpty()) return shown
        val used = HashSet<Int>()
        for (message in shown) {
            if (message.role == ChatRole.User) message.serverId?.let { used.add(it) }
        }
        val out = shown.toMutableList()
        for (index in out.indices) {
            val message = out[index]
            if (message.role != ChatRole.User || message.serverId != null) continue
            val body = message.content.trim()
            val hit = serverUsers.firstOrNull { (id, content) ->
                id !in used && content.trim() == body
            } ?: continue
            out[index] = message.copy(serverId = hit.first)
            used.add(hit.first)
        }
        return out
    }

    private fun updating(old: CopilotMessage, fresh: CopilotMessage): CopilotMessage {
        // 流式占位、空落库行、落后的截断快照都不是替换当前内容的证据。
        if (old.streaming) return old
        if (fresh.content.isEmpty() && old.content.isNotEmpty()) return old
        if (old.role == ChatRole.Assistant && old.content.isNotEmpty()) {
            if (fresh.truncated && (!old.truncated || old.content.length > fresh.content.length)) return old
            if (fresh.finishReason == null && fresh.content.length < old.content.length) return old
        }
        return fresh.copy(
            id = old.id,
            agentKind = fresh.agentKind ?: old.agentKind,
            finishReason = fresh.finishReason ?: old.finishReason,
            failed = fresh.finishReason == "error" ||
                (old.failed && fresh.finishReason == null && fresh.truncated),
            thinking = old.thinking,
            thinkingDone = old.thinkingDone,
            citations = Transcript.narrowCitations(old.citations + fresh.citations),
            contextUsedTokens = old.contextUsedTokens,
            contextTotalTokens = old.contextTotalTokens,
        )
    }
}
