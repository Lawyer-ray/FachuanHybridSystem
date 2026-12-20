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
