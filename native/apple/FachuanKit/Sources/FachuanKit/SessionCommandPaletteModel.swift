import Foundation

// MARK: - 命令面板模型

public enum SessionCommandGroup: String, CaseIterable, Sendable {
    case recentSessions
    case scopes
    case pending
    case actions

    public var id: String { rawValue }

    public var title: String {
        switch self {
        case .recentSessions: return "最近会话"
        case .scopes: return "案件与合同"
        // 分组同时收纳「待处理 / 运行中」；标题与行内/筛选同一套状态词，避免标题只写「待处理」却列着「运行中」。
        case .pending: return "待处理与运行中"
        case .actions: return "动作"
        }
    }
}

/// 命令面板动作：只做导航/发起，不直接执行审批、删除或写回。
public enum SessionCommandAction: String, CaseIterable, Sendable {
    case newSessionInScope
    case openTaskCenter
    case openMaterials

    public var title: String {
        switch self {
        case .newSessionInScope: return "新建本案会话"
        case .openTaskCenter: return "打开任务中心"
        case .openMaterials: return "打开本案材料"
        }
    }

    public var subtitle: String {
        switch self {
        case .newSessionInScope: return "按当前归属新建会话"
        case .openTaskCenter: return "查看待处理与后台运行任务"
        case .openMaterials: return "浏览当前案件 / 合同绑定文件夹"
        }
    }

    public var systemImage: String {
        switch self {
        case .newSessionInScope: return "square.and.pencil"
        case .openTaskCenter: return "checklist"
        case .openMaterials: return "folder"
        }
    }
}

public struct SessionCommandItem: Identifiable, Equatable, Sendable {
    public enum Target: Equatable, Sendable {
        case session(String)
        case scope(ScopeOption)
        case action(SessionCommandAction)
    }

    public var id: String
    public var title: String
    public var subtitle: String
    public var systemImage: String
    public var group: SessionCommandGroup
    public var target: Target

    public init(id: String, title: String, subtitle: String, systemImage: String,
                group: SessionCommandGroup, target: Target) {
        self.id = id
        self.title = title
        self.subtitle = subtitle
        self.systemImage = systemImage
        self.group = group
        self.target = target
    }
}

public struct SessionCommandSection: Identifiable, Equatable, Sendable {
    public var group: SessionCommandGroup
    public var items: [SessionCommandItem]

    public var id: String { group.rawValue }

    public init(group: SessionCommandGroup, items: [SessionCommandItem]) {
        self.group = group
        self.items = items
    }
}

// MARK: - 命令面板查询（中文过滤 + 分组）

