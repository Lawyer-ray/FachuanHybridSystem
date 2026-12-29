// BotChatView 顶栏装配、取消排队回执、界面动作横幅与错误/重试提示条。
import Foundation
import SwiftUI
import FachuanKit

extension BotChatView {
    /// 有业务归属、已有会话或正在生成时才显示；Agent / 模型 / 思考强度 / 上下文
    /// 都在输入区底栏，顶栏只保留会话身份与导出。
    var showsTopBar: Bool {
        currentScope != nil || currentSession != nil || isStreaming || !messages.isEmpty
    }

    var topBar: some View {
        VStack(spacing: 0) {
            EquatableChatHeaderContainer(
                currentSession: currentSession,
                currentScope: currentScope,
                scopeContextText: scopeContextText,
                scopeWebPath: scopeWebPath,
                isCurrentTask: isCurrentTask,
                isStreaming: isStreaming,
                hasMessages: !messages.isEmpty,
                cancelAction: topBarCancelAction,
                isCancellingTask: currentSessionId.map { cancellingTaskSessionIds.contains($0) } ?? false,
                bots: bots,
                hasReviewSynthesis: reviewSynthesis != nil,
                hasRenameAction: onRenameSession != nil,
                hasCancelTaskAction: onCancelTask != nil,
                hasCaseContextAction: onOpenCaseContext != nil,
                hasOpenInWebAction: onOpenInWeb != nil,
                hasSelectBotAction: onSelectBot != nil,
                onRenameSession: onRenameSession,
                onCancelTask: onCancelTask.map { handler in { runCancelTask(handler) } },
                onOpenFind: {
                    #if os(macOS)
                    openFindOverlay()
                    #else
                    showFind = true
                    #endif
                },
                onOpenCaseContext: onOpenCaseContext,
                onOpenInWeb: onOpenInWeb,
                onSelectBot: onSelectBot,
                onOpenMultiLane: { showMultiLane = true },
                onOpenReviewSynthesis: { showReviewSynthesis = true },
                onOpenMemoryNote: {
                    memoryDraft = MemoryNoteDraft(
                        content: "",
                        target: memoryTargets.first(where: \.isValid),
                        sessionID: currentSessionId,
                        kind: .inference,
                        classification: .teamCaseNote
                    )
                    memoryRetainReason = nil
                    showMemoryNote = true
                },
                onExport: { format, includeThinking, includeTools, jsonMode in
                    exportSession(
                        format: format,
                        includeThinking: includeThinking,
                        includeTools: includeTools,
                        jsonMode: jsonMode
                    )
                },
                onCopySession: { markdown, includeThinking, includeTools in
                    copySession(
                        markdown: markdown,
                        includeThinking: includeThinking,
                        includeTools: includeTools
                    )
                }
            )
            .equatable()
            PseudonymStatusBadgeHost()
            DeviceToolApprovalHostView()
            RuntimeActivityStatusHostView()
        }
    }

    private var isCurrentTask: Bool { currentSession?.origin == "task" }

    private var currentSession: AgentSession? {
        guard let currentSessionId else { return nil }
        return sessions.first { $0.sessionId == currentSessionId }
    }

    /// C13：顶栏取消动作与任务中心同一判定：排队中给「取消排队」，运行中只提示不支持强停。
    private var topBarCancelAction: TaskCancelTopBarModel.Action {
        TaskCancelTopBarModel.action(
            taskState: currentSession?.taskState,
            isTaskSession: isCurrentTask,
            isCancelling: currentSessionId.map { cancellingTaskSessionIds.contains($0) } ?? false
        )
    }

    var visibleTaskCancelNotice: TaskCancelTopBarModel.Notice? {
        guard let sessionId = currentSessionId else { return nil }
        return TaskCancelTopBarModel.visibleNotice(currentSessionId: sessionId, notice: taskCancelNotices[sessionId])
    }

