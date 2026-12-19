// 会话列表：品牌头 + 新建 + 当前高亮 + 删除 + 底部退出。
import SwiftUI
import FachuanKit

public struct SessionListView: View {
    public let sessions: [AgentSession]
    public let currentSessionId: String?
    public let userName: String?
    public let onSelect: (String) -> Void
    public let onNew: () -> Void
    public let onDelete: (String) -> Void
    public let onLogout: (() -> Void)?

    public init(
        sessions: [AgentSession],
        currentSessionId: String?,
        userName: String? = nil,
        onSelect: @escaping (String) -> Void,
        onNew: @escaping () -> Void,
        onDelete: @escaping (String) -> Void,
        onLogout: (() -> Void)? = nil
    ) {
        self.sessions = sessions
        self.currentSessionId = currentSessionId
        self.userName = userName
        self.onSelect = onSelect
        self.onNew = onNew
        self.onDelete = onDelete
        self.onLogout = onLogout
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
            footer
        }
        .background(FachuanColor.card)
    }

    private var header: some View {
        HStack(spacing: FachuanSpacing.sm) {
            FachuanOrb(size: 20)
            Text("法穿 Bot")
                .font(FachuanType.lead.weight(.semibold))
                .foregroundStyle(FachuanColor.foreground)
            Spacer()
            Button(action: onNew) {
                Image(systemName: "square.and.pencil")
                    .font(FachuanType.small)
                    .foregroundStyle(FachuanColor.foreground)
                    .frame(width: 26, height: 26)
                    .background(FachuanColor.muted, in: RoundedRectangle(cornerRadius: FachuanRadius.ctl))
            }
            .buttonStyle(.plain)
            .accessibilityLabel("新建会话")
        }
        .padding(.horizontal, FachuanSpacing.md)
        .padding(.vertical, FachuanSpacing.sm)
    }

    private var emptyState: some View {
        VStack(spacing: FachuanSpacing.sm) {
            Spacer()
            Image(systemName: "bubble.left.and.bubble.right")
                .font(FachuanType.display)
                .foregroundStyle(FachuanColor.mutedForeground)
            Text("暂无会话")
                .font(FachuanType.small)
                .foregroundStyle(FachuanColor.mutedForeground)
            Spacer()
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    private var sessionList: some View {
        ScrollView {
            LazyVStack(spacing: 2) {
                ForEach(sessions) { session in
                    sessionRow(session)
                        .contentShape(Rectangle())
                        .onTapGesture { onSelect(session.sessionId) }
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
            .padding(.horizontal, FachuanSpacing.xs)
            .padding(.vertical, FachuanSpacing.xs)
        }
    }

    private func sessionRow(_ session: AgentSession) -> some View {
        let isCurrent = session.sessionId == currentSessionId
        return HStack(alignment: .center, spacing: FachuanSpacing.sm) {
            VStack(alignment: .leading, spacing: 2) {
                Text(displayTitle(session))
                    .font(FachuanType.small.weight(isCurrent ? .medium : .regular))
                    .foregroundStyle(isCurrent ? FachuanColor.foreground : FachuanColor.foreground.opacity(0.85))
                    .lineLimit(1)
                Text(fachuanShortDate(session.updatedAt))
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .monospacedDigit()
            }
            Spacer(minLength: 0)
        }
        .padding(.horizontal, FachuanSpacing.sm)
        .padding(.vertical, 7)
        .background(
            isCurrent ? FachuanColor.muted : Color.clear,
            in: RoundedRectangle(cornerRadius: FachuanRadius.ctl)
        )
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
