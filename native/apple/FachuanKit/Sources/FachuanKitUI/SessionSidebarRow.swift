// 侧栏两行会话卡片行、克制分组头、按时间分组纯函数与持久化、行内重命名及折叠按钮。
import Foundation
import SwiftUI
import FachuanKit

// MARK: - 分组模式与持久化

public enum SessionGroupingMode: String, CaseIterable, Sendable {
    case byProject
    case byTime

    public var title: String {
        switch self {
        case .byProject: return "按项目"
        case .byTime: return "按时间"
        }
    }

    public var systemImage: String {
        switch self {
        case .byProject: return "folder"
        case .byTime: return "clock"
        }
    }

    public var toggled: SessionGroupingMode {
        self == .byProject ? .byTime : .byProject
    }
}

/// 侧栏历史对话分组模式（按项目 / 按时间）的本机持久化，按账号隔离。
public struct SessionGroupingModeStore {
    public let accountKey: String
    private let defaults: UserDefaults

    public init(accountKey: String, defaults: UserDefaults = .standard) {
        let trimmed = accountKey.trimmingCharacters(in: .whitespacesAndNewlines)
        self.accountKey = trimmed.isEmpty ? "anonymous" : trimmed
        self.defaults = defaults
    }

    public var storageKey: String { "fachuan.sessionGroupingMode.v1.\(accountKey)" }

    public func load() -> SessionGroupingMode {
        guard let raw = defaults.string(forKey: storageKey),
              let mode = SessionGroupingMode(rawValue: raw) else {
            return .byProject
        }
        return mode
    }

    public func save(_ mode: SessionGroupingMode) {
        defaults.set(mode.rawValue, forKey: storageKey)
    }
}

// MARK: - 按时间分组（今天 / 昨天 / 近 7 天 / 更早）

public enum SessionTimeBucket: String, CaseIterable, Identifiable, Sendable {
    case today
    case yesterday
    case last7Days
    case earlier

    public var id: String { "time:\(rawValue)" }

    public var title: String {
        switch self {
        case .today: return "今天"
        case .yesterday: return "昨天"
        case .last7Days: return "近 7 天"
        case .earlier: return "更早"
        }
    }

    public var systemImage: String {
        switch self {
        case .today: return "sun.max"
        case .yesterday: return "clock"
        case .last7Days: return "calendar"
        case .earlier: return "archivebox"
        }
    }
}

public struct SessionTimeGroup: Identifiable, Equatable, Sendable {
    public let bucket: SessionTimeBucket
    public let sessions: [AgentSession]

    public var id: String { bucket.id }

    public init(bucket: SessionTimeBucket, sessions: [AgentSession]) {
        self.bucket = bucket
        self.sessions = sessions
    }
}

public enum SessionTimeGrouper {
    /// 按本地日界分组。带时区的 ISO 时间用值类型解析，旧格式沿用原解析器的本地时区语义。
    public static func group(
        _ sessions: [AgentSession],
        now: Date = Date(),
        calendar: Calendar = .current
    ) -> [SessionTimeGroup] {
        let startOfToday = calendar.startOfDay(for: now)
        let startOfYesterday = calendar.date(byAdding: .day, value: -1, to: startOfToday) ?? startOfToday
        let startOfLast7Days = calendar.date(byAdding: .day, value: -6, to: startOfToday) ?? startOfYesterday

        var buckets: [SessionTimeBucket: [(session: AgentSession, date: Date)]] = [:]
        for session in sessions {
            let date = timestamp(session.updatedAt) ?? .distantPast
            let bucket: SessionTimeBucket
            switch date {
            case startOfToday...: bucket = .today
            case startOfYesterday...: bucket = .yesterday
            case startOfLast7Days...: bucket = .last7Days
            default: bucket = .earlier
            }
            buckets[bucket, default: []].append((session, date))
        }

        return SessionTimeBucket.allCases.compactMap { bucket in
            guard let list = buckets[bucket], !list.isEmpty else { return nil }
            let sorted = list.sorted { $0.date > $1.date }
            return SessionTimeGroup(bucket: bucket, sessions: sorted.map(\.session))
        }
    }

    private static func timestamp(_ raw: String) -> Date? {
        // 服务端 ISO 最多六位小数。更高精度在午夜可能被舍入到次日，与闰秒一起回退旧解析器。
        let fraction = raw.utf8.drop { $0 != UInt8(ascii: ".") }.dropFirst().prefix { (48...57).contains($0) }
        if fraction.count <= 6, !raw.contains(":60"),
           let date = try? Date.ISO8601FormatStyle(includingFractionalSeconds: !fraction.isEmpty).parse(raw) { return date }
        return DocWriteTimestampParser.parseEpochSeconds(raw).map(Date.init(timeIntervalSince1970:))
    }