    /// 顶栏取消排队回执行：文案、语气、是否需要「重新同步」全部取任务中心同一份纯模型。
    func taskCancelNoticeView(_ notice: TaskCancelTopBarModel.Notice) -> some View {
        let isFailure = notice.tone == .failure
        let canResync = notice.needsResync && onTaskCenterResync != nil
        return HStack(spacing: FachuanSpacing.xs) {
            Image(systemName: isFailure ? "exclamationmark.triangle" : "info.circle")
                .font(FachuanType.micro)
                .accessibilityHidden(true)
            Text(TaskCancelTopBarModel.displayText(for: notice, canResync: canResync))
                .font(FachuanType.meta)
                .lineLimit(2)
                .accessibilityIdentifier("bot.topBar.cancelFeedback")
            Spacer(minLength: 0)
            if canResync, let onTaskCenterResync {
                Button("重新同步") {
                    // MF-1：重新同步后立即清掉失败回执，避免红条与「重新同步」文案残留到手动关闭。
                    taskCancelNotices[notice.sessionId] = nil
                    onTaskCenterResync()
                }
                .font(FachuanType.meta)
                .buttonStyle(.plain)
                .accessibilityIdentifier("bot.topBar.cancelResync")
            }
            Button {
                taskCancelNotices[notice.sessionId] = nil
            } label: {
                Image(systemName: "xmark")
                    .font(FachuanType.micro)
                    .accessibilityHidden(true)
            }
            .buttonStyle(.plain)
            .accessibilityLabel("关闭取消回执")
        }
        .foregroundStyle(isFailure ? FachuanColor.statusRedFg : FachuanColor.statusBlueFg)
        .padding(.horizontal, FachuanSpacing.lg)
        .padding(.vertical, FachuanSpacing.xs)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(isFailure ? FachuanColor.statusRedBg : FachuanColor.statusBlueBg)
    }

    /// C13：走与任务中心相同的回执链路（`TaskCancelOutcome` → `TaskCenterModel.cancelFeedback`）。
    /// 请求中禁用按钮显示「取消中…」；回执按会话归属展示，成功 3 秒自动收起，失败保留到重新同步/关闭。
    private func runCancelTask(_ cancel: @escaping (String) async -> TaskCancelOutcome) {
        guard let sessionId = currentSessionId, !cancellingTaskSessionIds.contains(sessionId) else { return }
        cancellingTaskSessionIds.insert(sessionId)
        taskCancelNotices[sessionId] = nil
        Task { @MainActor in
            let outcome = await cancel(sessionId)
            cancellingTaskSessionIds.remove(sessionId)
            let notice = TaskCancelTopBarModel.notice(sessionId: sessionId, outcome: outcome)
            taskCancelNotices[sessionId] = notice
            if let delay = notice.autoDismissAfter {
                try? await Task.sleep(for: delay)
                if taskCancelNotices[sessionId] == notice {
                    taskCancelNotices[sessionId] = nil
                }
            }
        }
    }

    /// 「本委托 · 项目名」/「本案 · 案件名」；任务式会话没业务范围时退回会话标题。
    var scopeContextText: String {
        if let scope = currentScope, scope.kind != .chat {
            let unit = scope.kind == .caseGroup ? "本案" : "本委托"
            let fallback = scope.kind == .caseGroup
                ? "案件 #\(scope.refId ?? 0)"
                : "项目 #\(scope.refId ?? 0)"
            return "\(unit) · \(scope.title.isEmpty ? fallback : scope.title)"
        }
        let title = currentSession?.title ?? ""
        return title.isEmpty ? "任务会话" : "任务 · \(title)"
    }

    /// 仅在已绑定案件/委托时返回的归属文案（供输入框顶部状态条展示；通用对话返回 nil）。
    var activeScopeTitle: String? {
        guard let scope = currentScope, scope.kind != .chat else { return nil }
        return scopeContextText
    }

    /// 动作名 → 中文名；未知动作原样回落（「AI 操作了 ui_xxx」比一行空白更可诊断）。
    public static func uiActionLabel(_ action: String) -> String {
        switch action {
        case "ui_navigate": return "跳转页面"
        case "ui_copilot_open": return "打开助手"
        default: return action
        }
    }

    /// 动作执行态 → 文案；ok 只说完成，其余带动作名。
    public static func uiActionBannerText(action: String, state: String) -> String {
        switch state {
        case "ok": return "AI 已完成"
        case "error": return "AI 操作失败：\(uiActionLabel(action))"
        case "aborted": return "AI 操作已取消：\(uiActionLabel(action))"
        default: return "AI 正在操作：\(uiActionLabel(action))"
        }
    }

    func uiActionBannerView(_ banner: (action: String, state: String)) -> some View {
        let tone: (bg: Color, fg: Color) = banner.state == "error"
            ? (FachuanColor.statusRedBg, FachuanColor.statusRedFg)
            : (FachuanColor.statusBlueBg, FachuanColor.statusBlueFg)
        return HStack(spacing: FachuanSpacing.xs) {
            Image(systemName: banner.state == "error" ? "exclamationmark.triangle" : "wand.and.stars")
                .font(FachuanType.micro)
                .accessibilityHidden(true)
            Text(Self.uiActionBannerText(action: banner.action, state: banner.state))
                .font(FachuanType.meta)
                .lineLimit(1)
            Spacer(minLength: 0)
            if banner.state == "error", let onOpenInWeb {
                Button("在 Web 标签打开") {
                    onOpenInWeb(uiActionPath ?? scopeWebPath ?? "/")
                }
                .font(FachuanType.micro.weight(.medium))
                .buttonStyle(.bordered)
                .controlSize(.mini)
            }
        }
        .foregroundStyle(tone.fg)
        .padding(.horizontal, FachuanSpacing.lg)
        .padding(.vertical, 4)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(tone.bg)
    }

