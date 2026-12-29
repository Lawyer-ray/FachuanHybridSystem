import Foundation

/// 调用者先校验账号、归属、订阅与请求代次。分页只补缺，最新页也绝不代表完整会话。
enum TranscriptReconciler {
    enum Page { case latest, older }

    static func merge(_ shown: [CopilotMessage], rows: [AgentHistoryMessage], page: Page = .latest,
                      superseded: Set<Int> = []) -> [CopilotMessage] {
        let incoming = Transcript.historyToMessages(rows.filter {
            $0.messageId > 0 && !superseded.contains($0.messageId) && $0.metadata?["superseded"] != .bool(true)
        })
        var byID: [Int: CopilotMessage] = [:]
        for message in incoming {
            if let id = message.serverId { byID[id] = message }
        }
        var seen: Set<Int> = []
        var linkedTurns: Set<UUID> = []
        let prior = shown.compactMap { old -> CopilotMessage? in
            guard let id = old.serverId else { return old }
            guard !superseded.contains(id), seen.insert(id).inserted else { return nil }
            guard page == .latest, let fresh = byID[id], old.role == fresh.role,
                  old.agentKind == nil || fresh.agentKind == nil || old.agentKind == fresh.agentKind else { return old }
            if old.role == .assistant, let turn = old.localTurn { linkedTurns.insert(turn) }
            return updating(old, with: fresh)
        }
        let newRows = incoming.filter { row in
            guard let id = row.serverId else { return false }
            return seen.insert(id).inserted
        }
        if page == .older { return newRows + prior }

        // ID 用于排序和稳定合并，不用来猜测哪个 user 对应哪个 assistant。服务端提问与
        // 本地副本同时存在时，副本单独折叠，仍能找回内容、引用和原 SwiftUI 锚点。
        let hasUserRows = incoming.contains { $0.role == .user }
        var result: [CopilotMessage] = []
        var next = newRows.startIndex
        for var old in prior {
            if hasUserRows, old.role == .user, old.serverId == nil,
               let turn = old.localTurn, linkedTurns.contains(turn) { old.isLocalCopy = true }
            if let id = old.serverId {
                while next < newRows.endIndex, let earlier = newRows[next].serverId, earlier < id {
                    result.append(newRows[next])
                    next += 1
                }
            }
            result.append(old)
        }
        result.append(contentsOf: newRows[next...])
        return result
    }

    /// 把服务端最新一页里的 user 消息主键回填到本会话刚发送的本地气泡上。
    ///
    /// 正常完成的流只会通过 `done.message_id` 给助手消息带上 serverId；用户消息在落库后
    /// 没有回执帧，不回填的话当前会话的 `turn` 映射永远停留在「未落库」上，评审/综合会被
    /// 误阻断到用户重新切会话为止。这里只补 `serverId`，不改气泡稳定 ID、不插入重复行，
    /// 避免把本人都已经看到的提问折叠成「本地提问副本」。
    static func adoptUserServerIDs(_ shown: [CopilotMessage], rows: [AgentHistoryMessage]) -> [CopilotMessage] {
        // 首次打开和已对齐的会话直接交给 merge，无需再解析一遍整页提问。
        let pending = shown.indices.filter { shown[$0].role == .user && !shown[$0].isLocalCopy && shown[$0].serverId == nil }
        guard !pending.isEmpty else { return shown }
        let serverUsers = rows
            .filter { $0.messageId > 0 && $0.role.lowercased() == "user" }
            .sorted { $0.messageId < $1.messageId }
            .map {
                let message = Transcript.userBubble(id: "db-\($0.messageId)", content: $0.content)
                return (id: $0.messageId, body: message.content.trimmingCharacters(in: .whitespacesAndNewlines))
            }
        guard !serverUsers.isEmpty else { return shown }
        var used = Set<Int>()
        for message in shown where message.role == .user {
            if let id = message.serverId { used.insert(id) }
        }
        var out = shown
        for index in pending {
            let body = out[index].content.trimmingCharacters(in: .whitespacesAndNewlines)
            guard let hit = serverUsers.first(where: { !used.contains($0.id) && $0.body == body }) else { continue }
            out[index].serverId = hit.id
            used.insert(hit.id)
        }
        return out
    }

    private static func updating(_ old: CopilotMessage, with fresh: CopilotMessage) -> CopilotMessage {
        // 流式占位、空落库行、落后的截断快照都不是替换当前内容的证据。
        guard !old.streaming, !fresh.content.isEmpty || old.content.isEmpty else { return old }
        if old.role == .assistant, !old.content.isEmpty {
            if fresh.truncated && (!old.truncated || old.content.count > fresh.content.count) { return old }
            if fresh.finishReason == nil && fresh.content.count < old.content.count { return old }
        }
        var message = fresh
        message.id = old.id
        message.localTurn = old.localTurn
        message.agentKind = fresh.agentKind ?? old.agentKind
        message.model = fresh.model ?? old.model
        message.finishReason = fresh.finishReason ?? old.finishReason
        message.failed = message.finishReason == "error" || (old.failed && fresh.finishReason == nil && fresh.truncated)
        message.thinking = old.thinking
        message.thinkingDone = old.thinkingDone
        message.citations = Transcript.mergeCitations(old.citations, fresh.citations)
        message.contextTotalTokens = old.contextTotalTokens
        message.contextUsedTokens = old.contextUsedTokens
        return message
    }
}