    /// 时间分组态下的搜索过滤：同时匹配会话标题与归属项目/子项目名。
    public static func filter(
        _ sessions: [AgentSession],
        scopeOptions: [ScopeOption],
        query: String
    ) -> [AgentSession] {
        let q = query.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !q.isEmpty else { return sessions }
        let contractNames: [Int: String] = Dictionary(
            scopeOptions.compactMap { option -> (Int, String)? in
                guard option.kind == "contract", let id = option.contractId else { return nil }
                return (id, option.name)
            },
            uniquingKeysWith: { first, _ in first }
        )
        let caseNames: [Int: String] = Dictionary(
            scopeOptions.compactMap { option -> (Int, String)? in
                guard option.kind == "case",
                      let id = Int(option.id.split(separator: ":").last ?? "") else { return nil }
                return (id, option.name)
            },
            uniquingKeysWith: { first, _ in first }
        )
        return sessions.filter { session in
            if session.title.localizedCaseInsensitiveContains(q) { return true }
            if let scopeName = session.scopeName, scopeName.localizedCaseInsensitiveContains(q) { return true }
            if let caseId = session.caseId, let name = caseNames[caseId], name.localizedCaseInsensitiveContains(q) {
                return true
            }
            if let contractId = session.contractId, let name = contractNames[contractId],
               name.localizedCaseInsensitiveContains(q) {
                return true
            }
            return false
        }
    }

    /// 时间分组模式下第二行展示的紧凑归属标签；纯通用对话不占位置返回 nil。
    public static func scopeTag(for session: AgentSession, scopeOptions: [ScopeOption]) -> String? {
        if let raw = session.scopeName?.trimmingCharacters(in: .whitespacesAndNewlines), !raw.isEmpty {
            return raw
        }
        if let caseId = session.caseId {
            if let match = scopeOptions.first(where: { $0.kind == "case" && $0.id == "case:\(caseId)" }) {
                return match.name
            }
            return "本案"
        }
        if let contractId = session.contractId {
            if let match = scopeOptions.first(where: { $0.kind == "contract" && $0.contractId == contractId }) {
                return match.name
            }
            return "本委托"
        }
        if session.origin == "task" {
            return "后台任务"
        }
        return nil
    }
}

// MARK: - Quiet Group Header (零双重选中：不填充 sidebarActive、无竖条、无树形线)

