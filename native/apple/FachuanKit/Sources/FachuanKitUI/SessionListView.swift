// 会话侧边栏：对齐 CaseCat / Linear / Claude Desktop 的高密度工作台——
// 原生 macOS 磨砂材质、结构化主导航、按项目/按时间双模分组、两行精炼会话行、极简固定底栏。
import SwiftUI
import FachuanKit

// MARK: - 侧栏派生列表缓存

/// 侧栏派生数据（筛选结果 / 项目树 / 时间分组 / 已归档分区 / 非归档计数）的输入键。
/// 任一输入变化产生新键；同键命中缓存时不再重跑 `SessionFilter.filter + SessionTreeBuilder.build/filter + 排序`。
struct SessionListDerivedKey: Equatable, Sendable {
    var sessions: [AgentSession]
    var scopeOptions: [ScopeOption]
    var quickFilter: SessionQuickFilter
    var pinnedIDs: Set<String>
    var archivedIDs: Set<String>
    var pendingSessionIds: Set<String>
    var runningSessionIds: Set<String>
    var query: String
    var groupingMode: SessionGroupingMode = .byProject
    var groupingDay: Date?
}

/// 只计算当前可见的分组，按项目浏览时不解析整份列表的时间戳。
struct SessionListDerivedSnapshot: Equatable, Sendable {
    var key: SessionListDerivedKey
    var filtered: [AgentSession]
    var tree: [SessionGroupNode]
    var timeGroups: [SessionTimeGroup]
    var archivedSessions: [AgentSession]
    var activeNonArchivedCount: Int

    static func compute(_ key: SessionListDerivedKey) -> SessionListDerivedSnapshot {
        let filtered = SessionFilter.filter(
            key.sessions,
            quickFilter: key.quickFilter,
            pinnedIDs: key.pinnedIDs,
            archivedIDs: key.archivedIDs,
            pendingSessionIds: key.pendingSessionIds,
            runningSessionIds: key.runningSessionIds
        )
        let tree = key.groupingMode == .byProject ? SessionTreeBuilder.filter(
            SessionTreeBuilder.build(sessions: filtered, scopeOptions: key.scopeOptions),
            query: key.query
        ) : []
        let timeGroups = key.groupingMode == .byTime ? SessionTimeGrouper.group(
            SessionTimeGrouper.filter(filtered, scopeOptions: key.scopeOptions, query: key.query),
            now: key.groupingDay ?? .now
        ) : []
        let archivedSessions = SessionFilter.archived(
            key.sessions,
            archivedIDs: key.archivedIDs,
            query: key.query
        )
        let activeNonArchivedCount = key.sessions.reduce(into: 0) { count, session in
            if !key.archivedIDs.contains(session.sessionId) { count += 1 }
        }
        return SessionListDerivedSnapshot(
            key: key,
            filtered: filtered,
            tree: tree,
            timeGroups: timeGroups,
            archivedSessions: archivedSessions,
            activeNonArchivedCount: activeNonArchivedCount
        )
    }
}

/// 每个视图独享的单项缓存。缓存本身不发布状态，避免首帧计算后 onChange 再做一遍。
final class SessionListDerivedCache {
    private(set) var snapshot: SessionListDerivedSnapshot?
    private(set) var buildCount = 0

    func cached(for key: SessionListDerivedKey) -> SessionListDerivedSnapshot? {
        guard let snapshot, snapshot.key == key else { return nil }
        return snapshot
    }

    @discardableResult
    func refresh(for key: SessionListDerivedKey) -> SessionListDerivedSnapshot {
        if let snapshot = cached(for: key) { return snapshot }
        buildCount += 1
        let next = SessionListDerivedSnapshot.compute(key)
        snapshot = next
        return next
    }
}

