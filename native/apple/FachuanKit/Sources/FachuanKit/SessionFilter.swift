import Foundation

// MARK: - 快捷筛选

/// 侧边栏顶部快捷筛选。只按会话 ID 做视图过滤，不复制、不改写会话本身或其归属。
public enum SessionQuickFilter: String, CaseIterable, Identifiable, Sendable {
    case recent
    case pinned
    case pending
    case running

    public var id: String { rawValue }

    public var title: String {
        switch self {
        case .recent: return "最近"
        case .pinned: return "置顶"
        case .pending: return "待处理"
        case .running: return "运行中"
        }
    }

    public var systemImage: String {
        switch self {
        case .recent: return "clock"
        case .pinned: return "pin"
        case .pending: return "bell.badge"
        case .running: return "play.circle"
        }
    }
}

// MARK: - 本机偏好（置顶 / 归档 / 已读）

/// 仅本机的会话偏好：置顶、归档、已读时间戳。**没有服务端同步契约**，换设备不同步。
public struct SessionLocalState: Codable, Equatable, Sendable {
    /// 置顶会话 ID（只影响本机侧边栏筛选，不改服务端数据）。
    public var pinnedIDs: Set<String>
    /// 归档会话 ID（归入可折叠「已归档」分区，不删除会话）。
    public var archivedIDs: Set<String>
    /// 会话 ID → 最近一次已读时的 `updatedAt`；每个会话只保留一个时间戳，不记未读次数。
    public var lastReadUpdatedAt: [String: String]

    public init(pinnedIDs: Set<String> = [], archivedIDs: Set<String> = [],
                lastReadUpdatedAt: [String: String] = [:]) {
        self.pinnedIDs = pinnedIDs
        self.archivedIDs = archivedIDs
        self.lastReadUpdatedAt = lastReadUpdatedAt
    }
}

/// `SessionLocalState` 的本机 `UserDefaults` 存储；按账号隔离命名空间，避免跨登录泄漏。
public struct SessionLocalStore {
    public let accountKey: String
    private let defaults: UserDefaults

    public init(accountKey: String, defaults: UserDefaults = .standard) {
        let trimmed = accountKey.trimmingCharacters(in: .whitespacesAndNewlines)
        self.accountKey = trimmed.isEmpty ? "anonymous" : trimmed
        self.defaults = defaults
    }

    public var storageKey: String { "fachuan.sessionLocal.v1.\(accountKey)" }

    public func load() -> SessionLocalState {
        guard let data = defaults.data(forKey: storageKey),
              let state = try? JSONDecoder().decode(SessionLocalState.self, from: data) else {
            return SessionLocalState()
        }
        return state
    }

    public func save(_ state: SessionLocalState) {
        guard let data = try? JSONEncoder().encode(state) else { return }
        defaults.set(data, forKey: storageKey)
    }
}

/// 侧边栏分组「显示更多 / 收起」的本机存储。
///
/// 独立 key 而不是给 `SessionLocalState` 加字段：旧版本存下的 JSON 没有新字段，
/// 合成 `Codable` 解码失败会让 `SessionLocalStore.load()` 整包回退默认值，静默清掉置顶/归档/已读。
public struct SessionGroupExpansionStore {
    public let accountKey: String
    private let defaults: UserDefaults

    public init(accountKey: String, defaults: UserDefaults = .standard) {
        let trimmed = accountKey.trimmingCharacters(in: .whitespacesAndNewlines)
        self.accountKey = trimmed.isEmpty ? "anonymous" : trimmed
        self.defaults = defaults
    }

    public var storageKey: String { "fachuan.sessionGroupExpansion.v1.\(accountKey)" }

    public func load() -> Set<String> {
        Set(defaults.stringArray(forKey: storageKey) ?? [])
    }

    public func save(_ groupIDs: Set<String>) {
        if groupIDs.isEmpty {
            defaults.removeObject(forKey: storageKey)
        } else {
            defaults.set(groupIDs.sorted(), forKey: storageKey)
        }
    }
}

