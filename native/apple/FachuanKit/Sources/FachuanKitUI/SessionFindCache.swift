import Foundation
import FachuanKit

/// 仅随查找浮层保留当前关键词和每个已加载位置的一次扫描结果，含未命中。
/// 正文共享 String 存储，消息 ID 和角色始终取当前帧，避免同文不同消息跳转错位。
@MainActor
final class SessionFindCache {
    private struct Entry {
        let content: String
        let snippet: String?
    }

    private var query = ""
    private var entries: [Entry] = []
    private(set) var lastScanCount = 0

    func hits(in messages: [CopilotMessage], keyword: String) -> [SessionFindHit] {
        lastScanCount = 0
        if !(query as NSString).isEqual(to: keyword) {
            entries.removeAll()
            query = keyword
        }
        guard !keyword.isEmpty else { return [] }
        if entries.count > messages.count {
            entries.removeLast(entries.count - messages.count)
        }

        var hits: [SessionFindHit] = []
        for i in messages.indices {
            let content = messages[i].content
            // NSString 精确比较 UTF-16。Swift == 会把不同规范化形式的原文视为相同。
            if i == entries.count || !(entries[i].content as NSString).isEqual(to: content) {
                let entry = Entry(content: content, snippet: SessionFindLayout.snippet(in: content, keyword: keyword))
                if i == entries.count { entries.append(entry) } else { entries[i] = entry }
                lastScanCount += 1
            }
            if let snippet = entries[i].snippet {
                hits.append(SessionFindHit(id: messages[i].id, snippet: snippet, isUser: messages[i].role == .user))
            }
        }
        return hits
    }
}
