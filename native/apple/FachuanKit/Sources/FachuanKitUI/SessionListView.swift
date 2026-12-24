// 会话侧边栏：对齐 Codex / Claude 的紧凑列表——单行会话、悬停「…」菜单、
// 顶部「新对话」+ 归属切换、分组「显示更多」、底部账号行。
import SwiftUI
import FachuanKit
#if os(macOS)
import AppKit
#endif

private extension Notification.Name {
    /// 与 App 层 `Notification.Name.fachuanFocusSearch` 同名字符串（跨模块按字符串汇合）。
    static let fachuanSidebarFocusSearch = Notification.Name("fachuanFocusSearch")
}

/// 当前窗口的 Bot 命令处理器：由 `BotTabView` 用 `focusedSceneValue` 注入，
/// macOS 菜单命令（`FachuanCommands`）经 `@FocusedValue` 只调用前台窗口的处理器。
public struct FachuanWindowCommandHandler {
    public var windowToken: UUID
    /// 菜单启用性/动态标题需要的只读窗口状态（由 `CopilotScreen` 随视图刷新重新注入）。
    public var isStreaming: Bool
    public var inspectorOpen: Bool
    public var newSession: () -> Void
    public var openCommandPalette: () -> Void
    public var focusSearch: (() -> Void)?
    public var findInSession: (() -> Void)?
    public var stopStreaming: (() -> Void)?
    public var toggleInspector: (() -> Void)?
    public var openTaskCenter: (() -> Void)?

    public init(windowToken: UUID, isStreaming: Bool = false, inspectorOpen: Bool = false,
                newSession: @escaping () -> Void,
                openCommandPalette: @escaping () -> Void, focusSearch: (() -> Void)? = nil,
                findInSession: (() -> Void)? = nil, stopStreaming: (() -> Void)? = nil,
                toggleInspector: (() -> Void)? = nil, openTaskCenter: (() -> Void)? = nil) {
        self.windowToken = windowToken
        self.isStreaming = isStreaming
        self.inspectorOpen = inspectorOpen
        self.newSession = newSession
        self.openCommandPalette = openCommandPalette
        self.focusSearch = focusSearch
        self.findInSession = findInSession
        self.stopStreaming = stopStreaming
        self.toggleInspector = toggleInspector
        self.openTaskCenter = openTaskCenter
    }
}

public struct FachuanWindowCommandHandlerKey: FocusedValueKey {
    public typealias Value = FachuanWindowCommandHandler
}

public extension FocusedValues {
    var fachuanWindowCommands: FachuanWindowCommandHandler? {
        get { self[FachuanWindowCommandHandlerKey.self] }
        set { self[FachuanWindowCommandHandlerKey.self] = newValue }
    }
}

/// Bot 窗口经环境透传给 `SessionListView` 的窗口级上下文（令牌 / 账号 / 待办 / 回调）。
/// 值随窗口与登录态创建，标记 `@unchecked Sendable` 仅供 SwiftUI 环境传递。
public struct SessionCommandContext: @unchecked Sendable {
    public var windowToken: UUID?
    public var accountKey: String?
    public var pendingSessionIds: Set<String>
    public var runningSessionIds: Set<String>
    public var onOpenTaskCenter: (() -> Void)?
    public var onLoadFolder: ((SessionScope, String) async -> FolderEntries)?
    /// 所在标签是否激活（Web 标签下 Bot 视图仍在视图树内，命令通知须按此拦截）。
    public var isActive: Bool

    public init(windowToken: UUID? = nil, isActive: Bool = true, accountKey: String? = nil,
                pendingSessionIds: Set<String> = [], runningSessionIds: Set<String> = [],
                onOpenTaskCenter: (() -> Void)? = nil,
                onLoadFolder: ((SessionScope, String) async -> FolderEntries)? = nil) {
        self.windowToken = windowToken
        self.isActive = isActive
        self.accountKey = accountKey
        self.pendingSessionIds = pendingSessionIds
        self.runningSessionIds = runningSessionIds
        self.onOpenTaskCenter = onOpenTaskCenter
        self.onLoadFolder = onLoadFolder
    }
}

private struct SessionCommandContextKey: EnvironmentKey {
    static let defaultValue = SessionCommandContext()
}

public extension EnvironmentValues {
    var sessionCommandContext: SessionCommandContext {
        get { self[SessionCommandContextKey.self] }
        set { self[SessionCommandContextKey.self] = newValue }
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
    /// 本机偏好（置顶/归档/已读）的账号命名空间；缺省回退环境或 `userName`。
    public let accountKey: String?
    /// 窗口令牌：命令面板与兜底通知按窗口过滤。
    public let windowToken: UUID?
    /// 真实用量统计（可选；展示在底部账号栏弹出卡片）。
    public let usageSummary: UsageSummary?
    /// iOS 下拉刷新会话列表回调。
    public let onRefresh: (() async -> Void)?
    /// iOS 原生设置面板入口。
    public let onOpenSettings: (() -> Void)?
    /// 单一网络/可达性横幅模型（nil 不显示）；复用聊天区同一 `NetworkStatusModel`，
    /// 让侧栏与聊天区共享 dismiss / errorBanner 优先级，避免两套离线可见性模型。
    public let networkStatus: NetworkStatusModel?
    public let onNetworkRecheck: (() -> Void)?
    public let onNetworkDismiss: (() -> Void)?

    @Environment(\.sessionCommandContext) private var commandContext
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    @State private var collapsed: Set<String> = []
    @State private var expandedGroups: Set<String> = []
    @State private var showScopePicker = false
    @State private var scopePickerAvailableHeight: CGFloat?
    @State private var showUsagePopover = false
    @State private var query = ""
    @State private var debouncedQuery = ""
    @State private var renamingSessionId: String?
    @State private var renameDraft = ""
    @State private var deletingSession: AgentSession?
    @State private var hoveredGroupId: String?
    @State private var hoveredSessionId: String?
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
        onNetworkDismiss: (() -> Void)? = nil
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
    }

    // MARK: 窗口上下文 / 本机偏好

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

