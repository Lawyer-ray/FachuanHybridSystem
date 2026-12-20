// 会话侧边栏：对齐 Codex / Claude 的紧凑列表——单行会话、悬停「…」菜单、
// 顶部「新对话」+ 归属切换、分组「显示更多」、底部账号行。
import SwiftUI
import FachuanKit

private extension Notification.Name {
    /// 与 App 层 `Notification.Name.fachuanFocusSearch` 同名字符串（跨模块按字符串汇合）。
    static let fachuanSidebarFocusSearch = Notification.Name("fachuanFocusSearch")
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

    @State private var collapsed: Set<String> = []
    @State private var expandedGroups: Set<String> = []
    @State private var showScopePicker = false
    @State private var query = ""
    @State private var renamingSessionId: String?
    @State private var renameDraft = ""
    @State private var deletingSession: AgentSession?
    @State private var hoveredGroupId: String?
    @State private var hoveredSessionId: String?
    @FocusState private var searchFocused: Bool
    @FocusState private var renameFocused: String?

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
        onSelectScope: @escaping (SessionScope) -> Void = { _ in }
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
    }

    private var tree: [SessionGroupNode] {
        let base = SessionTreeBuilder.build(sessions: sessions, scopeOptions: scopeOptions)
        return SessionTreeBuilder.filter(base, query: query)
    }

    private var projectOptions: [ScopeOption] {
        scopeOptions.filter { $0.kind == "contract" }
    }

    private var caseOptions: [ScopeOption] {
        scopeOptions.filter { $0.kind == "case" }
    }

    private var isSearching: Bool {
        !query.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }

    public var body: some View {
        VStack(spacing: 0) {
            header
            newChatRow
            searchField
            Divider().overlay(FachuanColor.border.opacity(0.7))
            if sessions.isEmpty || tree.isEmpty {
                emptyState
            } else {
                sessionList
            }
            footer
        }
        .background(FachuanColor.sidebar)
        .onReceive(NotificationCenter.default.publisher(for: .fachuanSidebarFocusSearch)) { _ in
            searchFocused = true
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
        #if os(iOS)
        .sheet(isPresented: $showScopePicker) { scopePickerSheet }
        #endif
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
            onCancel: { showScopePicker = false }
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
                Text("⌘K")
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.mutedForeground.opacity(0.65))
                #endif
            } else {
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
        }
        .padding(.horizontal, FachuanSpacing.sm)
        .frame(height: 28)
        .background(FachuanColor.sidebarHover, in: RoundedRectangle(cornerRadius: FachuanRadius.ctl))
        .padding(.horizontal, FachuanSpacing.sm)
        .padding(.bottom, FachuanSpacing.sm)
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
            Image(systemName: "bubble.left.and.bubble.right")
                .font(.system(size: 18, weight: .regular))
                .foregroundStyle(FachuanColor.mutedForeground.opacity(0.7))
            Text(query.isEmpty ? "暂无会话" : "无匹配会话")
                .font(FachuanType.meta)
                .foregroundStyle(FachuanColor.mutedForeground)
            Spacer()
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    private var sessionList: some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 1) {
                ForEach(tree) { group in
                    groupView(group, depth: 0)
                }
            }
            .padding(.horizontal, 6)
            .padding(.vertical, 6)
        }
        .scrollIndicators(.hidden)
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

        HStack(spacing: 6) {
            Image(systemName: "chevron.right")
                .font(.system(size: 9, weight: .semibold))
                .foregroundStyle(FachuanColor.mutedForeground.opacity(0.75))
                .rotationEffect(.degrees(isCollapsed ? 0 : 90))
                .animation(.easeInOut(duration: 0.15), value: isCollapsed)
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
                    .foregroundStyle(FachuanColor.mutedForeground.opacity(0.85))
                    .monospacedDigit()
            }
        }
        .padding(.leading, CGFloat(depth) * 10 + 6)
        .padding(.trailing, 6)
        .frame(height: 28)
        .background(
            isCurrentGroup
                ? FachuanColor.sidebarHover
                : (isHovered ? FachuanColor.sidebarHover.opacity(0.6) : Color.clear),
            in: RoundedRectangle(cornerRadius: FachuanRadius.ctl)
        )
        .overlay(alignment: .leading) {
            if isCurrentGroup {
                RoundedRectangle(cornerRadius: 1.5)
                    .fill(FachuanColor.foreground.opacity(0.35))
                    .frame(width: 2.5)
                    .padding(.vertical, 7)
                    .padding(.leading, CGFloat(depth) * 10 + 1)
            }
        }
        .contentShape(Rectangle())
        .onTapGesture {
            withAnimation(.easeInOut(duration: 0.15)) {
                if isCollapsed { collapsed.remove(group.id) } else { collapsed.insert(group.id) }
            }
        }
        .onHover { hovering in
            if hovering { hoveredGroupId = group.id }
            else if hoveredGroupId == group.id { hoveredGroupId = nil }
        }
        .help(group.label)
        .contextMenu {
            if group.kind == .contract, let refId = group.refId {
                Button {
                    onNewSession(SessionScope(kind: .contract, refId: refId, title: group.label))
                } label: {
                    Label("在此项目新建会话", systemImage: "plus.bubble")
                }
            }
            if group.kind == .caseGroup, let refId = group.refId {
                Button {
                    onNewSession(SessionScope(kind: .caseGroup, refId: refId, title: group.label))
                } label: {
                    Label("在此子项目新建会话", systemImage: "plus.bubble")
                }
            }
        }

        if !isCollapsed {
            if !group.sessions.isEmpty {
                let expanded = expandedGroups.contains(group.id) || isSearching
                let visible = expanded ? group.sessions : Array(group.sessions.prefix(visibleLimit))
                let hidden = group.sessions.count - visible.count
                VStack(alignment: .leading, spacing: 1) {
                    ForEach(visible) { session in
                        sessionRow(session)
                    }
                    if hidden > 0 {
                        Button {
                            expandedGroups.insert(group.id)
                        } label: {
                            Text("显示更多（\(hidden)）")
                                .font(FachuanType.meta)
                                .foregroundStyle(FachuanColor.mutedForeground)
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .padding(.leading, FachuanSpacing.sm)
                                .frame(height: 24)
                                .contentShape(Rectangle())
                        }
                        .buttonStyle(.plain)
                        .help("展开「\(group.label)」其余 \(hidden) 个会话")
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
        if renamingSessionId == session.sessionId {
            renameRow(session)
        } else {
            Button { onSelect(session.sessionId) } label: {
                HStack(spacing: 6) {
                    Text(displayTitle(session))
                        .font(FachuanType.small.weight(isCurrent ? .medium : .regular))
                        .foregroundStyle(isCurrent ? FachuanColor.foreground : FachuanColor.foreground.opacity(0.82))
                        .lineLimit(1)
                        .truncationMode(.tail)
                    Spacer(minLength: 4)
                    if let badge = TaskBadge.badge(for: session.taskState) {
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
                .background(
                    isCurrent
                        ? FachuanColor.sidebarActive
                        : (isHovered ? FachuanColor.sidebarHover.opacity(0.7) : Color.clear),
                    in: RoundedRectangle(cornerRadius: FachuanRadius.ctl)
                )
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .disabled(renamingSessionId != nil)
            .overlay(alignment: .trailing) {
                if isHovered {
                    Menu {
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
                }
            }
            .onHover { hovering in
                if hovering { hoveredSessionId = session.sessionId }
                else if hoveredSessionId == session.sessionId { hoveredSessionId = nil }
            }
            .help(displayTitle(session))
            .accessibilityAddTraits(isCurrent ? .isSelected : [])
            .contextMenu {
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

/// 新建会话归属选择：通用 / 项目（合同）/ 子项目（案件，按所属项目分组展示）。
/// macOS 以 popover 从归属 chip 弹出，iOS 用 sheet。
struct ScopePickerSheet: View {
    let projectOptions: [ScopeOption]
    let caseOptions: [ScopeOption]
    let selected: SessionScope
    let onPick: (SessionScope) -> Void
    var onCancel: (() -> Void)?

    @State private var search = ""
    @Environment(\.dismiss) private var dismiss

    private var filteredProjects: [ScopeOption] {
        guard !search.isEmpty else { return projectOptions }
        return projectOptions.filter { $0.name.localizedCaseInsensitiveContains(search) }
    }

    private var filteredCases: [ScopeOption] {
        guard !search.isEmpty else { return caseOptions }
        return caseOptions.filter { $0.name.localizedCaseInsensitiveContains(search) }
    }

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
            }
            .padding(.horizontal, FachuanSpacing.sm)
            .frame(height: 28)
            .background(FachuanColor.sidebarHover, in: RoundedRectangle(cornerRadius: FachuanRadius.ctl))
            .padding(.horizontal, FachuanSpacing.md)
            .padding(.vertical, FachuanSpacing.sm)
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 1) {
                    scopeRow(SessionScope.chat, icon: "bubble.left", subtitle: "通用对话", detail: "不绑定任何项目")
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
                .padding(.bottom, FachuanSpacing.lg)
            }
        }
        .frame(minWidth: 340, idealWidth: 340, maxWidth: 340,
               minHeight: 420, idealHeight: 420, maxHeight: 420)
        .background(FachuanColor.background)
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
            .background(
                isCurrent ? FachuanColor.muted : Color.clear,
                in: RoundedRectangle(cornerRadius: FachuanRadius.ctl)
            )
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
    }
}