    func errorBanner(_ message: String) -> some View {
        let banner = ErrorDisclosure.banner(message: message, lastErrorDetail: lastErrorDetail)
        return HStack(alignment: .top, spacing: FachuanSpacing.xs) {
            Image(systemName: "exclamationmark.triangle")
                .font(FachuanType.micro)
                .accessibilityHidden(true)
            ErrorBannerMessageView(banner: banner).id(banner.copyText)
            Spacer(minLength: 0)
            if let status = input.status, status.canRetry, let onRetry {
                retryButton(status, onRetry)
                    .font(FachuanType.meta)
                    .buttonStyle(.plain)
            }
            if let onDismissError {
                Button(action: onDismissError) {
                    Image(systemName: "xmark")
                        .font(FachuanType.micro)
                        .accessibilityHidden(true)
                }
                .buttonStyle(.plain)
                .accessibilityLabel("关闭错误提示")
            }
        }
        .foregroundStyle(FachuanColor.statusRedFg)
        .padding(.horizontal, FachuanSpacing.lg)
        .padding(.vertical, FachuanSpacing.xs)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(FachuanColor.statusRedBg)
    }

    /// 错误横幅的重试只指向原失败操作（`RunStatus.id`），不重发当前草稿；冷却期内禁用倒计时。
    @ViewBuilder
    private func retryButton(_ status: RunStatus, _ onRetry: @escaping (UUID) -> Void) -> some View {
        if let deadline = status.retryAfter, deadline > Date() {
            TimelineView(.periodic(from: .now, by: 1)) { context in
                let remaining = deadline.timeIntervalSince(context.date)
                if remaining > 0 {
                    Text("\(Int(ceil(remaining))) 秒后可重试")
                        .monospacedDigit()
                        .foregroundStyle(FachuanColor.mutedForeground)
                } else {
                    Button("重试") { onRetry(status.id) }
                }
            }
        } else {
            Button("重试") { onRetry(status.id) }
                .disabled(input.submitting || status.blocksSend)
                .accessibilityIdentifier("bot.error.retry")
        }
    }

    func attachmentNoticeRow(_ notice: String) -> some View {
        HStack(spacing: FachuanSpacing.xs) {
            Image(systemName: "exclamationmark.triangle")
                .font(FachuanType.micro)
                .accessibilityHidden(true)
            Text(notice)
                .font(FachuanType.meta)
                .lineLimit(2)
            Spacer(minLength: 0)
            Button {
                attachmentNotice = nil
            } label: {
                Image(systemName: "xmark")
                    .font(FachuanType.micro)
                    .accessibilityHidden(true)
            }
            .buttonStyle(.plain)
            .accessibilityLabel("关闭附件提示")
        }
        .foregroundStyle(FachuanColor.statusYellowFg)
        .padding(.horizontal, FachuanSpacing.lg)
        .padding(.vertical, 4)
    }
}

/// 错误横幅正文：主标题常驻，详情默认折叠；点「详情」才展开，并出现「复制」（headline + detail）。
private struct ErrorBannerMessageView: View {
    let banner: ErrorDisclosure.Banner
    @State private var showDetails = false

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(banner.headline)
                .font(FachuanType.small)
                .lineLimit(2)
                .accessibilityIdentifier("bot.error.headline")
            if let detail = banner.detail {
                HStack(spacing: FachuanSpacing.sm) {
                    Button {
                        showDetails.toggle()
                    } label: {
                        Text(showDetails ? "收起详情" : "详情")
                    }
                    .buttonStyle(.plain)
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .accessibilityIdentifier("bot.error.details")
                    Button {
                        fachuanCopy(banner.copyText)
                    } label: {
                        Text("复制")
                    }
                    .buttonStyle(.plain)
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .accessibilityIdentifier("bot.error.copy")
                }
                if showDetails {
                    Text(detail)
                        .font(FachuanType.micro)
                        .lineLimit(4)
                        .fixedSize(horizontal: false, vertical: true)
                        .textSelection(.enabled)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .accessibilityIdentifier("bot.error.detail")
                }
            }
        }
    }
}