    /// 顶栏压缩：默认「最近」且无置顶/待处理/运行中会话时整行隐藏筛选条（改由搜索框右侧菜单进入）。
    private var showsQuickFilterBar: Bool {
        if quickFilter != .recent { return true }
        return (quickFilterCounts[.pinned] ?? 0) > 0
            || (quickFilterCounts[.pending] ?? 0) > 0
            || (quickFilterCounts[.running] ?? 0) > 0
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

    private var archivedSessions: [AgentSession] {
        SessionFilter.archived(sessions, archivedIDs: localState.archivedIDs, query: debouncedQuery)
    }

    private var projectOptions: [ScopeOption] {
        scopeOptions.filter { $0.kind == "contract" }
    }

    private var caseOptions: [ScopeOption] {
        scopeOptions.filter { $0.kind == "case" }
    }

    /// 已生效（防抖后）的搜索态：空态文案与分组自动展开按它判断，输入期间不闪「无匹配会话」。
    private var isSearching: Bool {
        SessionSidebarSearch.isSearching(query: debouncedQuery)
    }

    /// 防抖窗口内（已按键但 `debouncedQuery` 尚未追上）：保留旧结果，搜索框右侧显示 mini 进度。
    private var isDebouncingQuery: Bool {
        SessionSidebarSearch.isPending(query: query, debouncedQuery: debouncedQuery)
    }

    public var body: some View {
        VStack(spacing: 0) {
            header
            if let networkStatus, networkStatus.isVisible,
               networkStatus.kind == .cachedOnly || networkStatus.kind == .offline {
                NetworkStatusBanner(
                    model: networkStatus,
                    onRecheck: onNetworkRecheck,
                    onDismiss: onNetworkDismiss
                )
                .padding(.horizontal, FachuanSpacing.sm)
                .padding(.top, FachuanSpacing.xs)
            }
            newChatRow
            searchField
            if showsQuickFilterBar {
                quickFilterBar
            }
            Divider().overlay(FachuanColor.border.opacity(0.7))
            if sessions.isEmpty || (tree.isEmpty && archivedSessions.isEmpty) {
                emptyState
            } else {
                sessionList
            }
            footer
        }
        .background(FachuanColor.sidebar)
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
            // 窗口内 `tree` 仍按 debouncedQuery 过滤，旧结果保留。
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
            guard SessionWindowNotification.shouldHandle(notificationObject: note.object,
                                                         userInfo: note.userInfo,
                                                         windowToken: effectiveWindowToken,
                                                         isActive: commandContext.isActive) else { return }
            searchFocused = true
        }
        .onReceive(NotificationCenter.default.publisher(for: .fachuanOpenCommandPalette)) { note in
            guard SessionWindowNotification.shouldHandle(notificationObject: note.object,
                                                         userInfo: note.userInfo,
                                                         windowToken: effectiveWindowToken,
                                                         isActive: commandContext.isActive) else { return }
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

    // MARK: Header

    private var header: some View {
        HStack(spacing: 8) {
            SquirrelPet(size: 18)
            Text("法穿 Bot")
                .font(FachuanType.lead.weight(.semibold))
                .foregroundStyle(FachuanColor.foreground)
            Spacer(minLength: 0)
        }
        .padding(.horizontal, FachuanSpacing.md)
        .padding(.top, 10)
        .padding(.bottom, FachuanSpacing.xs)
        .sheet(isPresented: $showMaterialsSheet) { materialsSheet }
    }

    /// 「新对话」主入口 + 归属切换 chip（同 Web `SessionSidebar` 的新对话按钮）。
    private var newChatRow: some View {
        HStack(spacing: 6) {
            Button {
                onNewSession(selectedScope)
            } label: {
                HStack(spacing: 6) {
                    Image(systemName: "square.and.pencil")
                        .font(.system(size: 12, weight: .medium))
                    Text("新对话")
                        .font(FachuanType.small.weight(.medium))
                    Spacer(minLength: 0)
                }
                .foregroundStyle(FachuanColor.foreground)
                .padding(.horizontal, FachuanSpacing.sm)
                .frame(height: 30)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(FachuanColor.card.opacity(0.75), in: RoundedRectangle(cornerRadius: FachuanRadius.ctl))
                .overlay(
                    RoundedRectangle(cornerRadius: FachuanRadius.ctl)
                        .stroke(FachuanColor.border.opacity(0.9), lineWidth: 1)
                )
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .help("在「\(scopeChipTitle)」新建会话")
            .accessibilityLabel("新对话")

            scopeChip
        }
        .padding(.horizontal, FachuanSpacing.sm)
        .padding(.bottom, 6)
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

    private var scopeChip: some View {
        Button {
            // 在弹窗打开前记录宿主窗口/屏幕可用高度，避免 popover 自身成为 keyWindow 后量到自己。
            #if os(macOS)
            let window = NSApp.keyWindow ?? NSApp.mainWindow
            let windowHeight = window?.contentLayoutRect.height
            let screenHeight = (window?.screen ?? NSScreen.main)?.visibleFrame.height
            scopePickerAvailableHeight = [windowHeight, screenHeight].compactMap { $0 }.min()
            #endif
            showScopePicker = true
        } label: {
            HStack(spacing: 3) {
                Image(systemName: scopeIcon(selectedScope.kind))
                    .font(.system(size: 10, weight: .medium))
                Text(scopeChipTitle)
                    .font(FachuanType.meta)
                    .lineLimit(1)
                Image(systemName: "chevron.down")
                    .font(.system(size: 8, weight: .semibold))
            }
            .foregroundStyle(FachuanColor.mutedForeground)
            .padding(.horizontal, 7)
            .frame(height: 30)
            .frame(maxWidth: 132)
            .background(FachuanColor.card.opacity(0.75), in: RoundedRectangle(cornerRadius: FachuanRadius.ctl))
            .overlay(
                RoundedRectangle(cornerRadius: FachuanRadius.ctl)
                    .stroke(FachuanColor.border.opacity(0.9), lineWidth: 1)
            )
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel("新会话归属：\(scopeChipTitle)")
        .help("新会话归属：\(scopeChipTitle)。点击切换 通用 / 项目 / 子项目")
        #if os(macOS)
        .popover(isPresented: $showScopePicker, arrowEdge: .top) { scopePickerSheet }
        #else
        .sheet(isPresented: $showScopePicker) { scopePickerSheet }
        #endif
    }

    private var scopePickerSheet: some View {
        ScopePickerSheet(
            projectOptions: projectOptions,
            caseOptions: caseOptions,
            selected: selectedScope,
            onPick: { scope in
                showScopePicker = false
                onSelectScope(scope)
            },
            onCancel: { showScopePicker = false },
            availableHeight: scopePickerAvailableHeight
        )
    }

    private var searchField: some View {
        HStack(spacing: 5) {
            Image(systemName: "magnifyingglass")
                .font(.system(size: 11, weight: .medium))
                .foregroundStyle(FachuanColor.mutedForeground)
            TextField("搜索会话", text: $query)
                .textFieldStyle(.plain)
                .font(FachuanType.small)
                .foregroundStyle(FachuanColor.foreground)
                .focused($searchFocused)
            if query.isEmpty {
                #if os(macOS)
                Text("⌥⌘F")
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
                #endif
            } else {
                if isDebouncingQuery {
                    ProgressView()
                        .controlSize(.mini)
                        .accessibilityLabel("搜索中")
                }
                Button {
                    query = ""
                } label: {
                    Image(systemName: "xmark.circle.fill")
                        .font(FachuanType.meta)
                        .foregroundStyle(FachuanColor.mutedForeground)
                }
                .buttonStyle(.plain)
                .accessibilityLabel("清空搜索")
            }
            if !showsQuickFilterBar {
                quickFilterMenu
            }
        }
        .padding(.horizontal, FachuanSpacing.sm)
        .frame(height: 28)
        .background(FachuanColor.sidebarHover, in: RoundedRectangle(cornerRadius: FachuanRadius.ctl))
        .padding(.horizontal, FachuanSpacing.sm)
        .padding(.bottom, FachuanSpacing.sm)
    }

    /// 顶部快捷筛选：最近 / 置顶 / 待处理 / 运行中。只按会话 ID 过滤，不改归属。
    private var quickFilterBar: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 4) {
                ForEach(SessionQuickFilter.allCases) { filter in
                    let selected = quickFilter == filter
                    let count = quickFilterCounts[filter] ?? 0
                    // 零计数的非「最近」筛选不占位；被选中的筛选始终保留，避免选中态突然消失。
                    if filter == .recent || selected || count > 0 {
                        Button {
                            quickFilter = filter
                        } label: {
                            HStack(spacing: 4) {
                                Image(systemName: filter.systemImage)
                                    .font(.system(size: 9, weight: .medium))
                                Text(filter.title)
                                    .font(FachuanType.meta.weight(selected ? .semibold : .regular))
                                if filter != .recent, count > 0 {
                                    Text("\(count)")
                                        .font(FachuanType.micro)
                                        .monospacedDigit()
                                        .opacity(0.8)
                                }
                            }
                            .foregroundStyle(selected ? FachuanColor.foreground : FachuanColor.mutedForeground)
                            .padding(.horizontal, 7)
                            .frame(height: 24)
                            .background(
                                selected ? FachuanColor.sidebarActive : FachuanColor.card.opacity(0.55),
                                in: RoundedRectangle(cornerRadius: FachuanRadius.ctl)
                            )
                            .overlay(
                                RoundedRectangle(cornerRadius: FachuanRadius.ctl)
                                    .stroke(FachuanColor.border.opacity(selected ? 0.9 : 0.55), lineWidth: 1)
                            )
                            .contentShape(Rectangle())
                        }
                        .buttonStyle(.plain)
                        .accessibilityLabel(count > 0 ? "\(filter.title)筛选，\(count) 条" : "\(filter.title)筛选")
                        .accessibilityAddTraits(selected ? .isSelected : [])
                    }
                }
            }
            .padding(.horizontal, FachuanSpacing.sm)
        }
        .padding(.bottom, FachuanSpacing.sm)
    }

    /// 筛选条收起时的紧凑入口：搜索框右侧菜单，四项筛选始终可达（含计数）。
    private var quickFilterMenu: some View {
        Menu {
            ForEach(SessionQuickFilter.allCases) { filter in
                let count = quickFilterCounts[filter] ?? 0
                Button {
                    quickFilter = filter
                } label: {
                    Label(filter != .recent && count > 0 ? "\(filter.title)（\(count)）" : filter.title,
                          systemImage: filter.systemImage)
                }
            }
        } label: {
            Image(systemName: "line.3.horizontal.decrease.circle")
                .font(.system(size: 11, weight: .medium))
                .foregroundStyle(FachuanColor.mutedForeground)
                .frame(width: 18, height: 18)
                .contentShape(Rectangle())
        }
        .menuStyle(.borderlessButton)
        .menuIndicator(.hidden)
        .fixedSize()
        .help("筛选会话：最近 / 置顶 / 待处理 / 运行中")
        .accessibilityLabel("筛选会话")
    }

    // MARK: 命令面板 / 材料

    private func openCommandPalette() {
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
                .font(FachuanType.small)
                .foregroundStyle(FachuanColor.mutedForeground)
                .padding(FachuanSpacing.lg)
        }
    }

    private func scopeIcon(_ kind: SessionScope.Kind) -> String {
        switch kind {
        case .chat: return "bubble.left"
        case .contract: return "folder"
        case .caseGroup: return "folder.fill.badge.person.crop"
        }
    }

    // MARK: List

    private var emptyState: some View {
        VStack(spacing: 6) {
            Spacer()
            Image(systemName: emptyStateIcon)
                .font(.system(size: 18, weight: .regular))
                // a11y-allow-nontext-alpha: 空态装饰图标（SC 1.4.11 非文本 3:1，已过）
                .foregroundStyle(FachuanColor.mutedForeground.opacity(0.7))
            Text(emptyStateTitle)
                .font(FachuanType.meta.weight(.medium))
                .foregroundStyle(FachuanColor.foreground.opacity(0.85))
                .multilineTextAlignment(.center)
            // 空态三件套：图标 + 原因句（为什么空、去哪） + 唯一主操作。
            Text(emptyStateMessage)
                .font(FachuanType.micro)
                .foregroundStyle(FachuanColor.mutedForeground)
                .multilineTextAlignment(.center)
                .fixedSize(horizontal: false, vertical: true)
            if let action = emptyStateAction {
                Button(action: action.run) {
                    Label(action.title, systemImage: action.icon)
                        .font(FachuanType.meta.weight(.medium))
                        .foregroundStyle(FachuanColor.primaryForeground)
                        .padding(.horizontal, FachuanSpacing.md)
                        .frame(height: 26)
                        .background(FachuanColor.primary, in: RoundedRectangle(cornerRadius: FachuanRadius.ctl))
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
        case .recent: return "当前筛选下没有会话；可切换筛选，或点上方「新对话」开始新会话。"
        case .pinned: return "还没有置顶会话；在会话行的「…」菜单里可置顶。"
        case .pending: return "没有等待你处理的会话；需要审批或确认的会话会自动出现在这里。"
        case .running: return "没有正在运行的会话；回答进行中或后台任务运行时会出现在这里。"
        }
    }

    private var sessionList: some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 1) {
                if tree.isEmpty && !archivedSessions.isEmpty {
                    Text("当前筛选下没有会话")
                        .font(FachuanType.meta)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .padding(.horizontal, FachuanSpacing.sm)
                        .padding(.vertical, FachuanSpacing.xs)
                }
                ForEach(tree) { group in
                    groupView(group, depth: 0)
                }
                archivedSection
            }
            .padding(.horizontal, 6)
            .padding(.vertical, 6)
        }
        .scrollIndicators(.hidden)
        #if os(iOS)
        .refreshable {
            await onRefresh?()
        }
        .sensoryFeedback(.selection, trigger: currentSessionId)
        #endif
    }

