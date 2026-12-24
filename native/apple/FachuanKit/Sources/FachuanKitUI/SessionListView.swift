// 会话侧边栏：对齐 CaseCat / Linear / Claude Desktop 的高密度工作台——
// 原生 macOS 磨砂材质、结构化主导航、按项目/按时间双模分组、两行精炼会话行、极简固定底栏。
import SwiftUI
import FachuanKit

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

    @Environment(\.sessionCommandContext) private var commandContext
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.accessibilityReduceTransparency) private var reduceTransparency

    @State private var collapsed: Set<String> = []
    @State private var expandedGroups: Set<String> = []
    @State private var groupingMode: SessionGroupingMode = .byProject
    @State private var query = ""
    @State private var debouncedQuery = ""
    @State private var renamingSessionId: String?
    @State private var renameDraft = ""
    @State private var deletingSession: AgentSession?
    @State private var hoveredGroupId: String?
    @State private var hoveredSessionId: String?
    @State private var hoveredGroupToggle = false
    @State private var quickFilter: SessionQuickFilter = .recent
    /// 快捷筛选计数缓存：只在会话/本机偏好/待办集合变化时重算（见 `refreshQuickFilterCounts()`）。
    @State private var cachedQuickFilterCounts: [SessionQuickFilter: Int] = [:]
    @State private var archivedExpanded = false
    @State private var localState = SessionLocalState()
    @State private var loadedAccountKey: String?
    @State private var showCommandPalette = false
    @State private var paletteReturnSearchFocus = false
    @State private var openMaterialsAfterPalette = false
    @State private var showMaterialsSheet = false
    @FocusState private var searchFocused: Bool
    @FocusState private var renameFocused: String?
    /// 行级键盘焦点（macOS 全键盘访问）：驱动 `RowStateStyle` 的 keyboardFocus 态。
    @FocusState private var focusedRowId: String?
    @FocusState private var focusedGroupId: String?

    /// 每组默认显示的会话行数；其余收进「显示更多」。
    private let visibleLimit = 8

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

    private var effectivePendingSessionIds: Set<String> {
        pendingSessionIds.isEmpty ? commandContext.pendingSessionIds : pendingSessionIds
    }

    private var effectiveRunningSessionIds: Set<String> {
        runningSessionIds.isEmpty ? commandContext.runningSessionIds : runningSessionIds
    }

    private var effectiveOnOpenTaskCenter: (() -> Void)? {
        onOpenTaskCenter ?? commandContext.onOpenTaskCenter
    }

    private var effectiveOnLoadFolder: ((SessionScope, String) async -> FolderEntries)? {
        onLoadFolder ?? commandContext.onLoadFolder
    }

    private var effectiveWindowToken: UUID? {
        windowToken ?? commandContext.windowToken
    }

    private var effectiveAccountKey: String {
        let raw = accountKey ?? commandContext.accountKey ?? userName ?? ""
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? "anonymous" : trimmed
    }

    private func loadLocalStateForAccount() {
        let key = effectiveAccountKey
        guard loadedAccountKey != key else { return }
        loadedAccountKey = key
        localState = SessionLocalStore(accountKey: key).load()
        expandedGroups = SessionGroupExpansionStore(accountKey: key).load()
        groupingMode = SessionGroupingModeStore(accountKey: key).load()
    }

    private func updateLocalState(_ transform: (inout SessionLocalState) -> Void) {
        var next = localState
        transform(&next)
        guard next != localState else { return }
        localState = next
        SessionLocalStore(accountKey: effectiveAccountKey).save(next)
    }

    /// 记录某分组的展开状态并按账号落盘；搜索态的自动展开不经过这里，不污染持久化偏好。
    private func setGroupExpanded(_ groupID: String, _ expanded: Bool) {
        let next = expanded ? expandedGroups.union([groupID]) : expandedGroups.subtracting([groupID])
        guard next != expandedGroups else { return }
        expandedGroups = next
        SessionGroupExpansionStore(accountKey: effectiveAccountKey).save(next)
    }

    private func toggleGroupingMode() {
        let next = groupingMode.toggled
        groupingMode = next
        SessionGroupingModeStore(accountKey: effectiveAccountKey).save(next)
    }

    private func markRead(_ session: AgentSession) {
        let next = SessionFilter.markingRead(session, in: localState)
        guard next != localState else { return }
        localState = next
        SessionLocalStore(accountKey: effectiveAccountKey).save(next)
    }

    private func markCurrentSessionRead() {
        loadLocalStateForAccount()
        guard let currentSessionId,
              let session = sessions.first(where: { $0.sessionId == currentSessionId }) else { return }
        markRead(session)
    }

    /// 计数缓存：首帧（缓存为空）同步算一次，之后只由 `refreshQuickFilterCounts()` 在输入变化时更新。
    private var quickFilterCounts: [SessionQuickFilter: Int] {
        cachedQuickFilterCounts.isEmpty ? computeQuickFilterCounts() : cachedQuickFilterCounts
    }

    private func computeQuickFilterCounts() -> [SessionQuickFilter: Int] {
        SessionFilter.quickFilterCounts(
            sessions,
            pinnedIDs: localState.pinnedIDs,
            archivedIDs: localState.archivedIDs,
            pendingSessionIds: effectivePendingSessionIds,
            runningSessionIds: effectiveRunningSessionIds
        )
    }

    private func refreshQuickFilterCounts() {
        let next = computeQuickFilterCounts()
        if next != cachedQuickFilterCounts { cachedQuickFilterCounts = next }
    }

    private func filteredSessions(for filter: SessionQuickFilter) -> [AgentSession] {
        SessionFilter.filter(
            sessions,
            quickFilter: filter,
            pinnedIDs: localState.pinnedIDs,
            archivedIDs: localState.archivedIDs,
            pendingSessionIds: effectivePendingSessionIds,
            runningSessionIds: effectiveRunningSessionIds
        )
    }

    private var tree: [SessionGroupNode] {
        let base = SessionTreeBuilder.build(sessions: filteredSessions(for: quickFilter), scopeOptions: scopeOptions)
        return SessionTreeBuilder.filter(base, query: debouncedQuery)
    }

    private var timeGroups: [SessionTimeGroup] {
        let base = SessionTimeGrouper.filter(
            filteredSessions(for: quickFilter),
            scopeOptions: scopeOptions,
            query: debouncedQuery
        )
        return SessionTimeGrouper.group(base)
    }

    private var isActiveListEmpty: Bool {
        groupingMode == .byProject ? tree.isEmpty : timeGroups.isEmpty
    }

    private var activeNonArchivedCount: Int {
        sessions.filter { !localState.archivedIDs.contains($0.sessionId) }.count
    }

    private var archivedSessions: [AgentSession] {
        SessionFilter.archived(sessions, archivedIDs: localState.archivedIDs, query: debouncedQuery)
    }

    private var projectOptions: [ScopeOption] {
        scopeOptions.filter { $0.kind == "contract" }
    }

    private var caseOptions: [ScopeOption] {
        scopeOptions.filter { $0.kind == "case" }
    }

    private var scopeChipTitle: String {
        let title = selectedScope.title.trimmingCharacters(in: .whitespacesAndNewlines)
        if !title.isEmpty { return title }
        switch selectedScope.kind {
        case .chat: return "通用对话"
        case .contract: return "项目"
        case .caseGroup: return "子项目"
        }
    }

    /// 已生效（防抖后）的搜索态：空态文案与分组自动展开按它判断，输入期间不闪「无匹配会话」。
    private var isSearching: Bool {
        SessionSidebarSearch.isSearching(query: debouncedQuery)
    }

    /// 防抖窗口内（已按键但 `debouncedQuery` 尚未追上）：保留旧结果，搜索框右侧显示 mini 进度。
    private var isDebouncingQuery: Bool {
        SessionSidebarSearch.isPending(query: query, debouncedQuery: debouncedQuery)
    }

    // MARK: - Body

    public var body: some View {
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

            historySectionHeader

            if quickFilter != .recent {
                activeFilterChipBar
            }

            if sessions.isEmpty || (isActiveListEmpty && archivedSessions.isEmpty) {
                emptyState
            } else {
                sessionList
            }

            SessionSidebarFooter(
                userName: userName,
                usageSummary: usageSummary,
                onOpenSettings: onOpenSettings,
                onLogout: onLogout
            )
        }
        .textSelection(.disabled)
        .background(FachuanMaterial.sidebarBackground(reduceTransparency: reduceTransparency))
        .onAppear {
            loadLocalStateForAccount()
            markCurrentSessionRead()
            refreshQuickFilterCounts()
        }
        .onChange(of: effectiveAccountKey) { _, _ in
            loadLocalStateForAccount()
            markCurrentSessionRead()
            refreshQuickFilterCounts()
        }
        .onChange(of: currentSessionId) { _, _ in
            markCurrentSessionRead()
        }
        .onChange(of: sessions) { _, _ in
            markCurrentSessionRead()
            refreshQuickFilterCounts()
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

    // MARK: - 历史对话 Header + 分组模式切换 + 筛选菜单

    private var historySectionHeader: some View {
        HStack(spacing: 6) {
            Text("历史对话")
                .fachuanFont(.meta, weight: .medium)
                .foregroundStyle(FachuanColor.mutedForeground)
            if activeNonArchivedCount > 0 {
                Text("\(activeNonArchivedCount)")
                    .fachuanFont(.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .monospacedDigit()
                    .padding(.horizontal, 5)
                    .padding(.vertical, 1)
                    .background(FachuanColor.muted, in: Capsule())
            }
            Spacer(minLength: 4)
            groupingModeToggle
            quickFilterMenu
        }
        .padding(.horizontal, 12)
        .padding(.top, 10)
        .padding(.bottom, 4)
    }

    private var groupingModeToggle: some View {
        Button {
            toggleGroupingMode()
        } label: {
            HStack(spacing: 3) {
                Image(systemName: groupingMode.systemImage)
                    .font(.system(size: 10, weight: .medium))
                    .accessibilityHidden(true)
                Text(groupingMode.title)
                    .fachuanFont(.micro, weight: .medium)
                    .lineLimit(1)
            }
            .foregroundStyle(
                hoveredGroupToggle ? FachuanColor.foreground : FachuanColor.mutedForeground
            )
            .padding(.horizontal, 6)
            .frame(height: 22)
            .contentShape(Rectangle())
        }
        .buttonStyle(FachuanRowButtonStyle(
            isHovered: hoveredGroupToggle,
            cornerRadius: FachuanRadius.ctl
        ))
        .onHover { hoveredGroupToggle = $0 }
        .help(
            groupingMode == .byProject
                ? "当前按项目分组，点击切换为按时间分组"
                : "当前按时间分组，点击切换为按项目分组"
        )
        .accessibilityLabel("切换分组方式，当前：\(groupingMode.title)")
    }

    private var quickFilterMenu: some View {
        Menu {
            ForEach(SessionQuickFilter.allCases) { filter in
                let count = quickFilterCounts[filter] ?? 0
                let selected = quickFilter == filter
                Button {
                    quickFilter = filter
                } label: {
                    let baseTitle = filter != .recent && count > 0
                        ? "\(filter.title)（\(count)）"
                        : filter.title
                    Label(selected ? "✓ \(baseTitle)" : baseTitle, systemImage: filter.systemImage)
                }
            }
        } label: {
            ZStack(alignment: .topTrailing) {
                Image(systemName: "line.3.horizontal.decrease.circle")
                    .accessibilityHidden(true)
                    .font(.system(size: 12, weight: .medium))
                    .foregroundStyle(
                        quickFilter != .recent ? FachuanColor.foreground : FachuanColor.mutedForeground
                    )
                    .frame(width: 22, height: 22)
                    .contentShape(Rectangle())
                if quickFilter != .recent {
                    Circle()
                        .fill(FachuanColor.statusBlueFg)
                        .frame(width: 5, height: 5)
                        .offset(x: -1, y: 2)
                }
            }
        }
        .menuStyle(.borderlessButton)
        .menuIndicator(.hidden)
        .fixedSize()
        .help("筛选会话：最近 / 置顶 / 待处理 / 运行中")
        .accessibilityLabel(quickFilter == .recent ? "筛选会话" : "筛选会话，当前：\(quickFilter.title)")
    }

    /// 仅当激活非「最近」筛选时显示紧凑可移除 chip，替代常驻横向筛选栏。
    private var activeFilterChipBar: some View {
        let count = quickFilterCounts[quickFilter] ?? 0
        return HStack(spacing: 6) {
            HStack(spacing: 4) {
                Image(systemName: quickFilter.systemImage)
                    .font(.system(size: 9, weight: .semibold))
                    .accessibilityHidden(true)
                Text(quickFilter.title)
                    .fachuanFont(.micro, weight: .medium)
                if count > 0 {
                    Text("\(count)")
                        .fachuanFont(.micro)
                        .monospacedDigit()
                }
                Button {
                    quickFilter = .recent
                } label: {
                    Image(systemName: "xmark")
                        .font(.system(size: 8, weight: .bold))
                        .padding(2)
                        .contentShape(Circle())
                        .accessibilityHidden(true)
                }
                .buttonStyle(.plain)
                .accessibilityLabel("清除「\(quickFilter.title)」筛选")
            }
            .foregroundStyle(FachuanColor.accentPillFg)
            .padding(.horizontal, 8)
            .padding(.vertical, 3)
            .background(FachuanColor.accentPillBg, in: Capsule())
            Spacer(minLength: 0)
        }
        .padding(.horizontal, 12)
        .padding(.bottom, 6)
    }

    // MARK: - 命令面板 / 材料

    private func openCommandPalette() {
        if let onOpenCommandPaletteHost {
            onOpenCommandPaletteHost()
            return
        }
        paletteReturnSearchFocus = searchFocused
        openMaterialsAfterPalette = false
        showCommandPalette = true
    }

    private func paletteDismissed() {
        if paletteReturnSearchFocus {
            paletteReturnSearchFocus = false
            Task { @MainActor in searchFocused = true }
        }
        if openMaterialsAfterPalette {
            openMaterialsAfterPalette = false
            showMaterialsSheet = true
        }
    }

    private func markReadSessionIfPresent(_ sessionId: String) {
        guard let session = sessions.first(where: { $0.sessionId == sessionId }) else { return }
        markRead(session)
    }

    private func performPaletteAction(_ action: SessionCommandAction) {
        switch action {
        case .newSessionInScope:
            onNewSession(selectedScope)
        case .openTaskCenter:
            if let token = effectiveWindowToken {
                SessionWindowNotification.post(.fachuanOpenTaskCenter, windowToken: token)
            }
            effectiveOnOpenTaskCenter?()
        case .openMaterials:
            guard effectiveOnLoadFolder != nil, selectedScope.refId != nil else { return }
            openMaterialsAfterPalette = true
        }
    }

    @ViewBuilder
    private var materialsSheet: some View {
        if let loader = effectiveOnLoadFolder, let refId = selectedScope.refId {
            FolderTreeSheet(
                title: selectedScope.kind == .caseGroup ? "案件材料" : "合同材料",
                ownerKind: selectedScope.kind == .caseGroup ? "case" : "contract",
                ownerId: refId,
                loadEntries: { subpath in await loader(selectedScope, subpath) },
                onPick: { _ in showMaterialsSheet = false }
            )
        } else {
            Text("当前没有可打开的材料目录")
                .fachuanFont(.small)
                .foregroundStyle(FachuanColor.mutedForeground)
                .padding(FachuanSpacing.lg)
        }
    }

    // MARK: - Empty State

    private var emptyState: some View {
        VStack(spacing: 6) {
            Spacer()
            Image(systemName: emptyStateIcon)
                .accessibilityHidden(true)
                .font(.system(size: 18, weight: .regular))
                // a11y-allow-nontext-alpha: 空态装饰图标（SC 1.4.11 非文本 3:1，已过）
                .foregroundStyle(FachuanColor.mutedForeground.opacity(0.7))
            Text(emptyStateTitle)
                .fachuanFont(.meta, weight: .medium)
                .foregroundStyle(FachuanColor.foreground.opacity(0.85))
                .multilineTextAlignment(.center)
            // 空态三件套：图标 + 原因句（为什么空、去哪） + 唯一主操作。
            Text(emptyStateMessage)
                .fachuanFont(.micro)
                .foregroundStyle(FachuanColor.mutedForeground)
                .multilineTextAlignment(.center)
                .fixedSize(horizontal: false, vertical: true)
            if let action = emptyStateAction {
                Button(action: action.run) {
                    Label(action.title, systemImage: action.icon)
                        .fachuanFont(.meta, weight: .medium)
                        .foregroundStyle(FachuanColor.primaryForeground)
                        .padding(.horizontal, FachuanSpacing.md)
                        .frame(height: 26)
                        .background(
                            FachuanColor.primary,
                            in: RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous)
                        )
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .padding(.top, 4)
                .help(action.help)
                .accessibilityLabel(action.title)
            }
            Spacer()
        }
        .padding(.horizontal, FachuanSpacing.lg)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    /// 空态唯一主操作：搜索无结果清空搜索、筛选无结果回到全部、真无会话才新建。
    private var emptyStateAction: (title: String, icon: String, help: String, run: () -> Void)? {
        if isSearching {
            return ("清空搜索", "xmark.circle", "清空搜索并查看全部会话", {
                query = ""
                searchFocused = true
            })
        }
        if sessions.isEmpty {
            return ("新对话", "square.and.pencil", "在「\(scopeChipTitle)」新建会话", {
                onNewSession(selectedScope)
            })
        }
        if quickFilter != .recent {
            return ("查看全部会话", "list.bullet", "回到「最近」筛选", {
                quickFilter = .recent
            })
        }
        return nil
    }

    private var emptyStateIcon: String {
        if isSearching { return "magnifyingglass" }
        switch quickFilter {
        case .recent: return "bubble.left.and.bubble.right"
        case .pinned: return "pin.fill"
        case .pending: return "tray"
        case .running: return "play.circle"
        }
    }

    private var emptyStateTitle: String {
        SessionSidebarSearch.emptyStateTitle(
            query: query,
            debouncedQuery: debouncedQuery,
            quickFilter: quickFilter
        )
    }

    /// 原因句：解释「为什么是空的」以及下一步去哪，搜索态带出真实查询词。
    private var emptyStateMessage: String {
        if isSearching {
            return "没有找到「\(query.trimmingCharacters(in: .whitespacesAndNewlines))」；搜索范围为会话标题与分组/项目名。"
        }
        if sessions.isEmpty {
            return "「\(scopeChipTitle)」下还没有会话；点「新对话」开始第一次对话。"
        }
        switch quickFilter {
        case .recent: return "当前筛选下没有会话；可切换筛选，或点上方「新建对话」开始新会话。"
        case .pinned: return "还没有置顶会话；在会话行的「…」菜单里可置顶。"
        case .pending: return "没有等待你处理的会话；需要审批或确认的会话会自动出现在这里。"
        case .running: return "没有正在运行的会话；回答进行中或后台任务运行时会出现在这里。"
        }
    }

    // MARK: - Session List

    private var sessionList: some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 2) {
                if isActiveListEmpty && !archivedSessions.isEmpty {
                    Text("当前筛选下没有会话")
                        .fachuanFont(.meta)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .padding(.horizontal, FachuanSpacing.sm)
                        .padding(.vertical, FachuanSpacing.xs)
                }
                if groupingMode == .byProject {
                    ForEach(tree) { group in
                        projectGroupView(group, depth: 0)
                    }
                } else {
                    ForEach(timeGroups) { group in
                        timeGroupView(group)
                    }
                }
                archivedSection
            }
            .padding(.horizontal, 8)
            .padding(.top, 2)
            .padding(.bottom, 8)
        }
        .scrollIndicators(.never)
        #if os(iOS)
        .refreshable {
            await onRefresh?()
        }
        .sensoryFeedback(.selection, trigger: currentSessionId)
        #endif
    }

    // MARK: - 按项目分组树

    private func projectGroupView(_ group: SessionGroupNode, depth: Int) -> AnyView {
        AnyView(projectGroupContentView(group, depth: depth))
    }

    @ViewBuilder
    private func projectGroupContentView(_ group: SessionGroupNode, depth: Int) -> some View {
        let isCollapsed = collapsed.contains(group.id)
        let isCurrentGroup = isCurrentGroupNode(group)
        let count = group.flattenedSessionCount()

        SessionSidebarGroupHeader(
            icon: groupIcon(group.kind),
            label: group.label,
            count: count,
            depth: depth,
            isCollapsed: isCollapsed,
            isCurrentGroup: isCurrentGroup,
            isHovered: hoveredGroupId == group.id,
            isKeyboardFocused: focusedGroupId == group.id,
            trailingHint: nil
        ) {
            FachuanMotion.run(reduceMotion: reduceMotion, animation: .easeInOut(duration: 0.15)) {
                if isCollapsed { collapsed.remove(group.id) } else { collapsed.insert(group.id) }
            }
        }
        .onHover { hovering in
            if hovering { hoveredGroupId = group.id }
            else if hoveredGroupId == group.id { hoveredGroupId = nil }
        }
        #if os(macOS)
        .focused($focusedGroupId, equals: group.id)
        #endif
        .contextMenu {
            if group.kind == .contract, let refId = group.refId {
                Button {
                    onNewSession(SessionScope(kind: .contract, refId: refId, title: group.label))
                } label: {
                    Label("在此项目新建会话", systemImage: "plus.bubble")
                        .labelStyle(.titleAndIcon)
                }
            }
            if group.kind == .caseGroup, let refId = group.refId {
                Button {
                    onNewSession(SessionScope(kind: .caseGroup, refId: refId, title: group.label))
                } label: {
                    Label("在此子项目新建会话", systemImage: "plus.bubble")
                        .labelStyle(.titleAndIcon)
                }
            }
        }

        if !isCollapsed {
            if !group.sessions.isEmpty {
                foldedSessionRows(
                    groupID: group.id,
                    groupLabel: group.label,
                    sessions: group.sessions,
                    leadingIndent: CGFloat(depth) * 10 + 4,
                    showScopeTag: false
                )
            }
            ForEach(group.children) { child in
                projectGroupView(child, depth: depth + 1)
            }
        }
    }

    // MARK: - 按时间分组

    @ViewBuilder
    private func timeGroupView(_ group: SessionTimeGroup) -> some View {
        let isCollapsed = collapsed.contains(group.id)
        let isCurrentGroup = currentSessionId.map { id in
            group.sessions.contains(where: { $0.sessionId == id })
        } ?? false

        SessionSidebarGroupHeader(
            icon: group.bucket.systemImage,
            label: group.bucket.title,
            count: group.sessions.count,
            depth: 0,
            isCollapsed: isCollapsed,
            isCurrentGroup: isCurrentGroup,
            isHovered: hoveredGroupId == group.id,
            isKeyboardFocused: focusedGroupId == group.id,
            trailingHint: nil
        ) {
            FachuanMotion.run(reduceMotion: reduceMotion, animation: .easeInOut(duration: 0.15)) {
                if isCollapsed { collapsed.remove(group.id) } else { collapsed.insert(group.id) }
            }
        }
        .onHover { hovering in
            if hovering { hoveredGroupId = group.id }
            else if hoveredGroupId == group.id { hoveredGroupId = nil }
        }
        #if os(macOS)
        .focused($focusedGroupId, equals: group.id)
        #endif

        if !isCollapsed {
            foldedSessionRows(
                groupID: group.id,
                groupLabel: group.bucket.title,
                sessions: group.sessions,
                leadingIndent: 0,
                showScopeTag: true
            )
        }
    }

    // MARK: - 折叠组会话行（复用 limit: 8）

    @ViewBuilder
    private func foldedSessionRows(
        groupID: String,
        groupLabel: String,
        sessions: [AgentSession],
        leadingIndent: CGFloat,
        showScopeTag: Bool
    ) -> some View {
        let folded = SessionFilter.foldingGroup(
            sessions,
            expanded: expandedGroups.contains(groupID),
            isSearching: isSearching,
            limit: visibleLimit
        )
        LazyVStack(alignment: .leading, spacing: 2) {
            ForEach(folded.visible) { session in
                sessionRowView(session, showScopeTag: showScopeTag)
            }
            if folded.hiddenCount > 0 {
                SessionSidebarFoldButton(
                    title: "显示更多（\(folded.hiddenCount)）",
                    helpText: "展开「\(groupLabel)」其余 \(folded.hiddenCount) 个会话",
                    accessibility: "展开「\(groupLabel)」其余 \(folded.hiddenCount) 个会话"
                ) {
                    setGroupExpanded(groupID, true)
                }
            } else if folded.isOverflowing && !isSearching {
                SessionSidebarFoldButton(
                    title: "收起",
                    helpText: "收起「\(groupLabel)」为最近 \(visibleLimit) 个会话",
                    accessibility: "收起「\(groupLabel)」"
                ) {
                    setGroupExpanded(groupID, false)
                }
            }
        }
        .padding(.leading, leadingIndent)
    }

    // MARK: - 已归档分区

    @ViewBuilder
    private var archivedSection: some View {
        if !archivedSessions.isEmpty {
            VStack(alignment: .leading, spacing: 2) {
                Rectangle()
                    .fill(FachuanColor.border.opacity(0.45))
                    .frame(height: 0.5)
                    .padding(.vertical, 4)

                SessionSidebarGroupHeader(
                    icon: "archivebox",
                    label: "已归档",
                    count: archivedSessions.count,
                    depth: 0,
                    isCollapsed: !archivedExpanded,
                    isCurrentGroup: false,
                    isHovered: hoveredGroupId == "archived",
                    isKeyboardFocused: focusedGroupId == "archived",
                    trailingHint: "仅本机"
                ) {
                    FachuanMotion.run(reduceMotion: reduceMotion, animation: .easeInOut(duration: 0.15)) {
                        archivedExpanded.toggle()
                    }
                }
                .onHover { hovering in
                    if hovering { hoveredGroupId = "archived" }
                    else if hoveredGroupId == "archived" { hoveredGroupId = nil }
                }
                #if os(macOS)
                .focused($focusedGroupId, equals: "archived")
                #endif
                .help("已归档会话只保存在本机，不删除原会话")
                .accessibilityLabel("已归档会话")
                .accessibilityValue("\(archivedSessions.count) 个，\(archivedExpanded ? "已展开" : "已折叠")")

                if archivedExpanded {
                    LazyVStack(alignment: .leading, spacing: 2) {
                        ForEach(archivedSessions) { session in
                            sessionRowView(session, showScopeTag: groupingMode == .byTime)
                        }
                    }
                }
            }
            .padding(.top, 4)
        }
    }

    // MARK: - Session Row Bridge

    @ViewBuilder
    private func sessionRowView(_ session: AgentSession, showScopeTag: Bool) -> some View {
        if renamingSessionId == session.sessionId {
            SessionSidebarRenameRow(
                sessionId: session.sessionId,
                initialTitle: displayTitle(session),
                draft: $renameDraft,
                renameFocused: $renameFocused,
                onCommit: { commitRename(session) },
                onCancel: { renamingSessionId = nil }
            )
        } else {
            let isCurrent = session.sessionId == currentSessionId
            let isPinned = localState.pinnedIDs.contains(session.sessionId)
            let isArchived = localState.archivedIDs.contains(session.sessionId)
            let isUnread = !isCurrent && SessionFilter.isUnread(
                session,
                lastReadUpdatedAt: localState.lastReadUpdatedAt
            )
            let rowStatus = SessionFilter.rowStatus(
                for: session,
                pendingSessionIds: effectivePendingSessionIds,
                runningSessionIds: effectiveRunningSessionIds
            )
            let scopeTag = showScopeTag
                ? SessionTimeGrouper.scopeTag(for: session, scopeOptions: scopeOptions)
                : nil

            SessionSidebarRow(
                session: session,
                displayTitle: displayTitle(session),
                isCurrent: isCurrent,
                isHovered: hoveredSessionId == session.sessionId,
                isKeyboardFocused: focusedRowId == session.sessionId,
                isPinned: isPinned,
                isArchived: isArchived,
                isUnread: isUnread,
                rowStatus: rowStatus,
                scopeTag: scopeTag,
                isDisabled: renamingSessionId != nil,
                canRename: onRename != nil,
                onSelect: {
                    markRead(session)
                    onSelect(session.sessionId)
                },
                onHoverChanged: { hovering in
                    if hovering { hoveredSessionId = session.sessionId }
                    else if hoveredSessionId == session.sessionId { hoveredSessionId = nil }
                },
                onTogglePin: {
                    updateLocalState { $0 = SessionFilter.togglingPinned(session.sessionId, in: $0) }
                },
                onToggleArchive: {
                    updateLocalState { $0 = SessionFilter.togglingArchived(session.sessionId, in: $0) }
                },
                onStartRename: { startRename(session) },
                onRequestDelete: { deletingSession = session }
            )
            #if os(macOS)
            .focused($focusedRowId, equals: session.sessionId)
            #endif
        }
    }

    // MARK: - Helpers

    private func groupIcon(_ kind: SessionGroupNode.Kind) -> String {
        switch kind {
        case .chat: return "bubble.left.and.bubble.right"
        case .contract: return "folder"
        case .caseGroup: return "folder.fill"
        case .task: return "clock"
        }
    }

    private func isCurrentGroupNode(_ group: SessionGroupNode) -> Bool {
        guard let currentSessionId else { return false }
        if group.sessions.contains(where: { $0.sessionId == currentSessionId }) { return true }
        return group.children.contains(where: isCurrentGroupNode)
    }

    private func startRename(_ session: AgentSession) {
        renameDraft = session.title
        renamingSessionId = session.sessionId
    }

    private func commitRename(_ session: AgentSession) {
        guard renamingSessionId == session.sessionId else { return }
        let title = renameDraft.trimmingCharacters(in: .whitespacesAndNewlines)
        renamingSessionId = nil
        if !title.isEmpty, title != session.title {
            onRename?(session.sessionId, title)
        }
    }

    private func displayTitle(_ session: AgentSession) -> String {
        let trimmed = session.title.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? "新会话" : trimmed
    }
}