struct SessionSidebarGroupHeader: View {
    let icon: String
    let label: String
    let count: Int
    let depth: Int
    let isCollapsed: Bool
    let isCurrentGroup: Bool
    let isKeyboardFocused: Bool
    let trailingHint: String?
    let onToggle: () -> Void

    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.fachuanTextScale) private var textScale
    /// 组头 hover 态下沉到行内 `@State`：滑过分组头只重算组头自身，不写父 `SessionListView` 的 `@State`。
    @State private var isHovered = false

    var body: some View {
        Button(action: onToggle) {
            HStack(spacing: 5) {
                Image(systemName: "chevron.right")
                    .accessibilityHidden(true)
                    .font(.system(size: 8, weight: .semibold))
                    // a11y-allow-nontext-alpha: 折叠箭头装饰图标（SC 1.4.11 非文本 3:1）
                    .foregroundStyle(FachuanColor.mutedForeground.opacity(0.75))
                    .rotationEffect(.degrees(isCollapsed ? 0 : 90))
                    .animation(FachuanMotion.animation(.easeInOut(duration: 0.15), reduceMotion: reduceMotion), value: isCollapsed)
                    .frame(width: 10)
                Image(systemName: icon)
                    .font(.system(size: 11, weight: .medium))
                    .foregroundStyle(isCurrentGroup ? FachuanColor.foreground : FachuanColor.mutedForeground)
                    .frame(width: 14)
                    .accessibilityHidden(true)
                Text(label)
                    .fachuanFont(.meta, weight: isCurrentGroup ? .semibold : .medium)
                    .foregroundStyle(isCurrentGroup ? FachuanColor.foreground : FachuanColor.mutedForeground)
                    .lineLimit(1)
                Spacer(minLength: 4)
                if let trailingHint, !trailingHint.isEmpty {
                    Text(trailingHint)
                        .fachuanFont(.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                }
                if count > 1 {
                    Text("\(count)")
                        .fachuanFont(.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .monospacedDigit()
                }
            }
            .padding(.leading, CGFloat(depth) * 10 + 6)
            .padding(.trailing, 8)
            .frame(height: FachuanGeometryScale.scaled(26, textScale: textScale))
            .contentShape(Rectangle())
        }
        .buttonStyle(FachuanRowButtonStyle(
            isSelected: false,
            isHovered: isHovered,
            isKeyboardFocused: isKeyboardFocused,
            cornerRadius: FachuanRadius.card
        ))
        .onHover { isHovered = $0 }
        .help(label)
        .accessibilityLabel(label)
        .accessibilityValue("\(count) 个会话，\(isCollapsed ? "已折叠" : "已展开")")
    }
}

// MARK: - Refined 2-Line Session Row

struct SessionSidebarRow: View {
    let session: AgentSession
    let displayTitle: String
    let isCurrent: Bool
    let isKeyboardFocused: Bool
    let isPinned: Bool
    let isArchived: Bool
    let isUnread: Bool
    let rowStatus: SessionRowStatus?
    let scopeTag: String?
    let isDisabled: Bool
    let canRename: Bool

    let onSelect: () -> Void
    let onTogglePin: () -> Void
    let onToggleArchive: () -> Void
    let onStartRename: () -> Void
    let onRequestDelete: () -> Void

    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.fachuanTextScale) private var textScale
    /// 行内 hover 态：只驱动本行高亮与「…」按钮显隐，不再回调父视图写 `@State` 重算整棵侧栏。
    @State private var isHovered = false

    private var showsMoreButton: Bool {
        isHovered || isCurrent
    }

    var body: some View {
        Button(action: onSelect) {
            VStack(alignment: .leading, spacing: 3) {
                // Line 1: 未读蓝点 + 单行标题（末端留位给悬停/选中「…」菜单）
                HStack(spacing: 6) {
                    if isUnread {
                        Circle()
                            .fill(FachuanColor.statusBlueFg)
                            .frame(width: 6, height: 6)
                            .accessibilityHidden(true)
                    }
                    Text(displayTitle)
                        .fachuanFont(.small, weight: isCurrent ? .semibold : .regular)
                        .foregroundStyle(FachuanColor.foreground)
                        .opacity(isArchived ? 0.65 : 1)
                        .lineLimit(1)
                        .truncationMode(.tail)
                    Spacer(minLength: 4)
                }
                .padding(.trailing, showsMoreButton ? 22 : 0)

                // Line 2: 时间 + 可选归属标签（按时间模式）+ 状态点/终态徽标 + 置顶图标
                HStack(spacing: 6) {
                    Text(fachuanShortDate(session.updatedAt))
                        .fachuanFont(.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .monospacedDigit()
                        .lineLimit(1)
                        .fixedSize()

                    if let scopeTag, !scopeTag.isEmpty {
                        Text(scopeTag)
                            .fachuanFont(.micro)
                            .foregroundStyle(FachuanColor.mutedForeground)
                            .lineLimit(1)
                            .truncationMode(.tail)
                            .padding(.horizontal, 5)
                            .padding(.vertical, 1)
                            .background(
                                FachuanColor.muted,
                                in: RoundedRectangle(cornerRadius: FachuanRadius.tag, style: .continuous)
                            )
                    }

                    if let rowStatus {
                        statusIndicator(rowStatus)
                            .fixedSize()
                    } else if let badge = TaskBadge.badge(for: session.taskState) {
                        taskBadge(badge)
                            .fixedSize()
                    }

                    Spacer(minLength: 0)

                    if isPinned {
                        Image(systemName: "pin.fill")
                            .font(.system(size: 9, weight: .medium))
                            .foregroundStyle(FachuanColor.mutedForeground)
                            .fixedSize()
                            .accessibilityHidden(true)
                    }
                }
            }
            .padding(.horizontal, 10)
            .padding(.vertical, FachuanGeometryScale.scaled(7, textScale: textScale))
            .contentShape(Rectangle())
            .accessibilityElement(children: .combine)
            .accessibilityLabel(Text(rowAccessibilityLabel))
        }
        .buttonStyle(FachuanRowButtonStyle(
            isSelected: isCurrent,
            isHovered: isHovered,
            isKeyboardFocused: isKeyboardFocused,
            cornerRadius: FachuanRadius.card
        ))
        .overlay(alignment: .topTrailing) {
            if showsMoreButton {
                moreMenu
                    .padding(.top, 4)
                    .padding(.trailing, 5)
                    .transition(.opacity)
            }
        }
        .disabled(isDisabled)
        .animation(FachuanMotion.animation(.easeOut(duration: 0.12), reduceMotion: reduceMotion), value: showsMoreButton)
        .onHover { isHovered = $0 }
        .help(displayTitle)
        .accessibilityAddTraits(isCurrent ? .isSelected : [])
        .contextMenu {
            rowActionMenuItems(includeDivider: true)
        }
        #if os(iOS)
        .swipeActions(edge: .trailing, allowsFullSwipe: false) {
            Button(role: .destructive, action: onRequestDelete) {
                Label("删除", systemImage: "trash")
            }
        }
        #endif
    }

    private var moreMenu: some View {
        Menu {
            rowActionMenuItems(includeDivider: false)
        } label: {
            Image(systemName: "ellipsis")
                .font(.system(size: 11, weight: .semibold))
                .foregroundStyle(FachuanColor.mutedForeground)
                .frame(width: 22, height: 22)
                .contentShape(Rectangle())
                .accessibilityHidden(true)
        }
        .menuStyle(.borderlessButton)
        .menuIndicator(.hidden)
        .fixedSize()
        .accessibilityLabel("「\(displayTitle)」的更多操作")
        .help("更多操作：置顶、归档、重命名、删除")
    }

    @ViewBuilder
    private func rowActionMenuItems(includeDivider: Bool) -> some View {
        Button(action: onTogglePin) {
            Label(isPinned ? "取消置顶" : "置顶（仅本机）", systemImage: isPinned ? "pin.slash" : "pin")
                .labelStyle(.titleAndIcon)
        }
        Button(action: onToggleArchive) {
            Label(
                isArchived ? "取消归档" : "归档（仅本机）",
                systemImage: isArchived ? "tray.and.arrow.up" : "archivebox"
            )
            .labelStyle(.titleAndIcon)
        }
        if includeDivider {
            Divider()
        }
        if canRename {
            Button(action: onStartRename) {
                Label("重命名", systemImage: "pencil")
            }
        }
        Button(role: .destructive, action: onRequestDelete) {
            Label("删除", systemImage: "trash")
        }
    }

    private func statusIndicator(_ status: SessionRowStatus) -> some View {
        let tint = status == .running ? FachuanColor.statusBlueFg : FachuanColor.statusYellowFg
        return HStack(spacing: 3) {
            Circle()
                .fill(tint)
                .frame(width: 5, height: 5)
            Text(status.label)
                .fachuanFont(.micro, weight: .medium)
                .foregroundStyle(tint)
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
            .fachuanFont(.micro)
            .foregroundStyle(fg)
            .padding(.horizontal, 4)
            .padding(.vertical, 1)
            .background(bg, in: RoundedRectangle(cornerRadius: FachuanRadius.tag, style: .continuous))
    }

    private var rowAccessibilityLabel: String {
        var parts = [displayTitle]
        if let rowStatus {
            parts.append(rowStatus.label)
        } else if let badge = TaskBadge.badge(for: session.taskState) {
            // 与行内可见态一致：进行中/待处理由状态点承载，终态徽标（已完成/失败/已取消）必须进整行朗读。
            parts.append(badge.label)
        }
        if isUnread { parts.append("未读") }
        if isPinned { parts.append("已置顶") }
        if let scopeTag, !scopeTag.isEmpty { parts.append(scopeTag) }
        return parts.joined(separator: "，")
    }
}

// MARK: - Inline Rename Row

struct SessionSidebarRenameRow: View {
    let sessionId: String
    let initialTitle: String
    @Binding var draft: String
    var renameFocused: FocusState<String?>.Binding
    let onCommit: () -> Void
    let onCancel: () -> Void

    var body: some View {
        TextField("会话名称", text: $draft)
            .textFieldStyle(.plain)
            .fachuanFont(.small)
            .foregroundStyle(FachuanColor.foreground)
            .focused(renameFocused, equals: sessionId)
            .padding(.horizontal, 10)
            .frame(height: 32)
            .background(
                FachuanColor.card,
                in: RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous)
            )
            .overlay(
                RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous)
                    .strokeBorder(FachuanColor.primary.opacity(0.45), lineWidth: 1)
            )
            .onAppear {
                draft = initialTitle
                renameFocused.wrappedValue = sessionId
            }
            .onSubmit(onCommit)
            #if os(macOS)
            .onExitCommand(perform: onCancel)
            #endif
            .onChange(of: renameFocused.wrappedValue) { _, focused in
                if focused != sessionId {
                    onCommit()
                }
            }
    }
}

// MARK: - Fold Button（显示更多 / 收起）

struct SessionSidebarFoldButton: View {
    let title: String
    let helpText: String
    let accessibility: String
    let action: () -> Void

    @State private var isHovered = false
    @Environment(\.fachuanTextScale) private var textScale

    var body: some View {
        Button(action: action) {
            Text(title)
                .fachuanFont(.meta)
                .foregroundStyle(isHovered ? FachuanColor.foreground : FachuanColor.mutedForeground)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.horizontal, 10)
                .frame(height: FachuanGeometryScale.scaled(26, textScale: textScale))
                .contentShape(Rectangle())
        }
        .buttonStyle(FachuanRowButtonStyle(
            isHovered: isHovered,
            cornerRadius: FachuanRadius.card
        ))
        .onHover { isHovered = $0 }
        .help(helpText)
        .accessibilityLabel(accessibility)
    }
}