    /// 已归档分区：可折叠、仅本机、不删除会话。
    @ViewBuilder
    private var archivedSection: some View {
        if !archivedSessions.isEmpty {
            VStack(alignment: .leading, spacing: 1) {
                Button {
                    FachuanMotion.run(reduceMotion: reduceMotion, animation: .easeInOut(duration: 0.15)) {
                        archivedExpanded.toggle()
                    }
                } label: {
                    HStack(spacing: 6) {
                        Image(systemName: "chevron.right")
                            .font(.system(size: 9, weight: .semibold))
                            // a11y-allow-nontext-alpha: 折叠箭头图标（SC 1.4.11 非文本 3:1，已过）
                            .foregroundStyle(FachuanColor.mutedForeground.opacity(0.75))
                            .rotationEffect(.degrees(archivedExpanded ? 90 : 0))
                            .animation(FachuanMotion.animation(.easeInOut(duration: 0.15), reduceMotion: reduceMotion),
                                       value: archivedExpanded)
                            .frame(width: 10)
                        Image(systemName: "archivebox")
                            .font(.system(size: 11, weight: .medium))
                            .foregroundStyle(FachuanColor.mutedForeground)
                            .frame(width: 14)
                        Text("已归档")
                            .font(FachuanType.small.weight(.medium))
                            .foregroundStyle(FachuanColor.mutedForeground)
                        Text("\(archivedSessions.count)")
                            .font(FachuanType.micro)
                            .foregroundStyle(FachuanColor.mutedForeground)
                            .monospacedDigit()
                        Spacer(minLength: 0)
                        Text("仅本机")
                            .font(FachuanType.micro)
                            .foregroundStyle(FachuanColor.mutedForeground)
                    }
                    .padding(.leading, 6)
                    .padding(.trailing, 6)
                    .frame(height: 28)
                }
                .buttonStyle(FachuanRowButtonStyle())
                .help("已归档会话只保存在本机，不删除原会话")
                .accessibilityLabel("已归档会话")
                .accessibilityValue("\(archivedSessions.count) 个，\(archivedExpanded ? "已展开" : "已折叠")")

                if archivedExpanded {
                    ForEach(archivedSessions) { session in
                        sessionRow(session)
                    }
                }
            }
            .padding(.top, FachuanSpacing.xs)
            .overlay(alignment: .top) {
                Divider().overlay(FachuanColor.border.opacity(0.5))
            }
        }
    }

