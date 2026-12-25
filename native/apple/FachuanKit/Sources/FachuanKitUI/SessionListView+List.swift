// SessionListView 列表渲染：按项目/按时间分组树、折叠行、已归档分区与行级重命名桥接。
import SwiftUI
import FachuanKit

extension SessionListView {
    // MARK: - Session List

    var sessionList: some View {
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

    func displayTitle(_ session: AgentSession) -> String {
        let trimmed = session.title.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? "新会话" : trimmed
    }
}
