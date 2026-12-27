// SessionListView 列表渲染：按项目/按时间分组树、折叠行、已归档分区与行级重命名桥接。
import SwiftUI
import FachuanKit

extension SessionListView {
    // MARK: - Session List

    func sessionList(_ derived: SessionListDerivedSnapshot) -> some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 2) {
                if isActiveListEmpty(in: derived) && !derived.archivedSessions.isEmpty {
                    Text("当前筛选下没有会话")
                        .fachuanFont(.meta)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .padding(.horizontal, FachuanSpacing.sm)
                        .padding(.vertical, FachuanSpacing.xs)
                }
                if groupingMode == .byProject {
                    ForEach(derived.tree) { group in
                        projectGroupView(group, depth: 0)
                    }
                } else {
                    ForEach(derived.timeGroups) { group in
                        timeGroupView(group)
                    }
                }
                archivedSection(derived.archivedSessions)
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

    /// 递归项目树节点：必须是具体 `View` 类型而不是 `@ViewBuilder` 递归函数
    /// （Swift 无法推断自引用 opaque return type），也不做类型擦除包装（会抹掉 SwiftUI 差异更新）。
    /// 悬停态由 `SessionSidebarGroupHeader` / `SessionSidebarRow` 各自持有，不再写父 `@State`。
    private func projectGroupView(_ group: SessionGroupNode, depth: Int) -> some View {
        SessionProjectGroupNodeView(
            group: group,
            depth: depth,
            collapsed: collapsed,
            focusedGroupId: $focusedGroupId,
            isCurrentGroup: isCurrentGroupNode,
            onToggle: toggleGroupCollapsed,
            onNewSession: onNewSession,
            rows: { groupID, groupLabel, sessions, leadingIndent, showScopeTag in
                foldedSessionRows(
                    groupID: groupID,
                    groupLabel: groupLabel,
                    sessions: sessions,
                    leadingIndent: leadingIndent,
                    showScopeTag: showScopeTag
                )
            }
        )
    }

    func toggleGroupCollapsed(_ groupID: String) {
        FachuanMotion.run(reduceMotion: reduceMotion, animation: .easeInOut(duration: 0.15)) {
            if collapsed.contains(groupID) { collapsed.remove(groupID) } else { collapsed.insert(groupID) }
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
            isKeyboardFocused: focusedGroupId == group.id,
            trailingHint: nil
        ) {
            toggleGroupCollapsed(group.id)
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
    func foldedSessionRows(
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
    private func archivedSection(_ archivedSessions: [AgentSession]) -> some View {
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
                    isKeyboardFocused: focusedGroupId == "archived",
                    trailingHint: "仅本机"
                ) {
                    FachuanMotion.run(reduceMotion: reduceMotion, animation: .easeInOut(duration: 0.15)) {
                        archivedExpanded.toggle()
                    }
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

    func displayTitle(_ session: AgentSession) -> String {
        let trimmed = session.title.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? "新会话" : trimmed
    }
}

// MARK: - 递归项目分组节点（具体类型递归，无类型擦除）

private struct SessionProjectGroupNodeView<Rows: View>: View {
    let group: SessionGroupNode
    let depth: Int
    let collapsed: Set<String>
    var focusedGroupId: FocusState<String?>.Binding
    let isCurrentGroup: (SessionGroupNode) -> Bool
    let onToggle: (String) -> Void
    let onNewSession: (SessionScope) -> Void
    @ViewBuilder var rows: (String, String, [AgentSession], CGFloat, Bool) -> Rows

    var body: some View {
        let isCollapsed = collapsed.contains(group.id)

        SessionSidebarGroupHeader(
            icon: Self.icon(for: group.kind),
            label: group.label,
            count: group.flattenedSessionCount(),
            depth: depth,
            isCollapsed: isCollapsed,
            isCurrentGroup: isCurrentGroup(group),
            isKeyboardFocused: focusedGroupId.wrappedValue == group.id,
            trailingHint: nil
        ) {
            onToggle(group.id)
        }
        #if os(macOS)
        .focused(focusedGroupId, equals: group.id)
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
                rows(group.id, group.label, group.sessions, CGFloat(depth) * 10 + 4, false)
            }
            ForEach(group.children) { child in
                SessionProjectGroupNodeView(
                    group: child,
                    depth: depth + 1,
                    collapsed: collapsed,
                    focusedGroupId: focusedGroupId,
                    isCurrentGroup: isCurrentGroup,
                    onToggle: onToggle,
                    onNewSession: onNewSession,
                    rows: rows
                )
            }
        }
    }

    private static func icon(for kind: SessionGroupNode.Kind) -> String {
        switch kind {
        case .chat: return "bubble.left.and.bubble.right"
        case .contract: return "folder"
        case .caseGroup: return "folder.fill"
        case .task: return "clock"
        }
    }
}
