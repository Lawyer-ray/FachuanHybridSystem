// 会话列表：标题（空则「新会话」）+ updatedAt + 新建/删除/当前高亮。
import SwiftUI
import FachuanKit

public struct SessionListView: View {
    public let sessions: [AgentSession]
    public let currentSessionId: String?
    public let onSelect: (String) -> Void
    public let onNew: () -> Void
    public let onDelete: (String) -> Void

    public init(
        sessions: [AgentSession],
        currentSessionId: String?,
        onSelect: @escaping (String) -> Void,
        onNew: @escaping () -> Void,
        onDelete: @escaping (String) -> Void
    ) {
        self.sessions = sessions
        self.currentSessionId = currentSessionId
        self.onSelect = onSelect
        self.onNew = onNew
        self.onDelete = onDelete
    }

    public var body: some View {
        VStack(spacing: 0) {
            header
            Divider().overlay(FachuanColor.border)
            if sessions.isEmpty {
                emptyState
            } else {
                sessionList
            }
        }
        .background(FachuanColor.background)
    }

    private var header: some View {
        HStack {
            Text("会话")
                .font(FachuanType.title)
                .foregroundStyle(FachuanColor.foreground)
            Spacer()
            Button(action: onNew) {
                Label("新建", systemImage: "square.and.pencil")
                    .font(FachuanType.small)
            }
            .buttonStyle(.bordered)
            .tint(FachuanColor.primary)
            .accessibilityLabel("新建会话")
        }
        .padding(.horizontal, FachuanSpacing.md)
        .padding(.vertical, FachuanSpacing.sm)
    }

    private var emptyState: some View {
        VStack(spacing: FachuanSpacing.sm) {
            Image(systemName: "bubble.left.and.bubble.right")
                .font(FachuanType.display)
                .foregroundStyle(FachuanColor.mutedForeground)
            Text("暂无会话")
                .font(FachuanType.body)
                .foregroundStyle(FachuanColor.mutedForeground)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .padding(FachuanSpacing.xl)
    }

    private var sessionList: some View {
        List {
            ForEach(sessions) { session in
                sessionRow(session)
                    .listRowInsets(
                        EdgeInsets(
                            top: FachuanSpacing.xs,
                            leading: FachuanSpacing.sm,
                            bottom: FachuanSpacing.xs,
                            trailing: FachuanSpacing.sm
                        )
                    )
                    .listRowBackground(Color.clear)
                    .listRowSeparator(.hidden)
                    .contentShape(Rectangle())
                    .onTapGesture {
                        onSelect(session.sessionId)
                    }
                    .contextMenu {
                        Button(role: .destructive) {
                            onDelete(session.sessionId)
                        } label: {
                            Label("删除", systemImage: "trash")
                        }
                    }
                    #if os(iOS)
                    .swipeActions(edge: .trailing, allowsFullSwipe: false) {
                        Button(role: .destructive) {
                            onDelete(session.sessionId)
                        } label: {
                            Label("删除", systemImage: "trash")
                        }
                    }
                    #endif
            }
        }
        .listStyle(.plain)
        .scrollContentBackground(.hidden)
        .background(FachuanColor.background)
    }

    private func sessionRow(_ session: AgentSession) -> some View {
        let isCurrent = session.sessionId == currentSessionId
        return HStack(alignment: .center, spacing: FachuanSpacing.sm) {
            VStack(alignment: .leading, spacing: 2) {
                Text(displayTitle(session))
                    .font(FachuanType.body)
                    .foregroundStyle(FachuanColor.foreground)
                    .lineLimit(1)
                Text(displayUpdatedAt(session.updatedAt))
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .lineLimit(1)
            }
            Spacer(minLength: 0)
            if isCurrent {
                Image(systemName: "checkmark")
                    .font(FachuanType.meta.weight(.semibold))
                    .foregroundStyle(FachuanColor.primary)
            }
        }
        .padding(FachuanSpacing.sm)
        .background(
            isCurrent ? FachuanColor.muted : Color.clear,
            in: RoundedRectangle(cornerRadius: FachuanRadius.card)
        )
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.card)
                .stroke(isCurrent ? FachuanColor.border : Color.clear, lineWidth: 1)
        )
    }

    private func displayTitle(_ session: AgentSession) -> String {
        let trimmed = session.title.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? "新会话" : trimmed
    }

    private func displayUpdatedAt(_ raw: String) -> String {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return "" }
        let normalized = trimmed.replacingOccurrences(of: "T", with: " ")
        return normalized.count > 16 ? String(normalized.prefix(16)) : normalized
    }
}

#Preview("Session list") {
    SessionListView(
        sessions: [
            AgentSession(
                sessionId: "s-1",
                title: "采购合同违约责任审查",
                updatedAt: "2026-12-19T10:30:00+08:00"
            ),
            AgentSession(
                sessionId: "s-2",
                title: "",
                updatedAt: "2026-12-18T09:30:00+08:00"
            ),
        ],
        currentSessionId: "s-1",
        onSelect: { _ in },
        onNew: {},
        onDelete: { _ in }
    )
    .frame(width: 300, height: 420)
}
