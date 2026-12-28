// 聊天顶栏：44pt 轻盈栏头，支持行内重命名标题、独立业务归属胶囊与分拆后的右上角工具按钮。
import Foundation
import SwiftUI
import FachuanKit

public struct ChatHeaderBar: View {
    public let currentSession: AgentSession?
    public let currentScope: SessionScope?
    public let scopeContextText: String
    public let scopeWebPath: String?
    public let isCurrentTask: Bool
    public let isStreaming: Bool
    public let hasMessages: Bool
    public let cancelAction: TaskCancelTopBarModel.Action
    public let isCancellingTask: Bool
    public let bots: [AgentBotSummary]
    public let hasReviewSynthesis: Bool

    public let onRenameSession: ((String, String) -> Void)?
    public let onCancelTask: (() -> Void)?
    public let onOpenFind: () -> Void
    public let onOpenCaseContext: (() -> Void)?
    public let onOpenInWeb: ((String) -> Void)?
    public let onSelectBot: ((AgentBotSummary) -> Void)?
    public let onOpenMultiLane: () -> Void
    public let onOpenReviewSynthesis: () -> Void
    public let onOpenMemoryNote: () -> Void
    public let onExport: (_ format: SessionExportFormat, _ includeThinking: Bool, _ includeTools: Bool, _ jsonMode: SessionJSONExportMode) -> Void
    public let onCopySession: (_ markdown: Bool, _ includeThinking: Bool, _ includeTools: Bool) -> Void

    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.fachuanTextScale) private var textScale
    @State private var isRenaming = false
    @State private var renameDraft = ""
    @State private var isTitleHovered = false
    @FocusState private var titleFieldFocused: Bool

    public init(
        currentSession: AgentSession?,
        currentScope: SessionScope?,
        scopeContextText: String,
        scopeWebPath: String?,
        isCurrentTask: Bool,
        isStreaming: Bool,
        hasMessages: Bool,
        cancelAction: TaskCancelTopBarModel.Action,
        isCancellingTask: Bool,
        bots: [AgentBotSummary],
        hasReviewSynthesis: Bool,
        onRenameSession: ((String, String) -> Void)?,
        onCancelTask: (() -> Void)?,
        onOpenFind: @escaping () -> Void,
        onOpenCaseContext: (() -> Void)?,
        onOpenInWeb: ((String) -> Void)?,
        onSelectBot: ((AgentBotSummary) -> Void)?,
        onOpenMultiLane: @escaping () -> Void,
        onOpenReviewSynthesis: @escaping () -> Void,
        onOpenMemoryNote: @escaping () -> Void,
        onExport: @escaping (_ format: SessionExportFormat, _ includeThinking: Bool, _ includeTools: Bool, _ jsonMode: SessionJSONExportMode) -> Void,
        onCopySession: @escaping (_ markdown: Bool, _ includeThinking: Bool, _ includeTools: Bool) -> Void
    ) {
        self.currentSession = currentSession
        self.currentScope = currentScope
        self.scopeContextText = scopeContextText
        self.scopeWebPath = scopeWebPath
        self.isCurrentTask = isCurrentTask
        self.isStreaming = isStreaming
        self.hasMessages = hasMessages
        self.cancelAction = cancelAction
        self.isCancellingTask = isCancellingTask
        self.bots = bots
        self.hasReviewSynthesis = hasReviewSynthesis
        self.onRenameSession = onRenameSession
        self.onCancelTask = onCancelTask
        self.onOpenFind = onOpenFind
        self.onOpenCaseContext = onOpenCaseContext
        self.onOpenInWeb = onOpenInWeb
        self.onSelectBot = onSelectBot
        self.onOpenMultiLane = onOpenMultiLane
        self.onOpenReviewSynthesis = onOpenReviewSynthesis
        self.onOpenMemoryNote = onOpenMemoryNote
        self.onExport = onExport
        self.onCopySession = onCopySession
    }

    private var canRename: Bool {
        currentSession != nil && onRenameSession != nil
    }

    private var displayTitle: String {
        if let session = currentSession {
            let trimmed = session.title.trimmingCharacters(in: .whitespacesAndNewlines)
            return trimmed.isEmpty ? "新对话" : trimmed
        }
        return "新对话"
    }

    private var hasBusinessScope: Bool {
        guard let scope = currentScope else { return false }
        return scope.kind != .chat
    }
    /// P2-6：会话绑定的专业 Bot 名（`AgentSession.botId` ↔ `GET /agent/bots` 清单）。
    ///
    /// 名字查不到（清单未到 / Bot 已被删）时返回 nil：不编一个名字，chip 不显示
    /// （与 Web `use-recipient` 的 `selectedBotName: undefined` 同口径）。会话上的
    /// `bot_id` 是历史事实、不是外键，Bot 删了旧会话仍留着这个 id。
    /// `nonisolated`：纯字符串/值类型查表，无 UI 状态；CI 的 SwiftUI 版本把 `View` 的静态成员
    /// 也归 `@MainActor`，不标的话单测的非隔离上下文调用会报「main actor-isolated」。
    public nonisolated static func boundBotName(botId: String?, bots: [AgentBotSummary]) -> String? {
        let bound = (botId ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        guard !bound.isEmpty else { return nil }
        let matched = bots.first { $0.botId == bound }?.name.trimmingCharacters(in: .whitespacesAndNewlines)
        return (matched?.isEmpty ?? true) ? nil : matched
    }

    private var currentBotName: String? {
        Self.boundBotName(botId: currentSession?.botId, bots: bots)
    }

    private var scopeIcon: String {
        currentScope?.kind == .caseGroup ? "briefcase" : "square.stack"
    }

    public var body: some View {
        HStack(spacing: FachuanSpacing.sm) {
            leftCluster
            Spacer(minLength: FachuanSpacing.sm)
            rightCluster
        }
        .fachuanChromeScale()
        .padding(.horizontal, FachuanSpacing.lg)
        .frame(height: FachuanGeometryScale.scaled(46, textScale: textScale))
        .background(FachuanColor.background.opacity(0.95))
        .overlay(alignment: .bottom) {
            Rectangle()
                .fill(FachuanColor.border.opacity(0.45))
                .frame(height: 0.5)
        }
        .onChange(of: currentSession?.sessionId) { _, _ in
            isRenaming = false
            titleFieldFocused = false
        }
    }

    // MARK: - Left: Title + Scope Pill + Task Controls

    private var leftCluster: some View {
        HStack(spacing: FachuanSpacing.sm) {
            titleView

            if hasBusinessScope {
                scopePill
            }

            if let currentBotName {
                botPill(currentBotName)
            }

            if isCurrentTask,
               let state = currentSession?.taskState,
               let badge = TaskBadge.badge(for: state) {
                let tone = taskBadgeColors(badge.tone)
                Text(badge.label)
                    .font(FachuanType.micro.weight(.medium))
                    .foregroundStyle(tone.fg)
                    .padding(.horizontal, 7)
                    .padding(.vertical, 2)
                    .background(tone.bg, in: Capsule())
            }

            if isCurrentTask {
                taskCancelControl
            }
        }
        .frame(minWidth: 0, alignment: .leading)
    }

    @ViewBuilder
    private var titleView: some View {
        if isRenaming {
            HStack(spacing: FachuanSpacing.xs) {
                TextField("会话标题", text: $renameDraft)
                    .textFieldStyle(.plain)
                    .fachuanFont(.lead, weight: .semibold)
                    .foregroundStyle(FachuanColor.foreground)
                    .focused($titleFieldFocused)
                    .onSubmit { commitRename() }
                    #if os(macOS)
                    .onExitCommand { cancelRename() }
                    #endif
                    .padding(.horizontal, FachuanSpacing.sm)
                    .padding(.vertical, 4)
                    .frame(minWidth: 140, maxWidth: 280)
                    .background(
                        FachuanColor.card,
                        in: RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
                    )
                    .overlay(
                        RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
                            .strokeBorder(FachuanColor.borderStrong, lineWidth: 1)
                    )
                    .onChange(of: titleFieldFocused) { _, focused in
                        if !focused && isRenaming { commitRename() }
                    }
                    .accessibilityIdentifier("bot.topBar.renameField")

                Button {
                    commitRename()
                } label: {
                    Image(systemName: "checkmark")
                        .font(FachuanType.micro.weight(.semibold))
                        .foregroundStyle(FachuanColor.statusGreenFg)
                        .frame(width: 24, height: 24)
                        .contentShape(Rectangle())
                        .accessibilityHidden(true)
                }
                .buttonStyle(.plain)
                .help("保存标题")
                .accessibilityLabel("保存标题")

                Button {
                    cancelRename()
                } label: {
                    Image(systemName: "xmark")
                        .font(FachuanType.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .frame(width: 24, height: 24)
                        .contentShape(Rectangle())
                        .accessibilityHidden(true)
                }
                .buttonStyle(.plain)
                .help("取消重命名")
                .accessibilityLabel("取消重命名")
            }
        } else {
            HStack(spacing: FachuanSpacing.xs) {
                Text(displayTitle)
                    .fachuanFont(.lead, weight: .semibold)
                    .foregroundStyle(FachuanColor.foreground)
                    .lineLimit(1)
                    .truncationMode(.tail)

                if canRename {
                    Button {
                        beginRename()
                    } label: {
                        Image(systemName: "pencil")
                            .font(FachuanType.micro)
                            .foregroundStyle(FachuanColor.mutedForeground)
                            .frame(width: 22, height: 22)
                            .background(
                                isTitleHovered ? FachuanColor.sidebarHover : Color.clear,
                                in: RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
                            )
                            .contentShape(Rectangle())
                            .accessibilityHidden(true)
                    }
                    .buttonStyle(.plain)
                    #if os(macOS)
                    .opacity(isTitleHovered ? 1 : 0)
                    .animation(FachuanMotion.animation(.easeOut(duration: 0.14), reduceMotion: reduceMotion), value: isTitleHovered)
                    #endif
                    .help("重命名会话")
                    .accessibilityLabel("重命名会话")
                    .accessibilityIdentifier("bot.topBar.rename")
                }
            }
            .contentShape(Rectangle())
            #if os(macOS)
            .onHover { isTitleHovered = $0 }
            .onTapGesture(count: 2) {
                if canRename { beginRename() }
            }
            #endif
        }
    }

    @ViewBuilder
    private var scopePill: some View {
        let label = HStack(spacing: 4) {
            Image(systemName: scopeIcon)
                .font(FachuanType.micro)
                .foregroundStyle(FachuanColor.mutedForeground)
                .accessibilityHidden(true)
            Text(scopeContextText)
                .fachuanFont(.micro, weight: .medium)
                .foregroundStyle(FachuanColor.foreground)
                .lineLimit(1)
                .truncationMode(.tail)
        }
        .padding(.horizontal, 8)
        .padding(.vertical, 3)
        .background(FachuanColor.muted, in: Capsule())
        .overlay(Capsule().strokeBorder(FachuanColor.border.opacity(0.75), lineWidth: 0.5))

        if let onOpenCaseContext {
            Button(action: onOpenCaseContext) { label }
                .buttonStyle(.plain)
                .help("查看\(scopeContextText)上下文与团队笔记")
                .accessibilityLabel("打开\(scopeContextText)上下文")
        } else if let path = scopeWebPath, let onOpenInWeb {
            Button { onOpenInWeb(path) } label: { label }
                .buttonStyle(.plain)
                .help("在 Web 标签打开\(scopeContextText)")
                .accessibilityLabel("在 Web 标签打开\(scopeContextText)")
        } else {
            label
        }
    }

    /// 当前会话绑定的专业 Bot 胶囊（只读标识：`bot_id` 只在建会话时生效，不能在此换绑）。
    private func botPill(_ name: String) -> some View {
        HStack(spacing: 4) {
            Image(systemName: "cpu")
                .font(FachuanType.micro)
                .foregroundStyle(FachuanColor.accentPillFg)
                .accessibilityHidden(true)
            Text(name)
                .fachuanFont(.micro, weight: .medium)
                .foregroundStyle(FachuanColor.accentPillFg)
                .lineLimit(1)
                .truncationMode(.tail)
        }
        .padding(.horizontal, 8)
        .padding(.vertical, 2)
        .background(FachuanColor.accentPillBg, in: Capsule())
        .help("本会话由专业 Bot「\(name)」服务；已建会话不能改绑，换 Bot 请先开新对话")
        .accessibilityLabel("当前专业 Bot：\(name)")
        .accessibilityIdentifier("bot.topBar.botChip")
    }

    @ViewBuilder
    private var taskCancelControl: some View {
        switch cancelAction {
        case .cancel(let title):
            if let onCancelTask {
                Button(title, action: onCancelTask)
                    .font(FachuanType.micro.weight(.medium))
                    .buttonStyle(.plain)
                    .foregroundStyle(FachuanColor.destructive)
                    .padding(.horizontal, 7)
                    .padding(.vertical, 2)
                    .background(FachuanColor.statusRedBg, in: Capsule())
                    .disabled(isCancellingTask)
                    .accessibilityIdentifier("bot.topBar.cancelTask")
            }
        case .runningLockHint(let title):
            HStack(spacing: 3) {
                Image(systemName: "lock")
                    .font(FachuanType.micro)
                    .accessibilityHidden(true)
                Text(title)
                    .font(FachuanType.micro)
            }
            .foregroundStyle(FachuanColor.mutedForeground)
            .help("任务已开始运行，暂不支持中途终止；它会跑到自然结束")
            .accessibilityLabel(title)
            .accessibilityIdentifier("bot.topBar.cancelRunningHint")
        case .none:
            EmptyView()
        }
    }

    // MARK: - Right: Streaming Pill + Clean 28x28 Icon Actions

    private var rightCluster: some View {
        HStack(spacing: FachuanSpacing.xs) {
            if isStreaming {
                HStack(spacing: 5) {
                    StreamingDots(tint: FachuanColor.statusBlueFg)
                    Text("生成中")
                        .fachuanFont(.micro, weight: .medium)
                        .foregroundStyle(FachuanColor.statusBlueFg)
                }
                .padding(.horizontal, 8)
                .padding(.vertical, 3)
                .background(FachuanColor.statusBlueBg, in: Capsule())
            }

            if hasMessages {
                HeaderIconButton(
                    systemName: "magnifyingglass",
                    helpText: "在当前会话查找（⌘F）",
                    accessibilityLabel: "在当前会话查找",
                    action: onOpenFind
                )
            }

            if let onOpenCaseContext, currentScope?.refId != nil {
                HeaderIconButton(
                    systemName: "note.text",
                    helpText: "本案上下文与团队笔记",
                    accessibilityLabel: "本案上下文",
                    action: onOpenCaseContext
                )
            }

            if let path = scopeWebPath, let onOpenInWeb {
                HeaderIconButton(
                    systemName: "arrow.up.right.square",
                    helpText: "在 Web 标签打开当前业务页面",
                    accessibilityLabel: "在 Web 标签打开",
                    action: { onOpenInWeb(path) }
                )
            }
            BotEditorActionHost(bots: bots, boundBotID: currentSession?.botId)
            exportMenu
            moreMenu
        }
    }

    private var exportMenu: some View {
        HeaderIconMenu(
            systemName: "square.and.arrow.up",
            helpText: "导出与复制会话",
            accessibilityLabel: "导出与复制会话"
        ) {
            Button("导出 Markdown") { onExport(.markdown, false, false, .full) }
                .disabled(!hasMessages)
            Button("导出纯文本") { onExport(.plainText, false, false, .full) }
                .disabled(!hasMessages)
            Button("导出 Markdown（含思考与工具）") { onExport(.markdown, true, true, .full) }
                .disabled(!hasMessages)
            Button("导出 JSON") { onExport(.json, false, false, .full) }
                .disabled(!hasMessages)
            Button("导出 JSON（精简）") { onExport(.json, false, false, .simple) }
                .disabled(!hasMessages)
            Divider()
            Button("复制整段答复") { onCopySession(true, false, false) }
                .disabled(!hasMessages)
            Button("复制整段答复（纯文本）") { onCopySession(false, false, false) }
                .disabled(!hasMessages)
            Button("复制整段答复（含思考与工具）") { onCopySession(true, true, true) }
                .disabled(!hasMessages)
        }
    }

    private var moreMenu: some View {
        HeaderIconMenu(
            systemName: "ellipsis",
            helpText: "更多会话工具",
            accessibilityLabel: "更多会话工具"
        ) {
            if !bots.isEmpty, let onSelectBot {
                Menu("专业 Bot") {
                    ForEach(bots) { bot in
                        Button(bot.name) { onSelectBot(bot) }
                    }
                }
                Divider()
            }
            Button("参与者 / 多答…", action: onOpenMultiLane)
            if hasReviewSynthesis {
                Button("评审与综合…", action: onOpenReviewSynthesis)
            }
            if let onOpenCaseContext {
                Button("本案上下文 / 团队笔记…", action: onOpenCaseContext)
            }
            Button("保存为案件笔记…", action: onOpenMemoryNote)
        }
    }

    // MARK: - Inline Rename Helpers

    private func beginRename() {
        guard let session = currentSession else { return }
        renameDraft = session.title.trimmingCharacters(in: .whitespacesAndNewlines)
        isRenaming = true
        Task { @MainActor in
            titleFieldFocused = true
        }
    }

    private func commitRename() {
        guard isRenaming else { return }
        isRenaming = false
        titleFieldFocused = false
        guard let session = currentSession, let onRenameSession else { return }
        let trimmed = renameDraft.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, trimmed != session.title.trimmingCharacters(in: .whitespacesAndNewlines) else {
            return
        }
        onRenameSession(session.sessionId, trimmed)
    }

    private func cancelRename() {
        isRenaming = false
        titleFieldFocused = false
    }

    private func taskBadgeColors(_ tone: String) -> (bg: Color, fg: Color) {
        switch tone {
        case "yellow": return (FachuanColor.statusYellowBg, FachuanColor.statusYellowFg)
        case "blue": return (FachuanColor.statusBlueBg, FachuanColor.statusBlueFg)
        case "green": return (FachuanColor.statusGreenBg, FachuanColor.statusGreenFg)
        case "red": return (FachuanColor.statusRedBg, FachuanColor.statusRedFg)
        default: return (FachuanColor.muted, FachuanColor.mutedForeground)
        }
    }
}

// MARK: - Clean 28x28 Hover-Tinted Icon Controls

private struct HeaderIconButton: View {
    let systemName: String
    let helpText: String
    let accessibilityLabel: String
    let action: () -> Void

    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var isHovered = false

    var body: some View {
        Button(action: action) {
            Image(systemName: systemName)
                .font(FachuanType.small)
                .foregroundStyle(isHovered ? FachuanColor.foreground : FachuanColor.mutedForeground)
                .frame(width: 28, height: 28)
                .background(
                    isHovered ? FachuanColor.sidebarHover : Color.clear,
                    in: RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
                )
                .contentShape(Rectangle())
                .accessibilityHidden(true)
        }
        .buttonStyle(.plain)
        #if os(macOS)
        .onHover { isHovered = $0 }
        .animation(FachuanMotion.animation(.easeOut(duration: 0.12), reduceMotion: reduceMotion), value: isHovered)
        #endif
        .help(helpText)
        .accessibilityLabel(accessibilityLabel)
    }
}

private struct HeaderIconMenu<MenuContent: View>: View {
    let systemName: String
    let helpText: String
    let accessibilityLabel: String
    @ViewBuilder let menuContent: () -> MenuContent

    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var isHovered = false

    var body: some View {
        Menu {
            menuContent()
        } label: {
            Image(systemName: systemName)
                .font(FachuanType.small)
                .foregroundStyle(isHovered ? FachuanColor.foreground : FachuanColor.mutedForeground)
                .frame(width: 28, height: 28)
                .background(
                    isHovered ? FachuanColor.sidebarHover : Color.clear,
                    in: RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
                )
                .contentShape(Rectangle())
                .accessibilityHidden(true)
        }
        #if os(macOS)
        .menuStyle(.borderlessButton)
        .menuIndicator(.hidden)
        .onHover { isHovered = $0 }
        .animation(FachuanMotion.animation(.easeOut(duration: 0.12), reduceMotion: reduceMotion), value: isHovered)
        #endif
        .fixedSize()
        .help(helpText)
        .accessibilityLabel(accessibilityLabel)
    }
}