/// 当前会话自动已读策略（AUDIT P3-2）：只有「当前会话自身 updatedAt 变化」且「用户正看着 Bot 标签且应用在前台」
/// 才自动标已读；其它会话刷新、切到 Web 标签、后台更新都不再把当前会话无脑标已读。
enum SessionListReadPolicy {
    static func shouldAutoMarkCurrentRead(
        currentSessionId: String?,
        oldSessions: [AgentSession],
        newSessions: [AgentSession],
        isViewingActive: Bool
    ) -> Bool {
        guard isViewingActive, let currentSessionId else { return false }
        let oldUpdatedAt = oldSessions.first(where: { $0.sessionId == currentSessionId })?.updatedAt
        let newUpdatedAt = newSessions.first(where: { $0.sessionId == currentSessionId })?.updatedAt
        guard let newUpdatedAt else { return false }
        return oldUpdatedAt != newUpdatedAt
    }
}

public struct SessionListView: View {
    public let sessions: [AgentSession]
    public let scopeOptions: [ScopeOption]
    public let currentSessionId: String?
    public let userName: String?
    public let selectedScope: SessionScope
    public let onSelect: (String) -> Void
    public let onNewSession: (SessionScope) -> Void
    public let onDelete: (String) -> Void
    /// 重命名（inline 编辑提交后回调）；nil = 不提供重命名入口。
    public let onRename: ((String, String) -> Void)?
    public let onLogout: (() -> Void)?
    public let onSelectScope: (SessionScope) -> Void
    /// 待处理 / 运行中会话 ID（可选参数；默认空，旧调用保持兼容）。
    public let pendingSessionIds: Set<String>
    public let runningSessionIds: Set<String>
    public let onOpenTaskCenter: (() -> Void)?
    public let onLoadFolder: ((SessionScope, String) async -> FolderEntries)?
    /// 本机偏好（置顶/归档/已读/分组模式）的账号命名空间；缺省回退环境或 `userName`。
    public let accountKey: String?
    /// 窗口令牌：命令面板与兜底通知按窗口过滤。
    public let windowToken: UUID?
    /// 真实用量统计（可选；展示在底部账号栏弹出卡片）。
    public let usageSummary: UsageSummary?
    /// iOS 下拉刷新会话列表回调。
    public let onRefresh: (() async -> Void)?
    /// 设置面板入口。
    public let onOpenSettings: (() -> Void)?
    /// 单一网络/可达性横幅模型（nil 不显示）；复用聊天区同一 `NetworkStatusModel`，
    /// 让侧栏与聊天区共享 dismiss / errorBanner 优先级，避免两套离线可见性模型。
    public let networkStatus: NetworkStatusModel?
    public let onNetworkRecheck: (() -> Void)?
    public let onNetworkDismiss: (() -> Void)?
    /// 技能数量与技能中心入口（可选；侧栏主导航栏按需展示）。
    public let skillsCount: Int
    public let onOpenSkills: (() -> Void)?
    /// 微信来件自动入卷记录数（用于驱动侧栏「任务中心」按需浮现）。
    public let intakeCount: Int
    /// 当前右侧画布激活区域（对话 / 任务中心 / 技能），用于高亮侧栏主导航入口。
    public let activeSection: SessionSidebarSection
    /// 可选外置命令面板宿主回调（macOS 由 BotChatView 以支持点击空白关闭的全窗浮层承载；nil 回退 sheet）。
    public let onOpenCommandPaletteHost: (() -> Void)?
    @Environment(\.sessionCommandContext) var commandContext
    @Environment(\.scenePhase) var scenePhase
    @Environment(\.accessibilityReduceMotion) var reduceMotion
    @Environment(\.accessibilityReduceTransparency) var reduceTransparency