/// 分组内折叠结果：`visible` 为当前显示的会话，`hiddenCount` 为折叠时被收起的条数，
/// `isOverflowing` 表示该组超过默认显示上限（展开后视图据此保留「收起」出口）。
public struct SessionGroupFold: Equatable, Sendable {
    public let visible: [AgentSession]
    public let hiddenCount: Int
    public let isOverflowing: Bool

    public init(visible: [AgentSession], hiddenCount: Int, isOverflowing: Bool) {
        self.visible = visible
        self.hiddenCount = hiddenCount
        self.isOverflowing = isOverflowing
    }
}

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

// MARK: - 纯函数筛选 / 排序

/// 会话的进行中状态（行内状态点 / 命令面板副标题 / 快捷筛选共用的唯一取值）；
/// 终态（已完成/失败/已取消）仍由 `TaskBadge` 呈现。
public enum SessionRowStatus: Equatable, Sendable {
    case running
    case pending

    public var label: String {
        switch self {
        case .running: return "运行中"
        case .pending: return "待处理"
        }
    }

    /// 与 `SessionQuickFilter.systemImage` 同源：待处理=bell.badge、运行中=play.circle。
    public var systemImage: String {
        switch self {
        case .running: return "play.circle"
        case .pending: return "bell.badge"
        }
    }
}

public enum SessionFilter {
    /// 任务状态里算「待处理」（排队 / 等待用户输入 / 等待审批）的取值。
    public static let pendingTaskStates: Set<String> = [
        "queued", "pending", "waiting", "waiting_input", "awaiting_approval", "awaiting_input",
    ]
    /// 任务状态里算「运行中」的取值。
    public static let runningTaskStates: Set<String> = ["running"]

    public static func isPending(_ session: AgentSession, pendingSessionIds: Set<String> = []) -> Bool {
        if pendingSessionIds.contains(session.sessionId) { return true }
        return pendingTaskStates.contains(normalizedTaskState(session.taskState))
    }

    public static func isRunning(_ session: AgentSession, runningSessionIds: Set<String> = []) -> Bool {
        if runningSessionIds.contains(session.sessionId) { return true }
        return runningTaskStates.contains(normalizedTaskState(session.taskState))
    }

    /// 进行中状态优先级：**待处理 > 运行中**；都不命中返回 nil（交由终态徽标）。
    /// 为什么待处理优先：审批/提问等待时本轮流仍然活跃（`approval_request` 在流内、
    /// 未 `done`），`runningSessionIds` 与 `pendingSessionIds` 会同时命中；
    /// 此时必须先让用户看见「待处理」（与 Linux 端 `session_sidebar.rs` 的
    /// `is_running && !is_pending` 口径一致）。
    public static func rowStatus(
        for session: AgentSession,
        pendingSessionIds: Set<String> = [],
        runningSessionIds: Set<String> = []
    ) -> SessionRowStatus? {
        if isPending(session, pendingSessionIds: pendingSessionIds) { return .pending }
        if isRunning(session, runningSessionIds: runningSessionIds) { return .running }
        return nil
    }

    /// 快捷筛选：返回原 `AgentSession` 值（只按会话 ID 判断，不复制不改归属），并排除本机已归档会话。
    public static func filter(
        _ sessions: [AgentSession],
        quickFilter: SessionQuickFilter,
        pinnedIDs: Set<String> = [],
        archivedIDs: Set<String> = [],
        pendingSessionIds: Set<String> = [],
        runningSessionIds: Set<String> = []
    ) -> [AgentSession] {
        sessions.filter { session in
            guard !archivedIDs.contains(session.sessionId) else { return false }
            switch quickFilter {
            case .recent:
                return true
            case .pinned:
                return pinnedIDs.contains(session.sessionId)
            case .pending:
                return rowStatus(
                    for: session,
                    pendingSessionIds: pendingSessionIds,
                    runningSessionIds: runningSessionIds
                ) == .pending
            case .running:
                return rowStatus(
                    for: session,
                    pendingSessionIds: pendingSessionIds,
                    runningSessionIds: runningSessionIds
                ) == .running
            }
        }
    }