extension SessionFilter {
    /// 生成命令面板分组：最近会话 / 案件与合同 / 待处理 / 动作。空分组不返回。
    public static func commandSections(
        sessions: [AgentSession],
        scopeOptions: [ScopeOption],
        selectedScope: SessionScope,
        pendingSessionIds: Set<String> = [],
        runningSessionIds: Set<String> = [],
        archivedIDs: Set<String> = [],
        query: String,
        maxRecent: Int = 8,
        maxScopes: Int = 12,
        includeOpenMaterials: Bool = false
    ) -> [SessionCommandSection] {
        var sections: [SessionCommandSection] = []

        // 最近会话（排除已归档）
        let active = sessions.filter { !archivedIDs.contains($0.sessionId) }
        let recentItems = sortedByUpdatedAtDesc(active.filter {
            matches([$0.title, $0.scopeName ?? ""], query: query)
        })
        .prefix(maxRecent)
        .map { session in
            SessionCommandItem(
                id: "session:\(session.sessionId)",
                title: displayTitle(session),
                subtitle: scopeSubtitle(session),
                systemImage: "bubble.left",
                group: .recentSessions,
                target: .session(session.sessionId)
            )
        }
        if !recentItems.isEmpty {
            sections.append(SessionCommandSection(group: .recentSessions, items: Array(recentItems)))
        }

        // 案件与合同（归属选项）
        let scopeEntries = scopeOptions.compactMap { option -> (option: ScopeOption, scope: SessionScope, kindLabel: String)? in
            guard let scope = self.scope(from: option) else { return nil }
            let kindLabel = option.kind == "case" ? "案件" : "合同"
            return (option, scope, kindLabel)
        }
        .filter { matches([$0.option.name, $0.kindLabel], query: query) }
        .sorted { lhs, rhs in
            let order = lhs.option.name.localizedCaseInsensitiveCompare(rhs.option.name)
            if order != .orderedSame { return order == .orderedAscending }
            return lhs.option.id < rhs.option.id
        }
        .prefix(maxScopes)
        .map { entry in
            SessionCommandItem(
                id: "scope:\(entry.option.id)",
                title: entry.option.name,
                subtitle: "\(entry.kindLabel) · 新建会话",
                systemImage: entry.option.kind == "case" ? "folder.fill" : "folder",
                group: .scopes,
                target: .scope(entry.option)
            )
        }
        if !scopeEntries.isEmpty {
            sections.append(SessionCommandSection(group: .scopes, items: Array(scopeEntries)))
        }

        // 待处理与运行中：与侧栏行、快捷筛选共用 `rowStatus`（待处理 > 运行中），
        // 副标题、图标、搜索词都取同一个 `status`，不再手写第二套判断。
        let pendingItems = sortedByUpdatedAtDesc(sessions.filter { session in
            guard let status = rowStatus(
                for: session,
                pendingSessionIds: pendingSessionIds,
                runningSessionIds: runningSessionIds
            ) else { return false }
            return matches([session.title, session.scopeName ?? "", status.label], query: query)
        })
        .prefix(maxRecent)
        .compactMap { session -> SessionCommandItem? in
            guard let status = rowStatus(
                for: session,
                pendingSessionIds: pendingSessionIds,
                runningSessionIds: runningSessionIds
            ) else { return nil }
            let scopeText = scopeSubtitle(session)
            let subtitle = scopeText.isEmpty ? status.label : "\(status.label) · \(scopeText)"
            return SessionCommandItem(
                id: "pending:\(session.sessionId)",
                title: displayTitle(session),
                subtitle: subtitle,
                systemImage: status.systemImage,
                group: .pending,
                target: .session(session.sessionId)
            )
        }
        if !pendingItems.isEmpty {
            sections.append(SessionCommandSection(group: .pending, items: Array(pendingItems)))
        }

        // 动作（只做导航/新建，不含审批、删除、写回）
        var actions: [SessionCommandAction] = [.newSessionInScope, .openTaskCenter]
        if includeOpenMaterials, selectedScope.kind != .chat, selectedScope.refId != nil {
            actions.append(.openMaterials)
        }
        let scopeLabel = selectedScope.title.trimmingCharacters(in: .whitespacesAndNewlines)
        let currentScopeLabel = scopeLabel.isEmpty ? selectedScope.kind.defaultTitle : scopeLabel
        let actionItems = actions.filter { action in
            matches([action.title, action.subtitle], query: query)
        }.map { action in
            let subtitle = action == .newSessionInScope
                ? "\(action.subtitle) · \(currentScopeLabel)"
                : action.subtitle
            return SessionCommandItem(
                id: "action:\(action.rawValue)",
                title: action.title,
                subtitle: subtitle,
                systemImage: action.systemImage,
                group: .actions,
                target: .action(action)
            )
        }
        if !actionItems.isEmpty {
            sections.append(SessionCommandSection(group: .actions, items: actionItems))
        }

        return sections
    }

    /// 命令面板过滤：按空白分词，全部词都命中任一文本（中文按包含匹配）。
    public static func matches(_ texts: [String], query: String) -> Bool {
        let tokens = query.split(whereSeparator: { $0.isWhitespace }).map(String.init)
        guard !tokens.isEmpty else { return true }
        let haystack = texts.joined(separator: " ")
        return tokens.allSatisfy { haystack.localizedCaseInsensitiveContains($0) }
    }

    public static func scope(from option: ScopeOption) -> SessionScope? {
        switch option.kind {
        case "contract":
            let raw = option.contractId ?? Int(option.id.split(separator: ":").last ?? "")
            guard let id = raw else { return nil }
            return SessionScope(kind: .contract, refId: id, title: option.name)
        case "case":
            guard let raw = option.id.split(separator: ":").last, let id = Int(raw) else { return nil }
            return SessionScope(kind: .caseGroup, refId: id, title: option.name)
        default:
            return nil
        }
    }

    private static func displayTitle(_ session: AgentSession) -> String {
        let trimmed = session.title.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? "新会话" : trimmed
    }

    private static func scopeSubtitle(_ session: AgentSession) -> String {
        if let name = session.scopeName?.trimmingCharacters(in: .whitespacesAndNewlines), !name.isEmpty {
            return name
        }
        switch session.origin ?? "" {
        case "case": return session.caseId.map { "案件 #\($0)" } ?? ""
        case "contract": return session.contractId.map { "合同 #\($0)" } ?? ""
        case "task": return "后台任务"
        case "chat": return "通用对话"
        default: return ""
        }
    }
}

private extension SessionScope.Kind {
    var defaultTitle: String {
        switch self {
        case .chat: return "通用对话"
        case .contract: return "项目"
        case .caseGroup: return "子案件"
        }
    }
}