    @State var collapsed: Set<String> = []
    @State var expandedGroups: Set<String> = []
    @State var groupingMode: SessionGroupingMode = .byProject
    @State private var groupingDay: Date?
    @State var query = ""
    @State var debouncedQuery = ""
    @State var renamingSessionId: String?
    @State var renameDraft = ""
    @State var deletingSession: AgentSession?
    @State var quickFilter: SessionQuickFilter = .recent
    /// 快捷筛选计数缓存：只在会话/本机偏好/待办集合变化时重算（见 `refreshQuickFilterCounts()`）。
    @State var cachedQuickFilterCounts: [SessionQuickFilter: Int] = [:]
    @State private var derivedCache = SessionListDerivedCache()
    @State var archivedExpanded = false
    @State var localState = SessionLocalState()
    @State var loadedAccountKey: String?
    @State var showCommandPalette = false
    @State var paletteReturnSearchFocus = false
    @State var openMaterialsAfterPalette = false
    @State var showMaterialsSheet = false
    @FocusState var searchFocused: Bool
    @FocusState var renameFocused: String?
    /// 行级键盘焦点（macOS 全键盘访问）：驱动 `RowStateStyle` 的 keyboardFocus 态。
    @FocusState var focusedRowId: String?
    @FocusState var focusedGroupId: String?

    /// 每组默认显示的会话行数；其余收进「显示更多」。
    let visibleLimit = 8

    public init(
        sessions: [AgentSession],
        scopeOptions: [ScopeOption] = [],
        currentSessionId: String?,
        userName: String? = nil,
        selectedScope: SessionScope = .chat,
        onSelect: @escaping (String) -> Void,
        onNewSession: @escaping (SessionScope) -> Void,
        onDelete: @escaping (String) -> Void,
        onRename: ((String, String) -> Void)? = nil,
        onLogout: (() -> Void)? = nil,
        onSelectScope: @escaping (SessionScope) -> Void = { _ in },
        pendingSessionIds: Set<String> = [],
        runningSessionIds: Set<String> = [],
        onOpenTaskCenter: (() -> Void)? = nil,
        onLoadFolder: ((SessionScope, String) async -> FolderEntries)? = nil,
        accountKey: String? = nil,
        windowToken: UUID? = nil,
        usageSummary: UsageSummary? = nil,
        onRefresh: (() async -> Void)? = nil,
        onOpenSettings: (() -> Void)? = nil,
        networkStatus: NetworkStatusModel? = nil,
        onNetworkRecheck: (() -> Void)? = nil,
        onNetworkDismiss: (() -> Void)? = nil,
        skillsCount: Int = 0,
        onOpenSkills: (() -> Void)? = nil,
        intakeCount: Int = 0,
        activeSection: SessionSidebarSection = .chat,
        onOpenCommandPaletteHost: (() -> Void)? = nil
    ) {
        self.sessions = sessions
        self.scopeOptions = scopeOptions
        self.currentSessionId = currentSessionId
        self.userName = userName
        self.selectedScope = selectedScope
        self.onSelect = onSelect
        self.onNewSession = onNewSession
        self.onDelete = onDelete
        self.onRename = onRename
        self.onLogout = onLogout
        self.onSelectScope = onSelectScope
        self.pendingSessionIds = pendingSessionIds
        self.runningSessionIds = runningSessionIds
        self.onOpenTaskCenter = onOpenTaskCenter
        self.onLoadFolder = onLoadFolder
        self.accountKey = accountKey
        self.windowToken = windowToken
        self.usageSummary = usageSummary
        self.onRefresh = onRefresh
        self.onOpenSettings = onOpenSettings
        self.networkStatus = networkStatus
        self.onNetworkRecheck = onNetworkRecheck
        self.onNetworkDismiss = onNetworkDismiss
        self.skillsCount = skillsCount
        self.onOpenSkills = onOpenSkills
        self.intakeCount = intakeCount
        self.activeSection = activeSection
        self.onOpenCommandPaletteHost = onOpenCommandPaletteHost
    }

    // MARK: - 窗口上下文 / 本机偏好

    var effectivePendingSessionIds: Set<String> {
        pendingSessionIds.isEmpty ? commandContext.pendingSessionIds : pendingSessionIds
    }

