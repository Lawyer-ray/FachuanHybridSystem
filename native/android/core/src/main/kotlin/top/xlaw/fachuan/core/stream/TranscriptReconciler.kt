package top.xlaw.fachuan.core.stream

import top.xlaw.fachuan.core.model.AgentHistoryMessage
import top.xlaw.fachuan.core.model.ChatRole
import top.xlaw.fachuan.core.model.CopilotMessage
import top.xlaw.fachuan.core.model.ToolState
import top.xlaw.fachuan.core.model.bool

/**
 * 历史对账：把服务端历史行合并进当前已展示的转录。
 *
 * 与 Apple `TranscriptReconciler.swift` 同口径：调用者先校验账号、归属、订阅与请求代次；
 * 分页只补缺，最新页也绝不代表完整会话。
 *
 * 本地气泡（`serverId == null`）默认保留：流式占位、失败气泡、刚刚发送的提问都不会被
 * 整表覆盖。带 `localTurn` 的本地助手占位在历史里出现同一轮（用户行已回填 `serverId`、
 * 之后最近一条未占用助手行）的落库回复时，被“收编”为同一条气泡（保留稳定 id / 思考 /
 * 引用 / 轮次），避免同一轮出现两条。
 *
 * `superseded`（显式集合或行 metadata 里的 `superseded=true`）会从 shown 与 incoming 两侧剔除，
 * 重生成后的旧回答不会在历史刷新后复活。
 */