    /// 四个快捷筛选的条数：一次遍历算完，口径与 `filter(_:quickFilter:...)` 一致（先排除本机归档）。
    /// 侧栏筛选条用它替代「对 4 个筛选各跑一遍全量过滤」的 O(4n) 计数。
    public static func quickFilterCounts(
        _ sessions: [AgentSession],
        pinnedIDs: Set<String> = [],
        archivedIDs: Set<String> = [],
        pendingSessionIds: Set<String> = [],
        runningSessionIds: Set<String> = []
    ) -> [SessionQuickFilter: Int] {
        var counts: [SessionQuickFilter: Int] = [:]
        for filter in SessionQuickFilter.allCases { counts[filter] = 0 }
        for session in sessions {
            guard !archivedIDs.contains(session.sessionId) else { continue }
            counts[.recent, default: 0] += 1
            if pinnedIDs.contains(session.sessionId) { counts[.pinned, default: 0] += 1 }
            // 状态只有 `rowStatus` 一个入口（待处理 > 运行中）：与 `filter` 共用同一优先级，
            // 同一条会话同时命中两集合（如审批等待时流仍活跃）不会在「待处理」「运行中」各计一次。
            switch rowStatus(
                for: session,
                pendingSessionIds: pendingSessionIds,
                runningSessionIds: runningSessionIds
            ) {
            case .pending: counts[.pending, default: 0] += 1
            case .running: counts[.running, default: 0] += 1
            case nil: break
            }
        }
        return counts
    }

    /// 本机已归档会话（可折叠分区内容）：按更新时间倒序，不删除会话。
    public static func archived(_ sessions: [AgentSession], archivedIDs: Set<String>,
                                query: String = "") -> [AgentSession] {
        let rows = sessions.filter {
            archivedIDs.contains($0.sessionId) && matches([$0.title, $0.scopeName ?? ""], query: query)
        }
        return sortedByUpdatedAtDesc(rows)
    }

    public static func sortedByUpdatedAtDesc(_ sessions: [AgentSession]) -> [AgentSession] {
        let indexed = sessions.map { (session: $0, date: parseTimestamp($0.updatedAt)) }
        return indexed.sorted { lhs, rhs in
            switch (lhs.date, rhs.date) {
            case let (l?, r?):
                if l != r { return l > r }
            case (_?, nil):
                return true
            case (nil, _?):
                return false
            default:
                break
            }
            if lhs.session.updatedAt != rhs.session.updatedAt {
                return lhs.session.updatedAt > rhs.session.updatedAt
            }
            return lhs.session.sessionId < rhs.session.sessionId
        }.map(\.session)
    }

    // MARK: 置顶 / 归档（仅本机）

    public static func togglingPinned(_ sessionId: String, in state: SessionLocalState) -> SessionLocalState {
        var next = state
        if next.pinnedIDs.contains(sessionId) {
            next.pinnedIDs.remove(sessionId)
        } else {
            next.pinnedIDs.insert(sessionId)
        }
        return next
    }

    public static func togglingArchived(_ sessionId: String, in state: SessionLocalState) -> SessionLocalState {
        var next = state
        if next.archivedIDs.contains(sessionId) {
            next.archivedIDs.remove(sessionId)
        } else {
            next.archivedIDs.insert(sessionId)
        }
        return next
    }

    // MARK: 分组「显示更多 / 收起」

    /// 分组折叠纯函数：未超上限全显示；展开或搜索时全显示；否则只显示前 `limit` 条。
    /// 搜索态只影响本次渲染，不改写调用方持有的 `expanded` 状态，清空搜索后自动回到原折叠态。
    public static func foldingGroup(
        _ sessions: [AgentSession],
        expanded: Bool,
        isSearching: Bool = false,
        limit: Int = 8
    ) -> SessionGroupFold {
        guard limit > 0, sessions.count > limit else {
            return SessionGroupFold(visible: sessions, hiddenCount: 0, isOverflowing: false)
        }
        if expanded || isSearching {
            return SessionGroupFold(visible: sessions, hiddenCount: 0, isOverflowing: true)
        }
        return SessionGroupFold(
            visible: Array(sessions.prefix(limit)),
            hiddenCount: sessions.count - limit,
            isOverflowing: true
        )
    }

    // MARK: 已读 / 未读（会话级时间戳，不计数）