    var effectiveRunningSessionIds: Set<String> {
        runningSessionIds.isEmpty ? commandContext.runningSessionIds : runningSessionIds
    }

    var effectiveOnOpenTaskCenter: (() -> Void)? {
        onOpenTaskCenter ?? commandContext.onOpenTaskCenter
    }

    var effectiveOnLoadFolder: ((SessionScope, String) async -> FolderEntries)? {
        onLoadFolder ?? commandContext.onLoadFolder
    }

    var effectiveWindowToken: UUID? {
        windowToken ?? commandContext.windowToken
    }

    var effectiveAccountKey: String {
        let raw = accountKey ?? commandContext.accountKey ?? userName ?? ""
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? "anonymous" : trimmed
    }

    func loadLocalStateForAccount() {
        let key = effectiveAccountKey
        guard loadedAccountKey != key else { return }
        loadedAccountKey = key
        localState = SessionLocalStore(accountKey: key).load()
        expandedGroups = SessionGroupExpansionStore(accountKey: key).load()
        groupingMode = SessionGroupingModeStore(accountKey: key).load()
        refreshGroupingDay()
    }

    func updateLocalState(_ transform: (inout SessionLocalState) -> Void) {
        var next = localState
        transform(&next)
        guard next != localState else { return }
        localState = next
        SessionLocalStore(accountKey: effectiveAccountKey).save(next)
    }

    /// 记录某分组的展开状态并按账号落盘；搜索态的自动展开不经过这里，不污染持久化偏好。
    func setGroupExpanded(_ groupID: String, _ expanded: Bool) {
        let next = expanded ? expandedGroups.union([groupID]) : expandedGroups.subtracting([groupID])
        guard next != expandedGroups else { return }
        expandedGroups = next
        SessionGroupExpansionStore(accountKey: effectiveAccountKey).save(next)
    }

    func toggleGroupingMode() {
        let next = groupingMode.toggled
        groupingMode = next
        refreshGroupingDay()
        SessionGroupingModeStore(accountKey: effectiveAccountKey).save(next)
    }

    /// 只在时间分组下关注本地日界。休眠期间可能错过通知，回到前台时再核对一次。
    private func refreshGroupingDay() {
        let day = groupingMode == .byTime ? Calendar.current.startOfDay(for: .now) : nil
        if day != groupingDay { groupingDay = day }
    }

    func markRead(_ session: AgentSession) {
        let next = SessionFilter.markingRead(session, in: localState)
        guard next != localState else { return }
        localState = next
        SessionLocalStore(accountKey: effectiveAccountKey).save(next)
    }

    func markCurrentSessionRead() {
        loadLocalStateForAccount()
        guard let currentSessionId,
              let session = sessions.first(where: { $0.sessionId == currentSessionId }) else { return }
        markRead(session)
    }

    /// 计数缓存：首帧（缓存为空）同步算一次，之后只由 `refreshQuickFilterCounts()` 在输入变化时更新。
    var quickFilterCounts: [SessionQuickFilter: Int] {
        cachedQuickFilterCounts.isEmpty ? computeQuickFilterCounts() : cachedQuickFilterCounts
    }

    func computeQuickFilterCounts() -> [SessionQuickFilter: Int] {
        SessionFilter.quickFilterCounts(
            sessions,
            pinnedIDs: localState.pinnedIDs,
            archivedIDs: localState.archivedIDs,
            pendingSessionIds: effectivePendingSessionIds,
            runningSessionIds: effectiveRunningSessionIds
        )
    }

    func refreshQuickFilterCounts() {
        let next = computeQuickFilterCounts()
        if next != cachedQuickFilterCounts { cachedQuickFilterCounts = next }
    }