/// 顶栏 Equatable 边界：流式每 33ms 推进正文增量时，顶栏显示字段完全不变，直接跳过 `ChatHeaderBar` 子树重算。
private struct EquatableChatHeaderContainer: View, Equatable {
    let currentSession: AgentSession?
    let currentScope: SessionScope?
    let scopeContextText: String
    let scopeWebPath: String?
    let isCurrentTask: Bool
    let isStreaming: Bool
    let hasMessages: Bool
    let cancelAction: TaskCancelTopBarModel.Action
    let isCancellingTask: Bool
    let bots: [AgentBotSummary]
    let hasReviewSynthesis: Bool
    let hasRenameAction: Bool
    let hasCancelTaskAction: Bool
    let hasCaseContextAction: Bool
    let hasOpenInWebAction: Bool
    let hasSelectBotAction: Bool

    let onRenameSession: ((String, String) -> Void)?
    let onCancelTask: (() -> Void)?
    let onOpenFind: () -> Void
    let onOpenCaseContext: (() -> Void)?
    let onOpenInWeb: ((String) -> Void)?
    let onSelectBot: ((AgentBotSummary) -> Void)?
    let onOpenMultiLane: () -> Void
    let onOpenReviewSynthesis: () -> Void
    let onOpenMemoryNote: () -> Void
    let onExport: (_ format: SessionExportFormat, _ includeThinking: Bool, _ includeTools: Bool, _ jsonMode: SessionJSONExportMode) -> Void
    let onCopySession: (_ markdown: Bool, _ includeThinking: Bool, _ includeTools: Bool) -> Void

    nonisolated static func == (lhs: EquatableChatHeaderContainer, rhs: EquatableChatHeaderContainer) -> Bool {
        lhs.currentSession == rhs.currentSession
            && lhs.currentScope == rhs.currentScope
            && lhs.scopeContextText == rhs.scopeContextText
            && lhs.scopeWebPath == rhs.scopeWebPath
            && lhs.isCurrentTask == rhs.isCurrentTask
            && lhs.isStreaming == rhs.isStreaming
            && lhs.hasMessages == rhs.hasMessages
            && lhs.cancelAction == rhs.cancelAction
            && lhs.isCancellingTask == rhs.isCancellingTask
            && lhs.bots == rhs.bots
            && lhs.hasReviewSynthesis == rhs.hasReviewSynthesis
            && lhs.hasRenameAction == rhs.hasRenameAction
            && lhs.hasCancelTaskAction == rhs.hasCancelTaskAction
            && lhs.hasCaseContextAction == rhs.hasCaseContextAction
            && lhs.hasOpenInWebAction == rhs.hasOpenInWebAction
            && lhs.hasSelectBotAction == rhs.hasSelectBotAction
    }

    var body: some View {
        ChatHeaderBar(
            currentSession: currentSession,
            currentScope: currentScope,
            scopeContextText: scopeContextText,
            scopeWebPath: scopeWebPath,
            isCurrentTask: isCurrentTask,
            isStreaming: isStreaming,
            hasMessages: hasMessages,
            cancelAction: cancelAction,
            isCancellingTask: isCancellingTask,
            bots: bots,
            hasReviewSynthesis: hasReviewSynthesis,
            onRenameSession: onRenameSession,
            onCancelTask: onCancelTask,
            onOpenFind: onOpenFind,
            onOpenCaseContext: onOpenCaseContext,
            onOpenInWeb: onOpenInWeb,
            onSelectBot: onSelectBot,
            onOpenMultiLane: onOpenMultiLane,
            onOpenReviewSynthesis: onOpenReviewSynthesis,
            onOpenMemoryNote: onOpenMemoryNote,
            onExport: onExport,
            onCopySession: onCopySession
        )
    }
}

/// MAC-15：端侧 Local MCP 确认条宿主（`DeviceToolApprovalCenter.shared` 有待确认请求时展示最靠前一条）。
/// 隐私锁激活时确认条隐藏（`DeviceToolApprovalPresentation.isVisible == false`），中心另按拒绝兜底回执。
@MainActor
private struct DeviceToolApprovalHostView: View {
    @Environment(\.fachuanPrivacyShielded) private var environmentPrivacyShielded

    var body: some View {
        let center = DeviceToolApprovalCenter.shared
        let isLocked = environmentPrivacyShielded
            || FachuanFilePreviewAccess.isPrivacyShielded()
            || center.isPrivacyLocked()
        if let item = center.current {
            let presentation = DeviceToolApprovalPresentation(
                request: item.request,
                scopeName: item.scopeName,
                isPrivacyLocked: isLocked
            )
            if presentation.isVisible {
                DeviceToolApprovalBar(
                    presentation: presentation,
                    onAllow: { center.decide(callId: item.callId, resolution: .allowOnce) },
                    onDeny: { center.decide(callId: item.callId, resolution: .deny) }
                )
                .padding(.horizontal, FachuanSpacing.lg)
                .padding(.top, FachuanSpacing.xs)
                .frame(maxWidth: .infinity, alignment: .leading)
            }
        }
    }
}