    /// 是否未读：只比较会话 `updatedAt` 与本机已读时间戳；没有已读记录时不标未读，轮询重复调用幂等。
    public static func isUnread(_ session: AgentSession, lastReadUpdatedAt: [String: String]) -> Bool {
        guard let seen = lastReadUpdatedAt[session.sessionId]?
            .trimmingCharacters(in: .whitespacesAndNewlines), !seen.isEmpty else { return false }
        let current = session.updatedAt.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !current.isEmpty else { return false }
        if seen == current { return false }
        if let currentDate = parseTimestamp(current), let seenDate = parseTimestamp(seen) {
            return currentDate > seenDate
        }
        return true
    }

    /// 记录某会话已读到 `session.updatedAt`：同一时间戳重复调用不改变状态，不累计次数。
    public static func markingRead(_ session: AgentSession, in state: SessionLocalState) -> SessionLocalState {
        let current = session.updatedAt.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !current.isEmpty else { return state }
        if let existing = state.lastReadUpdatedAt[session.sessionId]?
            .trimmingCharacters(in: .whitespacesAndNewlines), existing == current {
            return state
        }
        if let existing = state.lastReadUpdatedAt[session.sessionId],
           let existingDate = parseTimestamp(existing),
           let currentDate = parseTimestamp(current),
           currentDate < existingDate {
            return state
        }
        var next = state
        next.lastReadUpdatedAt[session.sessionId] = current
        return next
    }

    // MARK: 命令面板（中文过滤 + 分组）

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

    private static func normalizedTaskState(_ raw: String?) -> String {
        (raw ?? "").trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
    }

    /// 高性能零分配 ISO-8601 时间戳解析（避免每条会话反复构造 ISO8601DateFormatter / DateFormatter 造成主线程卡顿）。
    /// 支持 `YYYY-MM-DD[T ]HH:MM:SS[.frac][Z|±HH[:]MM]`，极少数非标准格式再回退系统解析器。
    public static func parseTimestamp(_ raw: String) -> Date? {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return nil }
        if let fast = parseISO8601Fast(trimmed) {
            return fast
        }
        let iso = ISO8601DateFormatter()
        iso.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        if let date = iso.date(from: trimmed) { return date }
        iso.formatOptions = [.withInternetDateTime]
        if let date = iso.date(from: trimmed) { return date }
        return nil
    }

    private static func parseISO8601Fast(_ s: String) -> Date? {
        let bytes = Array(s.utf8)
        let n = bytes.count
        guard n >= 19 else { return nil }
        // YYYY-MM-DD[T ]HH:MM:SS
        guard bytes[4] == 45, bytes[7] == 45,
              (bytes[10] == 84 || bytes[10] == 116 || bytes[10] == 32),
              bytes[13] == 58, bytes[16] == 58 else { return nil }

        func digit(_ i: Int) -> Int? {
            let b = bytes[i]
            return (b >= 48 && b <= 57) ? Int(b - 48) : nil
        }
        func two(_ i: Int) -> Int? {
            guard let a = digit(i), let b = digit(i + 1) else { return nil }
            return a * 10 + b
        }
        func four(_ i: Int) -> Int? {
            guard let a = two(i), let b = two(i + 2) else { return nil }
            return a * 100 + b
        }

        guard let year = four(0),
              let month = two(5), (1...12).contains(month),
              let day = two(8), (1...31).contains(day),
              let hour = two(11), (0...23).contains(hour),
              let minute = two(14), (0...59).contains(minute),
              let second = two(17), (0...60).contains(second) else { return nil }

        var idx = 19
        var fractional = 0.0
        if idx < n, bytes[idx] == 46 { // '.'
            idx += 1
            var scale = 0.1
            var sawDigit = false
            while idx < n, let d = digit(idx) {
                sawDigit = true
                fractional += Double(d) * scale
                scale *= 0.1
                idx += 1
            }
            guard sawDigit else { return nil }
        }

        var tzOffset = 0
        if idx < n {
            let tz = bytes[idx]
            if tz == 90 || tz == 122 { // 'Z' or 'z'
                idx += 1
            } else if tz == 43 || tz == 45 { // '+' or '-'
                let sign = tz == 43 ? 1 : -1
                idx += 1
                guard idx + 2 <= n, let tzH = two(idx), (0...23).contains(tzH) else { return nil }
                idx += 2
                var tzM = 0
                if idx < n {
                    if bytes[idx] == 58 { idx += 1 }
                    guard idx + 2 <= n, let m = two(idx), (0...59).contains(m) else { return nil }
                    tzM = m
                    idx += 2
                }
                tzOffset = sign * (tzH * 3600 + tzM * 60)
            } else {
                return nil
            }
        }
        guard idx == n else { return nil }

        // Howard Hinnant civil-to-days 算法：零分配精确换算 UTC epoch 秒
        let y = month <= 2 ? year - 1 : year
        let era = (y >= 0 ? y : y - 399) / 400
        let yoe = y - era * 400
        let doy = (153 * (month + (month > 2 ? -3 : 9)) + 2) / 5 + day - 1
        let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy
        let days = era * 146097 + doe - 719468
        let epochSeconds = Double(days * 86400 + hour * 3600 + minute * 60 + second - tzOffset) + fractional
        return Date(timeIntervalSince1970: epochSeconds)
    }
}