object TranscriptReconciler {
    fun merge(
        shown: List<CopilotMessage>,
        rows: List<AgentHistoryMessage>,
        superseded: Set<Int> = emptySet(),
        older: Boolean = false,
    ): List<CopilotMessage> {
        val supersededIds = HashSet<Int>(superseded)
        for (row in rows) {
            if (row.messageId > 0 && row.metadata?.bool("superseded") == true) supersededIds.add(row.messageId)
        }
        val usableRows = rows.filter { it.messageId > 0 && it.messageId !in supersededIds }
        val adopted = adoptUserServerIDs(shown, usableRows)
        val incoming = Transcript.historyToMessages(usableRows)
        val byServerId = HashMap<Int, CopilotMessage>()
        for (message in incoming) {
            val id = message.serverId ?: continue
            if (!byServerId.containsKey(id)) byServerId[id] = message
        }

        val n = adopted.size
        val dropped = BooleanArray(n)
        val claimedServerId = arrayOfNulls<Int>(n)
        val seen = HashSet<Int>()
        val linkedTurns = HashSet<String>()
        val suppressedDuringStream = HashSet<Int>()
        val turnUserServerId = HashMap<String, Int>()
        // 工具行去重（真机 F-02）：本地 serverId=null 的工具卡按 toolCallId 认领历史 tool 行；
        // 已被认领/已存在的 toolCallId 不再以 db-* 重复插入。
        val claimedToolLocal = HashMap<Int, Int>() // local index -> toolCallId 匹配到的 history messageId
        val claimedToolCallIds = HashSet<String>()
        if (!older) {
            for (message in adopted) {
                val turn = message.localTurn
                val sid = message.serverId
                if (message.role == ChatRole.User && turn != null && sid != null &&
                    !turnUserServerId.containsKey(turn)
                ) {
                    turnUserServerId[turn] = sid
                }
            }
        }

        // 第一遍：已有 serverId 的 shown 气泡占住对应行（重复 serverId 只留第一条；superseded 剔除）。
        for (index in 0 until n) {
            val old = adopted[index]
            val sid = old.serverId ?: continue
            if (sid in supersededIds) {
                dropped[index] = true
                continue
            }
            if (!seen.add(sid)) {
                dropped[index] = true
                continue
            }
            if (!older) {
                val fresh = byServerId[sid]
                val turn = old.localTurn
                if (fresh != null && old.role == ChatRole.Assistant && turn != null &&
                    old.role == fresh.role && compatibleAgent(old.agentKind, fresh.agentKind)
                ) {
                    linkedTurns.add(turn)
                }
            }
        }

        // 第一遍补：本地工具卡（无 serverId、带 toolCallId）与历史 tool 行一一配对。
        if (!older) {
            val incomingToolsByCallId = HashMap<String, Int>()
            for (row in usableRows) {
                if (row.role.lowercase() == "tool" && row.messageId > 0 && row.messageId !in seen) {
                    val callId = Transcript.historyToMessages(listOf(row)).firstOrNull()?.toolCallId.orEmpty()
                    if (callId.isNotEmpty() && !incomingToolsByCallId.containsKey(callId)) {
                        incomingToolsByCallId[callId] = row.messageId
                    }
                }
            }
            for (index in 0 until n) {
                val old = adopted[index]
                if (old.serverId != null || old.role != ChatRole.Tool) continue
                val callId = old.toolCallId.orEmpty()
                if (callId.isEmpty()) continue
                val hit = incomingToolsByCallId[callId] ?: continue
                if (hit in seen) continue
                claimedToolLocal[index] = hit
                claimedToolCallIds.add(callId)
                seen.add(hit)
            }
        }

        // 第二遍：本地助手占位（无 serverId、带 localTurn）在历史里找到同一轮落库行时：
        // - 非流式（失败/中断占位）→ 收编为同一条气泡（保留稳定 id/思考/引用/轮次）；
        // - 流式中占位 → 保留占位，并压住历史里那条尚未到齐的快照行，避免同一轮显示两条。
        if (!older) {
            for (index in 0 until n) {
                val old = adopted[index]
                if (old.serverId != null || old.role != ChatRole.Assistant) continue
                val turn = old.localTurn ?: continue
                if (turn in linkedTurns) continue
                val anchor = turnUserServerId[turn] ?: continue
                val candidate = byServerId.entries
                    .filter { (id, fresh) ->
                        id > anchor && id !in seen && fresh.role == ChatRole.Assistant &&
                            fresh.content.isNotEmpty() && compatibleAgent(old.agentKind, fresh.agentKind)
                    }
                    .minByOrNull { it.key } ?: continue
                linkedTurns.add(turn)
                if (old.streaming) {
                    suppressedDuringStream.add(candidate.key)
                } else {
                    claimedServerId[index] = candidate.key
                    seen.add(candidate.key)
                }
            }
        }

        val prior = ArrayList<CopilotMessage>(n)
        for (index in 0 until n) {
            if (dropped[index]) continue
            val old = adopted[index]
            val claimedTool = claimedToolLocal[index]
            if (claimedTool != null) {
                val fresh = byServerId[claimedTool]
                if (fresh != null) {
                    prior.add(mergeToolRow(old, fresh, claimedTool))
                    continue
                }
            }
            val claimed = claimedServerId[index]
            if (claimed != null) {
                val fresh = byServerId[claimed]
                if (fresh != null) {
                    prior.add(
                        updating(old, fresh).copy(
                            serverId = claimed,
                            localTurn = old.localTurn,
                            isLocalCopy = old.isLocalCopy,
                        ),
                    )
                    continue
                }
            }
            val sid = old.serverId
            if (sid == null) {
                val turn = old.localTurn
                if (!older && old.role == ChatRole.User && turn != null && turn in linkedTurns) {
                    prior.add(old.copy(isLocalCopy = true))
                } else {
                    prior.add(old)
                }
                continue
            }
            if (older) {
                prior.add(old)
                continue
            }
            if (old.role == ChatRole.Tool && old.toolCallId.orEmpty() in claimedToolCallIds) {
                // 本地工具卡已认领同 toolCallId 的历史行 → 旧的 serverId 工具卡不再重复展示。
                continue
            }
            val fresh = byServerId[sid]
            if (fresh == null) {
                prior.add(old)
                continue
            }
            if (old.role != fresh.role || !compatibleAgent(old.agentKind, fresh.agentKind)) {
                prior.add(old)
                continue
            }
            if (old.role == ChatRole.Tool) {
                prior.add(mergeToolRow(old, fresh, sid))
                continue
            }
            prior.add(updating(old, fresh))
        }

        val newRows = incoming.filter { row ->
            val id = row.serverId ?: return@filter false
            if (id in suppressedDuringStream) return@filter false
            val callId = row.toolCallId.orEmpty()
            if (row.role == ChatRole.Tool && callId.isNotEmpty() && callId in claimedToolCallIds) return@filter false
            seen.add(id)
        }.sortedBy { it.serverId ?: Int.MAX_VALUE }

        if (older) return newRows + prior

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

    private fun compatibleAgent(oldAgent: String?, freshAgent: String?): Boolean =
        oldAgent == null || freshAgent == null || oldAgent == freshAgent

    /**
     * 把服务端历史里的 user 消息主键回填到本地刚发送的 user 气泡上（只补 `serverId`，
     * 不改稳定 `id`、不插重复行）。按 messageId 先序、每个服务端 user 行只用一次。
     */
    fun adoptUserServerIDs(shown: List<CopilotMessage>, rows: List<AgentHistoryMessage>): List<CopilotMessage> {
        val serverUsers = rows
            .filter { it.messageId > 0 && it.role.lowercase() == "user" && it.metadata?.bool("superseded") != true }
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
            if (message.role != ChatRole.User || message.serverId != null || message.isLocalCopy) continue
            val body = message.content.trim()
            val hit = serverUsers.firstOrNull { (id, content) ->
                id !in used && content.trim() == body
            } ?: continue
            out[index] = message.copy(serverId = hit.first)
            used.add(hit.first)
        }
        return out
    }

