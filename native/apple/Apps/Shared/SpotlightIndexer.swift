import CoreSpotlight
import Foundation
import UniformTypeIdentifiers
import FachuanKit

/// CoreSpotlight 会话索引器（⌘Space 系统聚焦直搜会话标题）。
///
/// 隐私边界：
/// - 默认关闭，须由用户在设置页显式开启；
/// - 仅索引会话标题与归属类型，绝不索引对话正文、当事人敏感信息或附件正文；
/// - 退登或关闭开关时立即清空整域索引。
@MainActor
final class SpotlightIndexer {
    static let domainPrefix = "top.xlaw.fachuan.session."

    func sync(sessions: [AgentSession], accountID: String, enabled: Bool) {
        guard enabled else {
            clearAll()
            return
        }
        let domain = Self.domainPrefix + accountID
        let items: [CSSearchableItem] = sessions.prefix(120).compactMap { session in
            let title = session.title.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !title.isEmpty else { return nil }
            let attrs = CSSearchableItemAttributeSet(contentType: .text)
            attrs.title = title
            attrs.contentDescription = session.scopeName?.isEmpty == false
                ? "法穿SI Copilot · \(session.scopeName ?? "")"
                : "法穿SI Copilot 对话"
            return CSSearchableItem(
                uniqueIdentifier: Self.identifier(accountID: accountID, sessionID: session.sessionId),
                domainIdentifier: domain,
                attributeSet: attrs
            )
        }
        CSSearchableIndex.default().deleteSearchableItems(withDomainIdentifiers: [domain]) { _ in
            guard !items.isEmpty else { return }
            CSSearchableIndex.default().indexSearchableItems(items) { error in
                if error != nil {
                    FachuanLog.record(.ecosystem, level: .warning, event: "spotlight_index_failed")
                } else {
                    FachuanLog.record(.ecosystem, level: .debug, event: "spotlight_indexed", metadata: [
                        "count": "\(items.count)"
                    ])
                }
            }
        }
    }

    func clearAll() {
        CSSearchableIndex.default().deleteAllSearchableItems { _ in }
    }

    static func identifier(accountID: String, sessionID: String) -> String {
        "\(accountID)|\(sessionID)"
    }

    static func parseIdentifier(_ raw: String) -> (accountID: String, sessionID: String)? {
        let parts = raw.split(separator: "|", maxSplits: 1).map(String.init)
        guard parts.count == 2, !parts[0].isEmpty, !parts[1].isEmpty else { return nil }
        return (parts[0], parts[1])
    }
}

/// Mac ↔ iPhone / iPad Handoff 协调器（`NSUserActivity`）。
enum HandoffCoordinator {
    static let viewSessionActivityType = "top.xlaw.fachuan.view-session"
    static let sessionIDKey = "sessionId"
    static let accountIDKey = "accountID"

    static func configure(_ activity: NSUserActivity, sessionID: String, accountID: String, title: String) {
        activity.title = title.isEmpty ? "法穿SI Copilot 对话" : title
        activity.isEligibleForHandoff = true
        activity.isEligibleForSearch = false
        activity.userInfo = [
            sessionIDKey: sessionID,
            accountIDKey: accountID
        ]
    }

    static func extractSessionRoute(from activity: NSUserActivity) -> (accountID: String, sessionID: String)? {
        guard activity.activityType == viewSessionActivityType,
              let info = activity.userInfo,
              let sessionID = info[sessionIDKey] as? String,
              let accountID = info[accountIDKey] as? String,
              !sessionID.isEmpty, !accountID.isEmpty else {
            return nil
        }
        return (accountID, sessionID)
    }
}