// MARK: - 窗口级通知（兜底路径）

public extension Notification.Name {
    /// 当前窗口打开命令面板（⌘K）；`object` 为目标 windowToken。
    static let fachuanOpenCommandPalette = Notification.Name("fachuanOpenCommandPalette")
    /// 打开任务中心；`object` 为目标 windowToken。
    static let fachuanOpenTaskCenter = Notification.Name("fachuanOpenTaskCenter")
    /// 当前窗口打开会话内查找（⌘F）；`object` 为目标 windowToken。
    static let fachuanFindInSession = Notification.Name("fachuanFindInSession")
    /// 当前窗口停止正在进行的流式生成（⌘.）；`object` 为目标 windowToken。
    static let fachuanStopStreaming = Notification.Name("fachuanStopStreaming")
    /// 当前窗口显示/隐藏成果区检查器（⌥⌘I）；`object` 为目标 windowToken。
    static let fachuanToggleInspector = Notification.Name("fachuanToggleInspector")
    /// 切换顶层标签（⌘1 Bot / ⌘2 Web）；`userInfo["tab"]` 为 `"bot"` 或 `"web"`。
    static let fachuanSwitchTab = Notification.Name("fachuanSwitchTab")
}

/// 窗口级通知路由：兜底通知必须携带目标窗口令牌（object 与 userInfo 都带），
/// 接收方只处理令牌匹配的通知，避免跨窗口 / Web / 登录页误触发。
public enum SessionWindowNotification {
    public static let windowTokenKey = "fachuanWindowToken"

    public static func post(_ name: Notification.Name, windowToken: UUID,
                            userInfo: [AnyHashable: Any] = [:],
                            center: NotificationCenter = .default) {
        var info = userInfo
        info[windowTokenKey] = windowToken.uuidString
        center.post(name: name, object: windowToken, userInfo: info)
    }

    public static func matches(notificationObject: Any?, userInfo: [AnyHashable: Any]? = nil,
                               windowToken: UUID?) -> Bool {
        guard let windowToken else { return false }
        if let target = notificationObject as? UUID { return target == windowToken }
        if let raw = notificationObject as? String { return UUID(uuidString: raw) == windowToken }
        if let raw = userInfo?[windowTokenKey] as? String { return UUID(uuidString: raw) == windowToken }
        return false
    }

    /// 「窗口令牌 && 所在标签激活」双门控：隐藏标签（如停在 Web 标签时的 Bot 视图）
    /// 仍留在视图树内，`.disabled` 不会阻止 `.onReceive`，必须在接收方按 `isActive` 拦截。
    /// `allowUntargeted` 只给无窗口令牌的旧嵌入 / 预览兼容，默认严格（无令牌不响应）。
    public static func shouldHandle(notificationObject: Any?, userInfo: [AnyHashable: Any]? = nil,
                                    windowToken: UUID?, isActive: Bool,
                                    allowUntargeted: Bool = false) -> Bool {
        guard isActive else { return false }
        guard let windowToken else { return allowUntargeted }
        return matches(notificationObject: notificationObject, userInfo: userInfo, windowToken: windowToken)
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