    var derivedKey: SessionListDerivedKey {
        SessionListDerivedKey(
            sessions: sessions,
            scopeOptions: scopeOptions,
            quickFilter: quickFilter,
            pinnedIDs: localState.pinnedIDs,
            archivedIDs: localState.archivedIDs,
            pendingSessionIds: effectivePendingSessionIds,
            runningSessionIds: effectiveRunningSessionIds,
            query: debouncedQuery,
            groupingMode: groupingMode,
            groupingDay: groupingDay
        )
    }

    func isActiveListEmpty(in snapshot: SessionListDerivedSnapshot) -> Bool {
        groupingMode == .byProject ? snapshot.tree.isEmpty : snapshot.timeGroups.isEmpty
    }

    var projectOptions: [ScopeOption] {
        scopeOptions.filter { $0.kind == "contract" }
    }

    var caseOptions: [ScopeOption] {
        scopeOptions.filter { $0.kind == "case" }
    }

    var scopeChipTitle: String {
        let title = selectedScope.title.trimmingCharacters(in: .whitespacesAndNewlines)
        if !title.isEmpty { return title }
        switch selectedScope.kind {
        case .chat: return "通用对话"
        case .contract: return "项目"
        case .caseGroup: return "子项目"
        }
    }

    /// 已生效（防抖后）的搜索态：空态文案与分组自动展开按它判断，输入期间不闪「无匹配会话」。
    var isSearching: Bool {
        SessionSidebarSearch.isSearching(query: debouncedQuery)
    }

    /// 防抖窗口内（已按键但 `debouncedQuery` 尚未追上）：保留旧结果，搜索框右侧显示 mini 进度。
    var isDebouncingQuery: Bool {
        SessionSidebarSearch.isPending(query: query, debouncedQuery: debouncedQuery)
    }

    // MARK: - Body