    /**
     * 工具行合并（真机 F-02）：同 toolCallId 的本地卡与历史行合并成一条，保留稳定 id、localTurn、
     * 本地已结算的终态（Stopped）与起止时间；历史结果到达时回填正文/err 状态。
     */
    private fun mergeToolRow(old: CopilotMessage, fresh: CopilotMessage, serverId: Int): CopilotMessage {
        if (old.streaming) {
            // 仍在流的本地工具卡：补上落库主键与已到的结果/名称，但保留 streaming 让实时流继续结算。
            return old.copy(
                serverId = serverId,
                toolName = fresh.toolName ?: old.toolName,
                toolCallId = fresh.toolCallId ?: old.toolCallId,
                content = if (old.content.isEmpty()) fresh.content else old.content,
                toolState = old.toolState ?: fresh.toolState,
                toolEndedAt = old.toolEndedAt ?: fresh.toolEndedAt,
                localTurn = old.localTurn,
            )
        }
        val localTerminal = old.toolState == ToolState.Stopped
        val freshState = fresh.toolState ?: old.toolState
        return fresh.copy(
            id = old.id,
            serverId = serverId,
            agentKind = fresh.agentKind ?: old.agentKind,
            toolName = fresh.toolName ?: old.toolName,
            toolCallId = fresh.toolCallId ?: old.toolCallId,
            toolState = if (localTerminal) ToolState.Stopped else freshState,
            toolStartedAt = old.toolStartedAt ?: fresh.toolStartedAt,
            toolEndedAt = if (localTerminal) {
                (old.toolEndedAt ?: fresh.toolEndedAt)
            } else {
                (
                    fresh.toolEndedAt
                        ?: old.toolEndedAt
                    )
            },
            toolArgs = fresh.toolArgs ?: old.toolArgs,
            localTurn = old.localTurn,
            content = if (fresh.content.isEmpty() && old.content.isNotEmpty()) old.content else fresh.content,
            truncated = old.truncated && fresh.content.isEmpty(),
        )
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
            citations = Transcript.mergeCitations(old.citations, fresh.citations),
            contextUsedTokens = old.contextUsedTokens,
            contextTotalTokens = old.contextTotalTokens,
            localTurn = old.localTurn,
            isLocalCopy = old.isLocalCopy,
            activityLog = if (old.activityLog.isNotEmpty()) old.activityLog else fresh.activityLog,
            compactionNotices = old.compactionNotices.ifEmpty { fresh.compactionNotices },
            usage = old.usage ?: fresh.usage,
            metaSessionId = old.metaSessionId ?: fresh.metaSessionId,
            metaAgents = if (old.metaAgents.isNotEmpty()) old.metaAgents else fresh.metaAgents,
            uiActionLog = if (old.uiActionLog.isNotEmpty()) old.uiActionLog else fresh.uiActionLog,
            superseded = old.superseded || fresh.superseded,
            sendSnapshotId = old.sendSnapshotId ?: fresh.sendSnapshotId,
        )
    }
}