    private func groupView(_ group: SessionGroupNode, depth: Int) -> AnyView {
        AnyView(groupContentView(group, depth: depth))
    }

    @ViewBuilder
    private func groupContentView(_ group: SessionGroupNode, depth: Int) -> some View {
        let isCollapsed = collapsed.contains(group.id)
        let isCurrentGroup = isCurrentGroupNode(group)
        let isHovered = hoveredGroupId == group.id
        let count = group.flattenedSessionCount()

        Button {
            FachuanMotion.run(reduceMotion: reduceMotion, animation: .easeInOut(duration: 0.15)) {
                if isCollapsed { collapsed.remove(group.id) } else { collapsed.insert(group.id) }
            }
        } label: {
            HStack(spacing: 6) {
                Image(systemName: "chevron.right")
                    .font(.system(size: 9, weight: .semibold))
                    // a11y-allow-nontext-alpha: 折叠箭头图标（SC 1.4.11 非文本 3:1，已过）
                    .foregroundStyle(FachuanColor.mutedForeground.opacity(0.75))
                    .rotationEffect(.degrees(isCollapsed ? 0 : 90))
                    .animation(FachuanMotion.animation(.easeInOut(duration: 0.15), reduceMotion: reduceMotion),
                               value: isCollapsed)
                    .frame(width: 10)
                Image(systemName: groupIcon(group.kind))
                    .font(.system(size: 11, weight: .medium))
                    .foregroundStyle(isCurrentGroup ? FachuanColor.foreground : FachuanColor.mutedForeground)
                    .frame(width: 14)
                Text(group.label)
                    .font(FachuanType.small.weight(isCurrentGroup ? .semibold : .medium))
                    .foregroundStyle(isCurrentGroup ? FachuanColor.foreground : FachuanColor.mutedForeground)
                    .lineLimit(1)
                Spacer(minLength: 0)
                if count > 1 {
                    Text("\(count)")
                        .font(FachuanType.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .monospacedDigit()
                }
            }
            .padding(.leading, CGFloat(depth) * 10 + 6)
            .padding(.trailing, 6)
            .frame(height: 28)
        }
        .buttonStyle(FachuanRowButtonStyle(
            isSelected: isCurrentGroup,
            isHovered: isHovered,
            isKeyboardFocused: focusedGroupId == group.id
        ))
        .overlay(alignment: .leading) {
            if isCurrentGroup {
                RoundedRectangle(cornerRadius: 1.5)
                    .fill(FachuanColor.foreground.opacity(0.35))
                    .frame(width: 2.5)
                    .padding(.vertical, 7)
                    .padding(.leading, CGFloat(depth) * 10 + 1)
            }
        }
        .onHover { hovering in
            if hovering { hoveredGroupId = group.id }
            else if hoveredGroupId == group.id { hoveredGroupId = nil }
        }
        #if os(macOS)
        .focused($focusedGroupId, equals: group.id)
        #endif
        .help(group.label)
        .accessibilityLabel(group.label)
        .accessibilityValue("\(count) 个会话，\(isCollapsed ? "已折叠" : "已展开")")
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
                let folded = SessionFilter.foldingGroup(
                    group.sessions,
                    expanded: expandedGroups.contains(group.id),
                    isSearching: isSearching,
                    limit: visibleLimit
                )
                VStack(alignment: .leading, spacing: 1) {
                    ForEach(folded.visible) { session in
                        sessionRow(session)
                    }
                    if folded.hiddenCount > 0 {
                        foldButton(
                            title: "显示更多（\(folded.hiddenCount)）",
                            help: "展开「\(group.label)」其余 \(folded.hiddenCount) 个会话",
                            accessibility: "展开「\(group.label)」其余 \(folded.hiddenCount) 个会话"
                        ) {
                            setGroupExpanded(group.id, true)
                        }
                    } else if folded.isOverflowing && !isSearching {
                        foldButton(
                            title: "收起",
                            help: "收起「\(group.label)」为最近 \(visibleLimit) 个会话",
                            accessibility: "收起「\(group.label)」"
                        ) {
                            setGroupExpanded(group.id, false)
                        }
                    }
                }
                .padding(.leading, CGFloat(depth) * 10 + 12)
                .overlay(alignment: .leading) {
                    Rectangle()
                        .fill(FachuanColor.border.opacity(0.65))
                        .frame(width: 1)
                        .padding(.leading, CGFloat(depth) * 10 + 8)
                        .padding(.vertical, 2)
                }
            }
            ForEach(group.children) { child in
                groupView(child, depth: depth + 1)
            }
        }
    }

    /// 分组底部「显示更多 / 收起」同款低干扰文字按钮。
    private func foldButton(title: String, help: String, accessibility: String,
                            action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Text(title)
                .font(FachuanType.meta)
                .foregroundStyle(FachuanColor.mutedForeground)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.leading, FachuanSpacing.sm)
                .frame(height: 24)
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .help(help)
        .accessibilityLabel(accessibility)
    }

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

    @ViewBuilder
    private func sessionRow(_ session: AgentSession) -> some View {
        let isCurrent = session.sessionId == currentSessionId
        let isHovered = hoveredSessionId == session.sessionId
        let isPinned = localState.pinnedIDs.contains(session.sessionId)
        let isArchived = localState.archivedIDs.contains(session.sessionId)
        let isUnread = !isCurrent && SessionFilter.isUnread(session, lastReadUpdatedAt: localState.lastReadUpdatedAt)
        let rowStatus = SessionFilter.rowStatus(
            for: session,
            pendingSessionIds: effectivePendingSessionIds,
            runningSessionIds: effectiveRunningSessionIds
        )
        if renamingSessionId == session.sessionId {
            renameRow(session)
        } else {
            Button {
                markRead(session)
                onSelect(session.sessionId)
            } label: {
                HStack(spacing: 6) {
                    if isUnread {
                        Circle()
                            .fill(FachuanColor.statusBlueFg)
                            .frame(width: 6, height: 6)
                            .accessibilityLabel("未读")
                    }
                    Text(displayTitle(session))
                        .font(FachuanType.small.weight(isCurrent ? .medium : .regular))
                        .foregroundStyle(
                            isCurrent
                                ? FachuanColor.foreground
                                : FachuanColor.foreground.opacity(isArchived ? 0.6 : 0.82)
                        )
                        .lineLimit(1)
                        .truncationMode(.tail)
                    if let rowStatus {
                        statusDot(rowStatus)
                    }
                    if isPinned {
                        Image(systemName: "pin.fill")
                            .font(.system(size: 9, weight: .medium))
                            .foregroundStyle(FachuanColor.mutedForeground)
                            .fixedSize()
                            .accessibilityLabel("已置顶")
                    }
                    Spacer(minLength: 4)
                    // 进行中/待处理已由状态点承载，徽标只保留终态（已完成/失败/已取消）。
                    if rowStatus == nil, let badge = TaskBadge.badge(for: session.taskState) {
                        taskBadge(badge).fixedSize()
                    }
                    Text(fachuanShortDate(session.updatedAt))
                        .font(FachuanType.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .monospacedDigit()
                        .lineLimit(1)
                        .fixedSize()
                        // 悬停时保留占位避免标题重排，末端由「…」菜单覆盖。
                        .opacity(isHovered ? 0 : 1)
                }
                .padding(.leading, FachuanSpacing.sm)
                .padding(.trailing, 6)
                .frame(height: 28)
                .contentShape(Rectangle())
                .accessibilityElement(children: .combine)
                .accessibilityLabel(Text(rowAccessibilityLabel(
                    session,
                    status: rowStatus,
                    isUnread: isUnread,
                    isPinned: isPinned
                )))
            }
            .buttonStyle(FachuanRowButtonStyle(
                isSelected: isCurrent,
                isHovered: isHovered,
                isKeyboardFocused: focusedRowId == session.sessionId
            ))
            .disabled(renamingSessionId != nil)
            #if os(macOS)
            .focused($focusedRowId, equals: session.sessionId)
            #endif
            .overlay(alignment: .trailing) {
                if isHovered {
                    Menu {
                        Button {
                            updateLocalState { $0 = SessionFilter.togglingPinned(session.sessionId, in: $0) }
                        } label: {
                            Label(isPinned ? "取消置顶" : "置顶（仅本机）", systemImage: isPinned ? "pin.slash" : "pin")
                                .labelStyle(.titleAndIcon)
                        }
                        Button {
                            updateLocalState { $0 = SessionFilter.togglingArchived(session.sessionId, in: $0) }
                        } label: {
                            Label(isArchived ? "取消归档" : "归档（仅本机）",
                                  systemImage: isArchived ? "tray.and.arrow.up" : "archivebox")
                                .labelStyle(.titleAndIcon)
                        }
                        if onRename != nil {
                            Button {
                                startRename(session)
                            } label: {
                                Label("重命名", systemImage: "pencil")
                            }
                        }
                        Button(role: .destructive) {
                            deletingSession = session
                        } label: {
                            Label("删除", systemImage: "trash")
                        }
                    } label: {
                        Image(systemName: "ellipsis")
                            .font(.system(size: 11, weight: .semibold))
                            .foregroundStyle(FachuanColor.mutedForeground)
                            .frame(width: 24, height: 24)
                            .contentShape(Rectangle())
                    }
                    .menuStyle(.borderlessButton)
                    .menuIndicator(.hidden)
                    .fixedSize()
                    .padding(.trailing, 2)
                    .accessibilityLabel("「\(displayTitle(session))」的更多操作")
                    .help("更多操作：置顶、归档、重命名、删除")
                }
            }
            .onHover { hovering in
                if hovering { hoveredSessionId = session.sessionId }
                else if hoveredSessionId == session.sessionId { hoveredSessionId = nil }
            }
            .help(displayTitle(session))
            .accessibilityAddTraits(isCurrent ? .isSelected : [])
            .contextMenu {
                Button {
                    updateLocalState { $0 = SessionFilter.togglingPinned(session.sessionId, in: $0) }
                } label: {
                    Label(isPinned ? "取消置顶" : "置顶（仅本机）", systemImage: isPinned ? "pin.slash" : "pin")
                        .labelStyle(.titleAndIcon)
                }
                Button {
                    updateLocalState { $0 = SessionFilter.togglingArchived(session.sessionId, in: $0) }
                } label: {
                    Label(isArchived ? "取消归档" : "归档（仅本机）",
                          systemImage: isArchived ? "tray.and.arrow.up" : "archivebox")
                        .labelStyle(.titleAndIcon)
                }
                Divider()
                if onRename != nil {
                    Button {
                        startRename(session)
                    } label: {
                        Label("重命名", systemImage: "pencil")
                    }
                }
                Button(role: .destructive) {
                    deletingSession = session
                } label: {
                    Label("删除", systemImage: "trash")
                }
            }
            #if os(iOS)
            .swipeActions(edge: .trailing, allowsFullSwipe: false) {
                Button(role: .destructive) {
                    deletingSession = session
                } label: {
                    Label("删除", systemImage: "trash")
                }
            }
            #endif
        }
    }

    private func renameRow(_ session: AgentSession) -> some View {
        TextField("会话名称", text: $renameDraft)
            .textFieldStyle(.plain)
            .font(FachuanType.small)
            .foregroundStyle(FachuanColor.foreground)
            .focused($renameFocused, equals: session.sessionId)
            .padding(.horizontal, 7)
            .frame(height: 28)
            .background(FachuanColor.card, in: RoundedRectangle(cornerRadius: FachuanRadius.ctl))
            .overlay(
                RoundedRectangle(cornerRadius: FachuanRadius.ctl)
                    .stroke(FachuanColor.primary.opacity(0.45), lineWidth: 1)
            )
            .onAppear {
                renameDraft = displayTitle(session)
                renameFocused = session.sessionId
            }
            .onSubmit { commitRename(session) }
            #if os(macOS)
            .onExitCommand { renamingSessionId = nil }
            #endif
            .onChange(of: renameFocused) { _, focused in
                if focused != session.sessionId, renamingSessionId == session.sessionId {
                    commitRename(session)
                }
            }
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

    @ViewBuilder
    private func statusDot(_ status: SessionRowStatus) -> some View {
        Circle()
            .fill(status == .running ? FachuanColor.statusBlueFg : FachuanColor.statusYellowFg)
            .frame(width: 6, height: 6)
            .fixedSize()
            .accessibilityLabel(status.label)
    }

    private func rowAccessibilityLabel(
        _ session: AgentSession,
        status: SessionRowStatus?,
        isUnread: Bool,
        isPinned: Bool
    ) -> String {
        var parts = [displayTitle(session)]
        if let status {
            parts.append(status.label)
        } else if let badge = TaskBadge.badge(for: session.taskState) {
            // 与行内可见态一致：进行中/待处理由状态点承载，终态徽标（已完成/失败/已取消）必须进整行朗读。
            parts.append(badge.label)
        }
        if isUnread { parts.append("未读") }
        if isPinned { parts.append("已置顶") }
        return parts.joined(separator: "，")
    }

    private func taskBadge(_ badge: TaskBadge.Badge) -> some View {
        let fg: Color
        let bg: Color
        switch badge.tone {
        case "yellow": fg = FachuanColor.statusYellowFg; bg = FachuanColor.statusYellowBg
        case "blue": fg = FachuanColor.statusBlueFg; bg = FachuanColor.statusBlueBg
        case "green": fg = FachuanColor.statusGreenFg; bg = FachuanColor.statusGreenBg
        case "red": fg = FachuanColor.statusRedFg; bg = FachuanColor.statusRedBg
        default: fg = FachuanColor.mutedForeground; bg = FachuanColor.muted
        }
        return Text(badge.label)
            .font(FachuanType.micro)
            .foregroundStyle(fg)
            .padding(.horizontal, 4)
            .padding(.vertical, 1)
            .background(bg, in: RoundedRectangle(cornerRadius: FachuanRadius.tag))
    }

    @ViewBuilder
    private var footer: some View {
        if let onLogout {
            Divider().overlay(FachuanColor.border.opacity(0.7))
            HStack(spacing: FachuanSpacing.sm) {
                FachuanAvatar(name: userName, size: 22)
                Text(userName?.isEmpty == false ? (userName ?? "") : "已登录")
                    .font(FachuanType.small.weight(.medium))
                    .foregroundStyle(FachuanColor.foreground)
                    .lineLimit(1)
                Spacer(minLength: 0)
                if let usageSummary {
                    Button {
                        showUsagePopover.toggle()
                    } label: {
                        Image(systemName: usageSummary.budgetWarn ? "chart.bar.fill" : "chart.bar")
                            .font(FachuanType.meta)
                            .foregroundStyle(usageSummary.budgetWarn ? FachuanColor.statusYellowFg : FachuanColor.mutedForeground)
                    }
                    .buttonStyle(.plain)
                    .help("查看近 30 天用量")
                    .popover(isPresented: $showUsagePopover) {
                        BotUsageCard(usage: usageSummary, days: 30)
                    }
                }
                if let onOpenSettings {
                    Button(action: onOpenSettings) {
                        Image(systemName: "gearshape")
                            .font(FachuanType.meta)
                            .foregroundStyle(FachuanColor.mutedForeground)
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel("设置")
                    .help("设置")
                }
                Button("退出", action: onLogout)
                    .font(FachuanType.meta)
                    .buttonStyle(.plain)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .help("退出登录")
            }
            .padding(.horizontal, FachuanSpacing.sm + 2)
            .frame(height: 42)
        }
    }

    private func displayTitle(_ session: AgentSession) -> String {
        let trimmed = session.title.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? "新会话" : trimmed
    }
}

/// 归属选择器的弹性尺寸：列表随可见行数伸缩，长列表封顶滚动，矮窗口/小屏再按可用高度压低。
/// `rowHeight` 与 `scopeRow` 的显式行高共用，避免度量与布局各改一个数后错位。
private enum ScopePickerMetrics {
    static let width: CGFloat = 340
    static let rowHeight: CGFloat = 30
    static let sectionHeight: CGFloat = 30   // sectionTitle 实际约 28pt，向上取整防裁切
    static let itemSpacing: CGFloat = 1
    static let bottomPadding: CGFloat = FachuanSpacing.lg
    static let chromeHeight: CGFloat = 92    // 标题栏 45 + Divider 1 + 搜索区 44 + 2 余量
    static let preferredMaxHeight: CGFloat = 420
    static let minimumListHeight: CGFloat = 60
    static let verticalMargin: CGFloat = 140 // chip 距窗口顶 ~70 + 箭头/窗口边距
    /// W32-05 空匹配提示（三行文案 + 清空按钮 + 上下 padding）的估算高度；合并进视口，避免被裁切在 46pt 里。
    static let emptyHintHeight: CGFloat = 96

    /// `rowCount` 由调用方把 `scopeEmptyHint` 也计入 1 行（见 `ScopePickerSheet.rowCount`）；
    /// 这里把该行从 30pt 行高补足到 `emptyHintHeight`（96pt），并参与 itemSpacing 计算。
    static func listContentHeight(rowCount: Int, sectionCount: Int, hasEmptyHint: Bool = false) -> CGFloat {
        let totalSlots = rowCount + sectionCount
        let spacing = CGFloat(max(totalSlots - 1, 0)) * itemSpacing
        let hintExtra = hasEmptyHint ? max(emptyHintHeight - rowHeight, 0) : 0
        return CGFloat(rowCount) * rowHeight
            + CGFloat(sectionCount) * sectionHeight
            + hintExtra
            + spacing
            + bottomPadding
    }

    /// `availableHeight` 是宿主窗口内容高与屏幕可见高里的较矮者；nil 时只用 420pt 上限。
    static func listViewportHeight(
        rowCount: Int,
        sectionCount: Int,
        hasEmptyHint: Bool = false,
        availableHeight: CGFloat?
    ) -> CGFloat {
        let natural = listContentHeight(
            rowCount: rowCount,
            sectionCount: sectionCount,
            hasEmptyHint: hasEmptyHint
        )
        let maxTotal: CGFloat
        if let availableHeight {
            maxTotal = min(preferredMaxHeight, max(chromeHeight + minimumListHeight, availableHeight - verticalMargin))
        } else {
            maxTotal = preferredMaxHeight
        }
        let maxList = max(minimumListHeight, maxTotal - chromeHeight)
        return min(natural, maxList)
    }
}

/// 新建会话归属选择：通用 / 项目（合同）/ 子项目（案件，按所属项目分组展示）。
/// macOS 以 popover 从归属 chip 弹出，iOS 用 sheet。
struct ScopePickerSheet: View {
    let projectOptions: [ScopeOption]
    let caseOptions: [ScopeOption]
    let selected: SessionScope
    let onPick: (SessionScope) -> Void
    var onCancel: (() -> Void)?
    /// 宿主窗口/屏幕可用高度（macOS 在点击 chip 时采样）；nil 表示不按屏幕夹紧。
    var availableHeight: CGFloat? = nil

    @State private var search = ""
    @Environment(\.dismiss) private var dismiss

    private var trimmedSearch: String {
        search.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    private var filteredProjects: [ScopeOption] {
        guard !trimmedSearch.isEmpty else { return projectOptions }
        return projectOptions.filter { $0.name.localizedCaseInsensitiveContains(trimmedSearch) }
    }

    private var filteredCases: [ScopeOption] {
        guard !trimmedSearch.isEmpty else { return caseOptions }
        return caseOptions.filter { $0.name.localizedCaseInsensitiveContains(trimmedSearch) }
    }

    /// 搜索词非空但项目、子项目都无匹配：给出明确空态（保留「通用对话」入口）。
    private var hasNoScopeMatches: Bool {
        !trimmedSearch.isEmpty && filteredProjects.isEmpty && filteredCases.isEmpty
    }

    /// 与列表实际渲染的行一一对应：「通用对话」固定 1 行 + 可解析 id 的项目/案件行，
    /// 外加 W32-05 无匹配空态 `scopeEmptyHint`（计入 1 行，实际高度由 `emptyHintHeight` 补足）。
    private var rowCount: Int {
        let projects = filteredProjects.filter { $0.contractId != nil }.count
        let cases = filteredCases.filter { Int($0.id.split(separator: ":").last ?? "") != nil }.count
        return 1 + projects + cases + (hasNoScopeMatches ? 1 : 0)
    }

    private var sectionCount: Int {
        (filteredProjects.isEmpty ? 0 : 1) + (filteredCases.isEmpty ? 0 : 1)
    }

    private var listViewportHeight: CGFloat {
        ScopePickerMetrics.listViewportHeight(
            rowCount: rowCount,
            sectionCount: sectionCount,
            hasEmptyHint: hasNoScopeMatches,
            availableHeight: availableHeight
        )
    }

    #if os(iOS)
    private var sheetHeight: CGFloat {
        ScopePickerMetrics.chromeHeight + listViewportHeight
    }
    #endif

    var body: some View {
        VStack(spacing: 0) {
            HStack {
                Text("新会话归属")
                    .font(FachuanType.title)
                    .foregroundStyle(FachuanColor.foreground)
                Spacer()
                Button("取消") {
                    if let onCancel { onCancel() } else { dismiss() }
                }
                .buttonStyle(.plain)
                .font(FachuanType.small)
                .foregroundStyle(FachuanColor.mutedForeground)
            }
            .padding(FachuanSpacing.md)
            Divider().overlay(FachuanColor.border)
            HStack(spacing: 5) {
                Image(systemName: "magnifyingglass")
                    .font(.system(size: 11, weight: .medium))
                    .foregroundStyle(FachuanColor.mutedForeground)
                TextField("搜索项目 / 子项目", text: $search)
                    .textFieldStyle(.plain)
                    .font(FachuanType.small)
                if !search.isEmpty {
                    Button {
                        search = ""
                    } label: {
                        Image(systemName: "xmark.circle.fill")
                            .font(FachuanType.meta)
                            .foregroundStyle(FachuanColor.mutedForeground)
                            .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel("清空归属搜索")
                }
            }
            .padding(.horizontal, FachuanSpacing.sm)
            .frame(height: 28)
            .background(FachuanColor.sidebarHover, in: RoundedRectangle(cornerRadius: FachuanRadius.ctl))
            .padding(.horizontal, FachuanSpacing.md)
            .padding(.vertical, FachuanSpacing.sm)
            ScrollView {
                LazyVStack(alignment: .leading, spacing: ScopePickerMetrics.itemSpacing) {
                    scopeRow(SessionScope.chat, icon: "bubble.left", subtitle: "通用对话", detail: "不绑定任何项目")
                    if hasNoScopeMatches {
                        scopeEmptyHint
                    }
                    if !filteredProjects.isEmpty {
                        sectionTitle("项目（合同）")
                        ForEach(filteredProjects) { option in
                            if let id = option.contractId {
                                scopeRow(
                                    SessionScope(kind: .contract, refId: id, title: option.name),
                                    icon: "folder",
                                    subtitle: option.name,
                                    detail: "合同 #\(id)"
                                )
                            }
                        }
                    }
                    if !filteredCases.isEmpty {
                        sectionTitle("子项目（案件）")
                        ForEach(filteredCases) { option in
                            if let id = Int(option.id.split(separator: ":").last ?? "") {
                                scopeRow(
                                    SessionScope(kind: .caseGroup, refId: id, title: option.name),
                                    icon: "folder.fill",
                                    subtitle: option.name,
                                    detail: "案件 #\(id)"
                                )
                            }
                        }
                    }
                }
                .padding(.horizontal, FachuanSpacing.sm)
                .padding(.bottom, ScopePickerMetrics.bottomPadding)
            }
            .frame(height: listViewportHeight)
        }
        .frame(width: ScopePickerMetrics.width)
        .background(FachuanColor.background)
        #if os(iOS)
        .presentationDetents([.height(sheetHeight)])
        #endif
    }

    /// 空匹配提示：回显搜索词 + 一条可执行出路（清空搜索），不是只有一行灰字。
    private var scopeEmptyHint: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text("没有匹配的项目或子项目")
                .font(FachuanType.small.weight(.medium))
                .foregroundStyle(FachuanColor.foreground)
            Text("没有找到「\(trimmedSearch)」；试试更短的关键词，或清空搜索查看全部。")
                .font(FachuanType.micro)
                .foregroundStyle(FachuanColor.mutedForeground)
                .fixedSize(horizontal: false, vertical: true)
            Button("清空搜索") {
                search = ""
            }
            .buttonStyle(.plain)
            .font(FachuanType.meta.weight(.medium))
            .foregroundStyle(FachuanColor.primary)
            .padding(.top, 2)
            .help("清空归属搜索并显示全部项目 / 子项目")
            .accessibilityLabel("清空归属搜索")
        }
        .padding(.horizontal, FachuanSpacing.sm)
        .padding(.vertical, FachuanSpacing.sm)
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private func sectionTitle(_ text: String) -> some View {
        Text(text)
            .font(FachuanType.micro.weight(.medium))
            .foregroundStyle(FachuanColor.mutedForeground)
            .padding(.horizontal, FachuanSpacing.sm)
            .padding(.top, FachuanSpacing.md)
            .padding(.bottom, FachuanSpacing.xs)
    }

    private func scopeRow(_ scope: SessionScope, icon: String, subtitle: String, detail: String) -> some View {
        let isCurrent = selected.kind == scope.kind && selected.refId == scope.refId
        return Button {
            onPick(scope)
            dismiss()
        } label: {
            HStack(spacing: FachuanSpacing.sm) {
                Image(systemName: icon)
                    .font(FachuanType.small)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .frame(width: 18)
                Text(subtitle)
                    .font(FachuanType.small)
                    .foregroundStyle(FachuanColor.foreground)
                    .lineLimit(1)
                Text(detail)
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .lineLimit(1)
                Spacer(minLength: 0)
                if isCurrent {
                    Image(systemName: "checkmark")
                        .font(FachuanType.meta.weight(.semibold))
                        .foregroundStyle(FachuanColor.primary)
                }
            }
            .padding(.horizontal, FachuanSpacing.sm)
            .padding(.vertical, 7)
            .frame(height: ScopePickerMetrics.rowHeight)
            .background(
                isCurrent ? FachuanColor.muted : Color.clear,
                in: RoundedRectangle(cornerRadius: FachuanRadius.ctl)
            )
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
    }
}

/// 当前窗口的命令面板（⌘K）：中文分词过滤、上下键移动、回车选中、Esc 返回原焦点。
/// 结果分组：最近会话 / 案件与合同 / 待处理 / 动作；动作只做新建/导航，不直接审批、删除或写回。
struct SessionCommandPaletteView: View {
    let sessions: [AgentSession]
    let scopeOptions: [ScopeOption]
    let selectedScope: SessionScope
    let pendingSessionIds: Set<String>
    let runningSessionIds: Set<String>
    let archivedIDs: Set<String>
    let includeOpenMaterials: Bool
    let onPickSession: (String) -> Void
    let onPickScope: (ScopeOption) -> Void
    let onAction: (SessionCommandAction) -> Void

    @Environment(\.dismiss) private var dismiss
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var query = ""
    @State private var selectedIndex = 0
    @FocusState private var searchFocused: Bool

    private var sections: [SessionCommandSection] {
        SessionFilter.commandSections(
            sessions: sessions,
            scopeOptions: scopeOptions,
            selectedScope: selectedScope,
            pendingSessionIds: pendingSessionIds,
            runningSessionIds: runningSessionIds,
            archivedIDs: archivedIDs,
            query: query,
            includeOpenMaterials: includeOpenMaterials
        )
    }

    private var items: [SessionCommandItem] { sections.flatMap(\.items) }

    private var paletteQueryTrimmed: String {
        query.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    private var highlightedIndex: Int {
        guard !items.isEmpty else { return -1 }
        return min(max(selectedIndex, 0), items.count - 1)
    }

    var body: some View {
        VStack(spacing: 0) {
            paletteSearchField
            Divider().overlay(FachuanColor.border)
            if items.isEmpty {
                VStack(spacing: 6) {
                    Spacer()
                    Text("没有匹配的会话、案件或动作")
                        .font(FachuanType.meta.weight(.medium))
                        .foregroundStyle(FachuanColor.foreground.opacity(0.85))
                        .multilineTextAlignment(.center)
                    if paletteQueryTrimmed.isEmpty {
                        Text("试试案件名、会话标题或动作；按 Esc 返回")
                            .font(FachuanType.micro)
                            .foregroundStyle(FachuanColor.mutedForeground)
                            .multilineTextAlignment(.center)
                    } else {
                        Text("没有找到「\(paletteQueryTrimmed)」；试试案件名、会话标题或动作，按 Esc 返回")
                            .font(FachuanType.micro)
                            .foregroundStyle(FachuanColor.mutedForeground)
                            .multilineTextAlignment(.center)
                            .fixedSize(horizontal: false, vertical: true)
                        Button("清空搜索") {
                            query = ""
                            searchFocused = true
                        }
                        .buttonStyle(.plain)
                        .font(FachuanType.meta.weight(.medium))
                        .foregroundStyle(FachuanColor.primary)
                        .padding(.top, 2)
                        .help("清空命令搜索（Esc 关闭面板）")
                        .accessibilityLabel("清空命令搜索")
                    }
                    Spacer()
                }
                .padding(.horizontal, FachuanSpacing.lg)
                .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else {
                ScrollViewReader { proxy in
                    ScrollView {
                        LazyVStack(alignment: .leading, spacing: 1) {
                            ForEach(sections) { section in
                                sectionHeader(section.group.title)
                                ForEach(Array(section.items.enumerated()), id: \.element.id) { offset, item in
                                    let index = indexOffset(of: section) + offset
                                    paletteRow(item, index: index)
                                        .id(item.id)
                                }
                            }
                        }
                        .padding(.horizontal, FachuanSpacing.sm)
                        .padding(.vertical, FachuanSpacing.xs)
                    }
                    .onChange(of: highlightedIndex) { _, index in
                        guard index >= 0, index < items.count else { return }
                        FachuanMotion.run(reduceMotion: reduceMotion, animation: .easeInOut(duration: 0.1)) {
                            proxy.scrollTo(items[index].id, anchor: .center)
                        }
                    }
                }
            }
            Divider().overlay(FachuanColor.border)
            paletteFooter
        }
        .frame(minWidth: 320, idealWidth: 540, maxWidth: 580,
               minHeight: 340, idealHeight: 420, maxHeight: 480)
        .background(FachuanColor.background)
        .onAppear { searchFocused = true }
        .onChange(of: query) { _, _ in selectedIndex = 0 }
    }

    private var paletteSearchField: some View {
        HStack(spacing: 6) {
            Image(systemName: "magnifyingglass")
                .font(.system(size: 12, weight: .medium))
                .foregroundStyle(FachuanColor.mutedForeground)
            TextField("搜索会话、案件、合同或动作", text: $query)
                .textFieldStyle(.plain)
                .font(FachuanType.body)
                .foregroundStyle(FachuanColor.foreground)
                .focused($searchFocused)
                .onKeyPress { keyPress in
                    handleKeyPress(keyPress)
                }
            if !query.isEmpty {
                Button {
                    query = ""
                } label: {
                    Image(systemName: "xmark.circle.fill")
                        .font(FachuanType.meta)
                        .foregroundStyle(FachuanColor.mutedForeground)
                }
                .buttonStyle(.plain)
                .accessibilityLabel("清空命令搜索")
            }
        }
        .padding(.horizontal, FachuanSpacing.md)
        .frame(height: 44)
    }

    private var paletteFooter: some View {
        HStack(spacing: FachuanSpacing.sm) {
            Text("↑↓ 选择")
            Text("↵ 打开")
            Text("Esc 返回")
            Spacer(minLength: 0)
            Text("不直接执行审批 / 删除 / 写回")
                .foregroundStyle(FachuanColor.mutedForeground)
        }
        .font(FachuanType.micro)
        .foregroundStyle(FachuanColor.mutedForeground)
        .padding(.horizontal, FachuanSpacing.md)
        .frame(height: 30)
    }

    private func sectionHeader(_ title: String) -> some View {
        Text(title)
            .font(FachuanType.micro.weight(.medium))
            .foregroundStyle(FachuanColor.mutedForeground)
            .padding(.horizontal, FachuanSpacing.sm)
            .padding(.top, FachuanSpacing.sm)
            .padding(.bottom, 3)
    }

    private func paletteRow(_ item: SessionCommandItem, index: Int) -> some View {
        let selected = index == highlightedIndex
        return Button {
            activate(item)
        } label: {
            HStack(spacing: FachuanSpacing.sm) {
                Image(systemName: item.systemImage)
                    .font(.system(size: 11, weight: .medium))
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .frame(width: 18)
                VStack(alignment: .leading, spacing: 1) {
                    Text(item.title)
                        .font(FachuanType.small.weight(selected ? .semibold : .regular))
                        .foregroundStyle(FachuanColor.foreground)
                        .lineLimit(1)
                    if !item.subtitle.isEmpty {
                        Text(item.subtitle)
                            .font(FachuanType.micro)
                            .foregroundStyle(FachuanColor.mutedForeground)
                            .lineLimit(1)
                    }
                }
                Spacer(minLength: 0)
                if selected {
                    Image(systemName: "return")
                        .font(.system(size: 10, weight: .medium))
                        .foregroundStyle(FachuanColor.mutedForeground)
                }
            }
            .padding(.horizontal, FachuanSpacing.sm)
            .padding(.vertical, 6)
        }
        .buttonStyle(FachuanRowButtonStyle(isSelected: selected))
        .onHover { hovering in
            if hovering { selectedIndex = index }
        }
        .accessibilityLabel("\(item.title)，\(item.subtitle)")
        .accessibilityAddTraits(selected ? .isSelected : [])
    }

    private func indexOffset(of section: SessionCommandSection) -> Int {
        sections.prefix { $0.id != section.id }.reduce(0) { $0 + $1.items.count }
    }

    private func handleKeyPress(_ keyPress: KeyPress) -> KeyPress.Result {
        switch keyPress.key {
        case .upArrow:
            moveSelection(-1)
            return .handled
        case .downArrow:
            moveSelection(1)
            return .handled
        case .return:
            guard keyPress.modifiers.isEmpty, highlightedIndex >= 0, highlightedIndex < items.count else {
                return .ignored
            }
            activate(items[highlightedIndex])
            return .handled
        case .escape:
            dismiss()
            return .handled
        default:
            return .ignored
        }
    }

    private func moveSelection(_ delta: Int) {
        guard !items.isEmpty else { return }
        let current = highlightedIndex
        selectedIndex = min(max(current + delta, 0), items.count - 1)
    }

    private func activate(_ item: SessionCommandItem) {
        dismiss()
        switch item.target {
        case .session(let sessionId):
            onPickSession(sessionId)
        case .scope(let option):
            onPickScope(option)
        case .action(let action):
            onAction(action)
        }
    }
}
