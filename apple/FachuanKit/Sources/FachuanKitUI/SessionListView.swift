// 会话侧边栏：通用对话 + 项目（合同）→ 子项目（案件）分组树 + 新建（选归属）。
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

    @State private var collapsed: Set<String> = []
    @State private var showScopePicker = false
    @State private var query = ""
    @State private var renamingSessionId: String?
    @State private var renameDraft = ""
    @State private var deletingSession: AgentSession?
    @FocusState private var renameFocused: String?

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

    public var body: some View {
        VStack(spacing: 0) {
            header
            scopeBar
            searchField
            Divider().overlay(FachuanColor.border)
            if sessions.isEmpty || tree.isEmpty {
                emptyState
            } else {
                sessionList
            }
            footer
        }
        .background(FachuanColor.card)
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
        .sheet(isPresented: $showScopePicker) {
            ScopePickerSheet(
                projectOptions: projectOptions,
                caseOptions: caseOptions,
                selected: selectedScope,
                onPick: { scope in
                    showScopePicker = false
                    onSelectScope(scope)
                }
            )
        }
    }

    // MARK: Header

    private var header: some View {
        HStack(spacing: FachuanSpacing.sm) {
            FachuanOrb(size: 20)
            Text("法穿 Bot")
                .font(FachuanType.lead.weight(.semibold))
                .foregroundStyle(FachuanColor.foreground)
            Spacer()
            Button {
                showScopePicker = true
            } label: {
                Image(systemName: "plus")
                    .font(.system(size: 12, weight: .semibold))
                    .foregroundStyle(FachuanColor.primaryForeground)
                    .frame(width: 24, height: 24)
                    .background(FachuanColor.primary, in: RoundedRectangle(cornerRadius: FachuanRadius.ctl))
            }
            .buttonStyle(.plain)
            .accessibilityLabel("新建会话")
            .help("新建会话（可选通用 / 项目 / 子项目）")
        }
        .padding(.horizontal, FachuanSpacing.md)
        .padding(.top, FachuanSpacing.sm)
        .padding(.bottom, FachuanSpacing.xs)
    }

    /// 当前「新会话归属」条：通用 / 项目名 / 项目名 · 案件名
    private var scopeBar: some View {
        Button {
            showScopePicker = true
        } label: {
            HStack(spacing: 6) {
                Image(systemName: scopeIcon(selectedScope.kind))
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
                Text(selectedScope.title.isEmpty ? scopeLabel(selectedScope) : selectedScope.title)
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.foreground)
                    .lineLimit(1)
                Spacer(minLength: 0)
                Image(systemName: "chevron.up.chevron.down")
                    .font(.system(size: 9, weight: .semibold))
                    .foregroundStyle(FachuanColor.mutedForeground)
            }
            .padding(.horizontal, FachuanSpacing.sm)
            .padding(.vertical, 6)
            .background(FachuanColor.muted.opacity(0.6), in: RoundedRectangle(cornerRadius: FachuanRadius.ctl))
        }
        .buttonStyle(.plain)
        .padding(.horizontal, FachuanSpacing.sm)
        .padding(.bottom, FachuanSpacing.sm)
        .help("新会话归属：点击切换 通用 / 项目 / 子项目")
    }

    private var searchField: some View {
        HStack(spacing: 5) {
            Image(systemName: "magnifyingglass")
                .font(FachuanType.micro)
                .foregroundStyle(FachuanColor.mutedForeground)
            TextField("搜索会话", text: $query)
                .textFieldStyle(.plain)
                .font(FachuanType.meta)
                .foregroundStyle(FachuanColor.foreground)
            if !query.isEmpty {
                Button {
                    query = ""
                } label: {
                    Image(systemName: "xmark.circle.fill")
                        .font(FachuanType.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                }
                .buttonStyle(.plain)
                .accessibilityLabel("清空搜索")
            }
        }
        .padding(.horizontal, FachuanSpacing.sm)
        .padding(.vertical, 5)
        .background(FachuanColor.muted.opacity(0.6), in: RoundedRectangle(cornerRadius: FachuanRadius.ctl))
        .padding(.horizontal, FachuanSpacing.sm)
        .padding(.bottom, FachuanSpacing.sm)
    }

    private func scopeLabel(_ scope: SessionScope) -> String {
        switch scope.kind {
        case .chat: return "通用对话"
        case .contract: return "项目"
        case .caseGroup: return "子项目"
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
        VStack(spacing: FachuanSpacing.sm) {
            Spacer()
            Image(systemName: "bubble.left.and.bubble.right")
                .font(FachuanType.display)
                .foregroundStyle(FachuanColor.mutedForeground)
            Text(query.isEmpty ? "暂无会话" : "无匹配会话")
                .font(FachuanType.small)
                .foregroundStyle(FachuanColor.mutedForeground)
            Spacer()
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    private var sessionList: some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 2) {
                ForEach(tree) { group in
                    groupView(group, depth: 0)
                }
            }
            .padding(.horizontal, FachuanSpacing.xs)
            .padding(.vertical, FachuanSpacing.xs)
        }
    }

    private func groupView(_ group: SessionGroupNode, depth: Int) -> AnyView {
        AnyView(groupContentView(group, depth: depth))
    }

    @ViewBuilder
    private func groupContentView(_ group: SessionGroupNode, depth: Int) -> some View {
        let isCollapsed = collapsed.contains(group.id)
        let isCurrentGroup = isCurrentGroupNode(group)
        HStack(spacing: 5) {
            Image(systemName: "chevron.right")
                .font(.system(size: 9, weight: .semibold))
                .foregroundStyle(FachuanColor.mutedForeground)
                .rotationEffect(.degrees(isCollapsed ? 0 : 90))
            Image(systemName: groupIcon(group.kind))
                .font(FachuanType.meta)
                .foregroundStyle(isCurrentGroup ? FachuanColor.foreground : FachuanColor.mutedForeground)
            Text(group.label)
                .font(FachuanType.meta.weight(isCurrentGroup ? .semibold : .medium))
                .foregroundStyle(isCurrentGroup ? FachuanColor.foreground : FachuanColor.mutedForeground)
                .lineLimit(1)
            Spacer(minLength: 0)
            let count = group.flattenedSessionCount()
            if count > 1 {
                Text("\(count)")
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .padding(.horizontal, 5)
                    .padding(.vertical, 1)
                    .background(FachuanColor.muted, in: RoundedRectangle(cornerRadius: FachuanRadius.tag))
            }
        }
        .padding(.leading, CGFloat(depth) * 12 + 6)
        .padding(.trailing, FachuanSpacing.xs)
        .padding(.vertical, 6)
        .contentShape(Rectangle())
        .onTapGesture {
            if isCollapsed { collapsed.remove(group.id) } else { collapsed.insert(group.id) }
        }
        .contextMenu {
            if group.kind == .contract, let refId = group.refId {
                Button {
                    onSelectScope(SessionScope(kind: .contract, refId: refId, title: group.label))
                    onNewSession(SessionScope(kind: .contract, refId: refId, title: group.label))
                } label: {
                    Label("在此项目新建会话", systemImage: "plus.bubble")
                }
            }
            if group.kind == .caseGroup, let refId = group.refId {
                Button {
                    onSelectScope(SessionScope(kind: .caseGroup, refId: refId, title: group.label))
                    onNewSession(SessionScope(kind: .caseGroup, refId: refId, title: group.label))
                } label: {
                    Label("在此子项目新建会话", systemImage: "plus.bubble")
                }
            }
        }

        if !isCollapsed {
            if !group.sessions.isEmpty {
                VStack(alignment: .leading, spacing: 1) {
                    ForEach(group.sessions) { session in
                        sessionRow(session, depth: depth)
                    }
                }
                .padding(.leading, CGFloat(depth) * 12 + 10)
                .overlay(alignment: .leading) {
                    Rectangle()
                        .fill(FachuanColor.border.opacity(0.7))
                        .frame(width: 1)
                        .padding(.leading, CGFloat(depth) * 12 + 8)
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
    private func sessionRow(_ session: AgentSession, depth: Int) -> some View {
        let isCurrent = session.sessionId == currentSessionId
        if renamingSessionId == session.sessionId {
            TextField("会话名称", text: $renameDraft)
                .textFieldStyle(.plain)
                .font(FachuanType.small)
                .foregroundStyle(FachuanColor.foreground)
                .focused($renameFocused, equals: session.sessionId)
                .padding(.horizontal, FachuanSpacing.sm)
                .padding(.vertical, 4)
                .background(FachuanColor.card, in: RoundedRectangle(cornerRadius: FachuanRadius.ctl))
                .overlay(
                    RoundedRectangle(cornerRadius: FachuanRadius.ctl)
                        .stroke(FachuanColor.primary.opacity(0.5), lineWidth: 1)
                )
                .padding(.leading, 6)
                .padding(.trailing, FachuanSpacing.xs)
                .padding(.vertical, 2)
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
        } else {
            HStack(alignment: .center, spacing: FachuanSpacing.xs) {
                VStack(alignment: .leading, spacing: 1) {
                    HStack(spacing: 4) {
                        Text(displayTitle(session))
                            .font(FachuanType.small.weight(isCurrent ? .medium : .regular))
                            .foregroundStyle(isCurrent ? FachuanColor.foreground : FachuanColor.foreground.opacity(0.85))
                            .lineLimit(1)
                        if let badge = TaskBadge.badge(for: session.taskState) {
                            taskBadge(badge)
                        }
                    }
                    Text(fachuanShortDate(session.updatedAt))
                        .font(FachuanType.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .monospacedDigit()
                }
                Spacer(minLength: 0)
            }
            .padding(.leading, 6)
            .padding(.trailing, FachuanSpacing.xs)
            .padding(.vertical, 4)
            .background(
                isCurrent ? FachuanColor.muted : Color.clear,
                in: RoundedRectangle(cornerRadius: FachuanRadius.ctl)
            )
            .contentShape(Rectangle())
            .onTapGesture { onSelect(session.sessionId) }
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
            Divider().overlay(FachuanColor.border)
            HStack(spacing: FachuanSpacing.sm) {
                FachuanAvatar(name: userName, size: 22)
                Text(userName?.isEmpty == false ? (userName ?? "") : "已登录")
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .lineLimit(1)
                Spacer()
                Button("退出", action: onLogout)
                    .font(FachuanType.meta)
                    .buttonStyle(.plain)
                    .foregroundStyle(FachuanColor.mutedForeground)
            }
            .padding(.horizontal, FachuanSpacing.md)
            .padding(.vertical, FachuanSpacing.sm)
        }
    }

    private func displayTitle(_ session: AgentSession) -> String {
        let trimmed = session.title.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? "新会话" : trimmed
    }
}

/// 新建会话归属选择：通用 / 项目（合同）/ 子项目（案件，按所属项目分组展示）。
struct ScopePickerSheet: View {
    let projectOptions: [ScopeOption]
    let caseOptions: [ScopeOption]
    let selected: SessionScope
    let onPick: (SessionScope) -> Void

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
                Button("取消") { dismiss() }
                    .buttonStyle(.plain)
                    .font(FachuanType.small)
                    .foregroundStyle(FachuanColor.mutedForeground)
            }
            .padding(FachuanSpacing.md)
            Divider().overlay(FachuanColor.border)
            TextField("搜索项目 / 子项目", text: $search)
                .textFieldStyle(.roundedBorder)
                .font(FachuanType.small)
                .padding(.horizontal, FachuanSpacing.md)
                .padding(.vertical, FachuanSpacing.sm)
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 1) {
                    scopeRow(SessionScope.chat, icon: "bubble.left", subtitle: "不绑定任何项目")
                    if !filteredProjects.isEmpty {
                        sectionTitle("项目（合同）")
                        ForEach(filteredProjects) { option in
                            if let id = option.contractId {
                                scopeRow(
                                    SessionScope(kind: .contract, refId: id, title: option.name),
                                    icon: "folder",
                                    subtitle: option.name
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
                                    subtitle: option.name
                                )
                            }
                        }
                    }
                }
                .padding(.horizontal, FachuanSpacing.sm)
                .padding(.bottom, FachuanSpacing.lg)
            }
        }
        .frame(minWidth: 360, minHeight: 420)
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

    private func scopeRow(_ scope: SessionScope, icon: String, subtitle: String) -> some View {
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
                VStack(alignment: .leading, spacing: 1) {
                    Text(subtitle)
                        .font(FachuanType.small)
                        .foregroundStyle(FachuanColor.foreground)
                        .lineLimit(1)
                }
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