    public var body: some View {
        let derived = derivedCache.refresh(for: derivedKey)
        VStack(spacing: 0) {
            SessionSidebarNav(
                selectedScope: selectedScope,
                scopeChipTitle: scopeChipTitle,
                projectOptions: projectOptions,
                caseOptions: caseOptions,
                pendingCount: effectivePendingSessionIds.count,
                runningCount: effectiveRunningSessionIds.count,
                intakeCount: intakeCount,
                skillsCount: skillsCount,
                activeSection: activeSection,
                isDebouncingQuery: isDebouncingQuery,
                query: $query,
                searchFocused: $searchFocused,
                onNewSession: onNewSession,
                onSelectScope: onSelectScope,
                onOpenCommandPalette: openCommandPalette,
                onOpenTaskCenter: effectiveOnOpenTaskCenter,
                onOpenSkills: onOpenSkills
            )
            .sheet(isPresented: $showMaterialsSheet) { materialsSheet }

            if let networkStatus, networkStatus.isVisible,
               networkStatus.kind == .cachedOnly || networkStatus.kind == .offline {
                NetworkStatusBanner(
                    model: networkStatus,
                    onRecheck: onNetworkRecheck,
                    onDismiss: onNetworkDismiss
                )
                .padding(.horizontal, FachuanSpacing.sm)
                .padding(.bottom, FachuanSpacing.xs)
            }

            Rectangle()
                .fill(FachuanColor.border.opacity(0.45))
                .frame(height: 0.5)

            historySectionHeader(activeNonArchivedCount: derived.activeNonArchivedCount)

            if quickFilter != .recent {
                activeFilterChipBar
            }

            if sessions.isEmpty || (isActiveListEmpty(in: derived) && derived.archivedSessions.isEmpty) {
                emptyState
            } else {
                sessionList(derived)
            }

            SessionSidebarFooter(
                userName: userName,
                usageSummary: usageSummary,
                onOpenSettings: onOpenSettings,
                onLogout: onLogout
            )
        }
        .fachuanChromeScale()
        .textSelection(.disabled)
        .background(FachuanMaterial.sidebarBackground(reduceTransparency: reduceTransparency))
        .onAppear {
            loadLocalStateForAccount()
            markCurrentSessionRead()
            refreshQuickFilterCounts()
        }
        .onChange(of: scenePhase) { _, phase in
            if phase == .active { refreshGroupingDay() }
        }
        .onReceive(NotificationCenter.default.publisher(for: .NSCalendarDayChanged)) { _ in
            refreshGroupingDay()
        }
        .onReceive(NotificationCenter.default.publisher(for: .NSSystemTimeZoneDidChange)) { _ in
            refreshGroupingDay()
        }
        .onChange(of: effectiveAccountKey) { _, _ in
            loadLocalStateForAccount()
            markCurrentSessionRead()
            refreshQuickFilterCounts()
        }
        .onChange(of: currentSessionId) { _, _ in
            markCurrentSessionRead()
        }
        .onChange(of: sessions) { oldSessions, newSessions in
            refreshQuickFilterCounts()
            if SessionListReadPolicy.shouldAutoMarkCurrentRead(
                currentSessionId: currentSessionId,
                oldSessions: oldSessions,
                newSessions: newSessions,
                isViewingActive: commandContext.isActive && scenePhase == .active
            ) {
                markCurrentSessionRead()
            }
        }
        .onChange(of: localState) { _, _ in
            refreshQuickFilterCounts()
        }
        .onChange(of: effectivePendingSessionIds) { _, _ in
            refreshQuickFilterCounts()
        }
        .onChange(of: effectiveRunningSessionIds) { _, _ in
            refreshQuickFilterCounts()
        }
        .task(id: query) {
            // W22-02 #5：侧栏搜索 250ms 防抖。新按键会取消旧任务，过期查询绝不回写；
            // 窗口内列表仍按 debouncedQuery 过滤，旧结果保留。
            if query.isEmpty {
                debouncedQuery = ""
                return
            }
            guard query != debouncedQuery else { return }
            if let settled = await SessionSidebarSearch.settledQuery(query) {
                debouncedQuery = settled
            }
        }
        .onReceive(NotificationCenter.default.publisher(for: .fachuanSidebarFocusSearch)) { note in
            guard SessionWindowNotification.shouldHandle(
                notificationObject: note.object,
                userInfo: note.userInfo,
                windowToken: effectiveWindowToken,
                isActive: commandContext.isActive
            ) else { return }
            searchFocused = true
        }
        .onReceive(NotificationCenter.default.publisher(for: .fachuanOpenCommandPalette)) { note in
            guard SessionWindowNotification.shouldHandle(
                notificationObject: note.object,
                userInfo: note.userInfo,
                windowToken: effectiveWindowToken,
                isActive: commandContext.isActive
            ) else { return }
            openCommandPalette()
        }
        .sheet(isPresented: $showCommandPalette, onDismiss: paletteDismissed) {
            SessionCommandPaletteView(
                sessions: sessions,
                scopeOptions: scopeOptions,
                selectedScope: selectedScope,
                pendingSessionIds: effectivePendingSessionIds,
                runningSessionIds: effectiveRunningSessionIds,
                archivedIDs: localState.archivedIDs,
                includeOpenMaterials: effectiveOnLoadFolder != nil && selectedScope.refId != nil,
                onPickSession: { sessionId in
                    markReadSessionIfPresent(sessionId)
                    onSelect(sessionId)
                },
                onPickScope: { option in
                    guard let scope = SessionFilter.scope(from: option) else { return }
                    onSelectScope(scope)
                },
                onAction: performPaletteAction
            )
        }
        .alert("删除会话？", isPresented: Binding(
            get: { deletingSession != nil },
            set: { if !$0 { deletingSession = nil } }
        ), presenting: deletingSession) { session in
            Button("删除", role: .destructive) {
                onDelete(session.sessionId)
                deletingSession = nil
            }
            Button("取消", role: .cancel) { deletingSession = nil }
        } message: { session in
            Text("将删除「\(displayTitle(session))」及其全部消息与审批记录，不可恢复。")
        }
    }
}
