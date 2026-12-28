// 全局任务中心（静谧编辑风，与「技能与 MCP」统一视觉体系）：
// - 居中 740pt 阅读宽 + 精致返回链接 + 标题与同步回执 + 柔和分段标签条（彻底告别原生蓝块与通栏表格感）；
// - 支持按「待处理 / 运行中 / 已结束」与案件筛选；点入回原会话，取消排队只展示服务端回执结果。
import Foundation
import SwiftUI
import FachuanKit

/// 任务中心待办行「审批 / 回答」的处理回调载体。
/// 由 `BotChatView` 在根布局注入环境，macOS 右侧画布的 `TaskCenterView` 与 iOS sheet 都能拿到。
public struct TaskCenterPendingOpenHandler: @unchecked Sendable {
    public let open: (PendingKind, String, String?) -> Void

    public init(open: @escaping (PendingKind, String, String?) -> Void) {
        self.open = open
    }
}

private struct TaskCenterPendingOpenKey: EnvironmentKey {
    static let defaultValue: TaskCenterPendingOpenHandler? = nil
}
public extension EnvironmentValues {
    var taskCenterPendingOpen: TaskCenterPendingOpenHandler? {
        get { self[TaskCenterPendingOpenKey.self] }
        set { self[TaskCenterPendingOpenKey.self] = newValue }
    }
}
public struct TaskCenterView: View {
    public let tasks: [TaskItem]
    public let pendingEntries: [PendingEntry]
    public let backgroundById: [String: BackgroundOut]
    public let synthesisJobs: [SynthesisTaskCenterRegistration]
    public let sessionScopes: [String: SessionScope]
    public let onOpenSession: (String) -> Void
    public let onResync: () -> Void
    public let isResyncing: Bool
    public let onCancelTask: ((String) async -> TaskCancelOutcome)?
    public let wechatIntakeRecords: [WeChatIntakeRecord]
    public let wechatIntakeTotal: Int?
    public let onAskAboutIntake: ((WeChatIntakeRecord) -> Void)?
    public let onOpenIntakeInWeb: ((WeChatIntakeRecord) -> Void)?
    public let onOpenPending: ((PendingKind, String, String?) -> Void)?
    public let onClose: (() -> Void)?

    @State private var category: TaskCenterCategory = .pending
    @State private var selectedCaseId: Int?
    @State private var cancelFeedback: [String: TaskCenterCancelFeedback] = [:]
    @State private var cancelling: Set<String> = []
    @State var intakeExpanded = false
    @State var showIntake = true
    @State private var keyboardSelectedEntryId: String?
    /// 本 sheet 内完成过一次同步的时刻；仅用于头部「已同步 HH:mm」回执。
    @State private var lastSyncedAt: Date?
    @State private var isBackHovered = false
    @State private var isResyncHovered = false
    @State private var hoveredEntryID: String?
    @Environment(\.taskCenterPendingOpen) private var pendingOpenHandler
    @Environment(\.colorScheme) var colorScheme
    @Environment(\.accessibilityReduceMotion) var reduceMotion

    public init(
        tasks: [TaskItem],
        pendingEntries: [PendingEntry],
        backgroundById: [String: BackgroundOut],
        synthesisJobs: [SynthesisTaskCenterRegistration] = [],
        sessionScopes: [String: SessionScope] = [:],
        onOpenSession: @escaping (String) -> Void,
        onResync: @escaping () -> Void = {},
        isResyncing: Bool = false,
        onCancelTask: ((String) async -> TaskCancelOutcome)? = nil,
        wechatIntakeRecords: [WeChatIntakeRecord] = [],
        wechatIntakeTotal: Int? = nil,
        onAskAboutIntake: ((WeChatIntakeRecord) -> Void)? = nil,
        onOpenIntakeInWeb: ((WeChatIntakeRecord) -> Void)? = nil,
        onOpenPending: ((PendingKind, String, String?) -> Void)? = nil,
        onClose: (() -> Void)? = nil
    ) {
        self.tasks = tasks
        self.pendingEntries = pendingEntries
        self.backgroundById = backgroundById
        self.synthesisJobs = synthesisJobs
        self.sessionScopes = sessionScopes
        self.onOpenSession = onOpenSession
        self.onResync = onResync
        self.isResyncing = isResyncing
        self.onCancelTask = onCancelTask
        self.wechatIntakeRecords = wechatIntakeRecords
        self.wechatIntakeTotal = wechatIntakeTotal
        self.onAskAboutIntake = onAskAboutIntake
        self.onOpenIntakeInWeb = onOpenIntakeInWeb
        self.onOpenPending = onOpenPending
        self.onClose = onClose
    }

    private var isEmbedded: Bool { onClose != nil }
    private var model: TaskCenterModel {
        TaskCenterModel(
            tasks: tasks,
            pendingEntries: pendingEntries,
            backgroundById: backgroundById,
            synthesisJobs: synthesisJobs,
            sessionScopes: sessionScopes
        )
    }

    public var body: some View {
        let model = self.model
        let entries = model.entries(in: category, caseId: selectedCaseId)

        ScrollView {
            VStack(alignment: .leading, spacing: 22) {
                headerBlock(model)

                if entries.isEmpty {
                    emptyStateCard(
                        model.emptyStateText(for: category, caseId: selectedCaseId),
                        action: model.emptyStateAction(for: category, caseId: selectedCaseId)
                    )
                } else {
                    VStack(alignment: .leading, spacing: 10) {
                        ForEach(entries) { entry in
                            taskCard(entry)
                        }
                    }
                }

                if !wechatIntakeRecords.isEmpty {
                    wechatIntakeSection
                        .padding(.top, 2)
                }
            }
            .frame(maxWidth: 740, alignment: .leading)
            .padding(.horizontal, isEmbedded ? 44 : FachuanSpacing.lg)
            .padding(.top, isEmbedded ? 32 : FachuanSpacing.lg)
            .padding(.bottom, 52)
            .frame(maxWidth: .infinity, alignment: .center)
        }
        .scrollIndicators(.never)
        .background(FachuanColor.background.ignoresSafeArea())
        .onChange(of: model.caseOptions.map(\.id)) { _, ids in
            if let selectedCaseId, !ids.contains(selectedCaseId) {
                self.selectedCaseId = nil
            }
        }
        .onChange(of: isResyncing) { wasResyncing, nowResyncing in
            if wasResyncing && !nowResyncing {
                lastSyncedAt = Date()
            }
        }
        .fachuanTaskCenterKeyboardTriage(entries: entries, selectedEntryID: $keyboardSelectedEntryId) { entry in
            if entry.canOpenSession, let sessionId = entry.sessionId { onOpenSession(sessionId) }
        }
    }

    // MARK: - Editorial Header + Refined Segmented Tabs

    private func headerBlock(_ model: TaskCenterModel) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            if let onClose {
                Button(action: onClose) {
                    HStack(spacing: 5) {
                        Image(systemName: "arrow.left")
                            .font(.system(size: 11, weight: .medium))
                            .accessibilityHidden(true)
                        Text("返回对话")
                            .fachuanFont(.small, weight: .medium)
                    }
                    .foregroundStyle(isBackHovered ? FachuanColor.foreground : FachuanColor.mutedForeground)
                    .padding(.horizontal, 8)
                    .padding(.vertical, 4)
                    .background(
                        isBackHovered ? FachuanColor.muted : Color.clear,
                        in: RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
                    )
                    .contentShape(RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous))
                }
                .buttonStyle(.plain)
                .fachuanInteractivePointer()
                .padding(.leading, -8)
                #if os(macOS)
                .onHover { isBackHovered = $0 }
                .animation(FachuanMotion.animation(.easeOut(duration: 0.12), reduceMotion: reduceMotion), value: isBackHovered)
                #endif
                .help("返回当前对话（Esc）")
            }

            HStack(alignment: .center, spacing: 12) {
                Text("任务中心")
                    .fachuanFont(isEmbedded ? .hero : .title, weight: .semibold)
                    .foregroundStyle(FachuanColor.foreground)

                Spacer(minLength: 12)

                if let lastSyncedAt, !isResyncing {
                    Text("已同步 \(clockText(lastSyncedAt))")
                        .fachuanFont(.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .monospacedDigit()
                        .accessibilityIdentifier("taskCenter.lastSynced")
                }

                Button {
                    resync(clearing: nil)
                } label: {
                    HStack(spacing: 5) {
                        if isResyncing {
                            ProgressView().controlSize(.mini)
                        } else {
                            Image(systemName: "arrow.clockwise")
                                .font(.system(size: 11, weight: .medium))
                                .accessibilityHidden(true)
                        }
                        Text(isResyncing ? "同步中…" : "重新同步")
                            .fachuanFont(.small, weight: .medium)
                    }
                    .foregroundStyle(FachuanColor.foreground)
                    .padding(.horizontal, 12)
                    .frame(height: 30)
                    .background(
                        isResyncHovered ? FachuanColor.secondary : FachuanColor.card,
                        in: RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous)
                    )
                    .overlay(
                        RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous)
                            .strokeBorder(
                                isResyncHovered ? FachuanColor.borderStrong.opacity(0.55) : FachuanColor.border,
                                lineWidth: 0.75
                            )
                    )
                }
                .buttonStyle(.plain)
                .disabled(isResyncing)
                .fachuanInteractivePointer()
                #if os(macOS)
                .onHover { isResyncHovered = $0 }
                #endif
                .accessibilityLabel(isResyncing ? "同步中" : "重新同步")
                .accessibilityIdentifier("taskCenter.resync")
            }

            HStack(spacing: 12) {
                categoryTabBar(model)
                Spacer(minLength: 8)
                caseFilterChip(model)
            }

            Text("集中查看待审批确认、正在后台运行的任务，以及微信来件自动入卷记录。")
                .fachuanFont(.body)
                .foregroundStyle(FachuanColor.mutedForeground)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    private func categoryTabBar(_ model: TaskCenterModel) -> some View {
        HStack(spacing: 4) {
            ForEach(TaskCenterCategory.allCases) { item in
                let selected = category == item
                let count = model.count(in: item, caseId: selectedCaseId)
                Button {
                    FachuanMotion.run(reduceMotion: reduceMotion, animation: .easeOut(duration: 0.14)) {
                        category = item
                    }
                } label: {
                    HStack(spacing: 6) {
                        Text(item.title)
                            .fachuanFont(.small, weight: selected ? .semibold : .medium)
                        Text("\(count)")
                            .fachuanFont(.micro, weight: .medium)
                            .monospacedDigit()
                            .foregroundStyle(badgeForeground(item: item, count: count, selected: selected))
                            .padding(.horizontal, 6)
                            .padding(.vertical, 1)
                            .background(badgeBackground(item: item, count: count, selected: selected), in: Capsule())
                    }
                    .foregroundStyle(selected ? FachuanColor.foreground : FachuanColor.mutedForeground)
                    .padding(.horizontal, 12)
                    .frame(height: 30)
                    .background(
                        selected ? FachuanColor.card : Color.clear,
                        in: RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous)
                    )
                    .shadow(color: Color.black.opacity(selected ? (colorScheme == .dark ? 0.25 : 0.06) : 0), radius: 3, y: 1)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .fachuanInteractivePointer()
            }
        }
        .padding(3)
        .background(FachuanColor.muted.opacity(0.75), in: RoundedRectangle(cornerRadius: FachuanRadius.card + 2, style: .continuous))
        .accessibilityIdentifier("taskCenter.category")
    }

    private func badgeForeground(item: TaskCenterCategory, count: Int, selected: Bool) -> Color {
        if count > 0 && item == .pending { return FachuanColor.statusYellowFg }
        if count > 0 && item == .running { return FachuanColor.statusBlueFg }
        return selected ? FachuanColor.foreground.opacity(0.75) : FachuanColor.mutedForeground
    }

    private func badgeBackground(item: TaskCenterCategory, count: Int, selected: Bool) -> Color {
        if count > 0 && item == .pending { return FachuanColor.statusYellowBg }
        if count > 0 && item == .running { return FachuanColor.statusBlueBg }
        return selected ? FachuanColor.muted : FachuanColor.background.opacity(0.7)
    }

    private func caseFilterChip(_ model: TaskCenterModel) -> some View {
        let selectedTitle: String
        if let selectedCaseId, let option = model.caseOptions.first(where: { $0.id == selectedCaseId }) {
            selectedTitle = option.title
        } else if let selectedCaseId {
            selectedTitle = "案件 #\(selectedCaseId)"
        } else {
            selectedTitle = "全部案件"
        }
        let isFiltered = selectedCaseId != nil
        return Menu {
            Button("全部案件") { selectedCaseId = nil }
            if !model.caseOptions.isEmpty {
                Divider()
                ForEach(model.caseOptions) { option in
                    Button(option.title) { selectedCaseId = option.id }
                }
            }
        } label: {
            HStack(spacing: 6) {
                Image(systemName: "line.3.horizontal.decrease")
                    .font(.system(size: 11, weight: .medium))
                    .accessibilityHidden(true)
                Text(selectedTitle)
                    .fachuanFont(.small, weight: isFiltered ? .medium : .regular)
                    .lineLimit(1)
                Image(systemName: "chevron.down")
                    .font(.system(size: 9, weight: .semibold))
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .accessibilityHidden(true)
            }
            .foregroundStyle(isFiltered ? FachuanColor.foreground : FachuanColor.mutedForeground)
            .padding(.horizontal, 11)
            .frame(height: 30)
            .background(
                isFiltered ? FachuanColor.muted : FachuanColor.card.opacity(colorScheme == .dark ? 0.65 : 0.90),
                in: Capsule()
            )
            .overlay(
                Capsule().strokeBorder(FachuanColor.border.opacity(0.85), lineWidth: 0.75)
            )
        }
        .menuStyle(.borderlessButton)
        .fixedSize()
        .accessibilityLabel("按案件筛选：\(selectedTitle)")
    }

    // MARK: - Balanced Empty State Card

    private func emptyStateCard(_ text: String, action: TaskCenterEmptyAction) -> some View {
        VStack(spacing: 10) {
            ZStack {
                Circle()
                    .fill(FachuanColor.muted)
                    .frame(width: 42, height: 42)
                Image(systemName: emptyIconName)
                    .font(.system(size: 16, weight: .regular))
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .accessibilityHidden(true)
            }
            Text(text)
                .fachuanFont(.lead, weight: .medium)
                .foregroundStyle(FachuanColor.foreground)
            Text(emptyDetailText)
                .fachuanFont(.small)
                .foregroundStyle(FachuanColor.mutedForeground)
                .multilineTextAlignment(.center)
                .frame(maxWidth: 380)

            Button {
                switch action {
                case .resync:
                    resync(clearing: nil)
                case .clearCaseFilter:
                    selectedCaseId = nil
                }
            } label: {
                Text(action.title)
                    .fachuanFont(.small, weight: .medium)
                    .foregroundStyle(FachuanColor.foreground)
                    .padding(.horizontal, 14)
                    .frame(height: 30)
                    .background(FachuanColor.card, in: Capsule())
                    .overlay(Capsule().strokeBorder(FachuanColor.border, lineWidth: 0.75))
            }
            .buttonStyle(.plain)
            .fachuanInteractivePointer()
            .padding(.top, 2)
            .accessibilityIdentifier("taskCenter.emptyState.action")
        }
        .frame(maxWidth: .infinity)
        .padding(.vertical, 32)
        .padding(.horizontal, 24)
        .background(
            FachuanColor.card.opacity(colorScheme == .dark ? 0.50 : 0.72),
            in: RoundedRectangle(cornerRadius: FachuanRadius.panel, style: .continuous)
        )
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.panel, style: .continuous)
                .strokeBorder(FachuanColor.borderLight, lineWidth: 0.75)
        )
    }

    private var emptyIconName: String {
        switch category {
        case .pending: return "checkmark.circle"
        case .running: return "clock"
        case .ended: return "tray"
        }
    }

    private var emptyDetailText: String {
        if selectedCaseId != nil {
            return "当前筛选的案件下没有相关记录，可以切换回「全部案件」查看。"
        }
        switch category {
        case .pending: return "所有需要人工审批或回答的事项都会第一时间出现在这里。"
        case .running: return "后台研究、文书生成或断线续跑任务会在此实时显示进度。"
        case .ended: return "最近完成的后台任务记录会汇总在这里，方便随时回溯。"
        }
    }

    // MARK: - Task Card

    private func taskCard(_ entry: TaskCenterEntry) -> some View {
        let isHovered = hoveredEntryID == entry.id
        let isKeyboardSelected = keyboardSelectedEntryId == entry.id
        return VStack(alignment: .leading, spacing: 10) {
            Button {
                if let sessionId = entry.sessionId, !sessionId.isEmpty {
                    onOpenSession(sessionId)
                }
            } label: {
                VStack(alignment: .leading, spacing: 7) {
                    HStack(spacing: 6) {
                        metaTag(entry.scopeText)
                        metaTag(entry.typeText)
                        Spacer(minLength: 0)
                        statusBadge(entry)
                    }
                    Text(entry.title)
                        .fachuanFont(.lead, weight: .medium)
                        .foregroundStyle(FachuanColor.foreground)
                        .lineLimit(2)
                        .multilineTextAlignment(.leading)
                    Text("下一步：\(entry.nextStepText)")
                        .fachuanFont(.small)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .multilineTextAlignment(.leading)
                    if let reason = entry.failureReason, !reason.isEmpty {
                        Text("失败原因：\(reason)")
                            .fachuanFont(.micro)
                            .foregroundStyle(FachuanColor.statusRedFg)
                            .textSelection(.enabled)
                    }
                    HStack(spacing: 6) {
                        Text("更新：\(timeText(entry))")
                            .monospacedDigit()
                        Spacer(minLength: 0)
                        if entry.canOpenSession {
                            Text("打开原会话")
                            Image(systemName: "chevron.right")
                                .font(.system(size: 9, weight: .semibold))
                        }
                    }
                    .fachuanFont(.micro)
                    .foregroundStyle(FachuanColor.mutedForeground.opacity(0.85))
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityLabel("\(entry.title)，\(entry.statusText)")
            .accessibilityHint(entry.canOpenSession ? "打开原会话" : "没有可打开的原会话")

            actionRow(entry)
        }
        .padding(14)
        .background(
            FachuanColor.card.opacity(isHovered ? 1.0 : (colorScheme == .dark ? 0.65 : 0.90)),
            in: RoundedRectangle(cornerRadius: FachuanRadius.panel, style: .continuous)
        )
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.panel, style: .continuous)
                .strokeBorder(
                    isKeyboardSelected
                        ? FachuanColor.primary
                        : (entry.isFailed
                            ? FachuanColor.statusRed.opacity(0.45)
                            : (isHovered ? FachuanColor.borderStrong.opacity(0.45) : FachuanColor.border.opacity(0.85))),
                    lineWidth: isKeyboardSelected ? 1.5 : 0.75
                )
        )
        .accessibilityAddTraits(isKeyboardSelected ? [.isSelected] : [])
        #if os(macOS)
        .onHover { hovering in
            hoveredEntryID = hovering ? entry.id : (hoveredEntryID == entry.id ? nil : hoveredEntryID)
        }
        #endif
    }

    /// 显式参数优先，其次用环境注入的壳层回调（macOS 侧栏画布调用点未直接传参）。
    private var resolvedPendingOpen: ((PendingKind, String, String?) -> Void)? {
        onOpenPending ?? pendingOpenHandler?.open
    }

    private func pendingActionTitle(for entry: TaskCenterEntry) -> String? {
        guard entry.category == .pending, resolvedPendingOpen != nil, entry.statusTone == .pending else { return nil }
        switch entry.kind {
        case .approval: return "审批"
        case .question: return "回答"
        default: return nil
        }
    }

    @ViewBuilder
    private func actionRow(_ entry: TaskCenterEntry) -> some View {
        let feedback = cancelFeedback[entry.id]
        let showsResync = entry.showsResyncAction(feedback: feedback)
        let pendingTitle = pendingActionTitle(for: entry)
        if showsResync || entry.supportsCancel || feedback != nil || entry.showsRunningLockHint || pendingTitle != nil {
            VStack(alignment: .leading, spacing: 6) {
                Rectangle().fill(FachuanColor.borderLight).frame(height: 0.5)
                HStack(spacing: 8) {
                    if let pendingTitle, let resolvedPendingOpen, let itemID = pendingItemID(for: entry) {
                        Button(pendingTitle) {
                            resolvedPendingOpen(entry.kind == .approval ? .approval : .question, itemID, entry.sessionId)
                        }
                        .buttonStyle(.borderedProminent)
                        .tint(FachuanColor.primary)
                        .controlSize(.small)
                        .accessibilityIdentifier("taskCenter.pendingAction.\(entry.id)")
                    }
                    if showsResync {
                        Button("重新同步") { resync(clearing: entry.id) }
                            .buttonStyle(.bordered)
                            .controlSize(.small)
                            .disabled(isResyncing)
                            .accessibilityIdentifier("taskCenter.resync.\(entry.id)")
                    }
                    if entry.isFailed, let sessionId = entry.sessionId, !sessionId.isEmpty {
                        Button("查看") { onOpenSession(sessionId) }
                            .buttonStyle(.bordered)
                            .controlSize(.small)
                    }
                    if entry.supportsCancel, let onCancelTask,
                       let sessionId = entry.sessionId, !sessionId.isEmpty {
                        Button(cancelling.contains(entry.id) ? "取消中…" : "取消排队") {
                            cancel(entry, sessionId: sessionId, onCancelTask: onCancelTask)
                        }
                        .buttonStyle(.bordered)
                        .controlSize(.small)
                        .disabled(cancelling.contains(entry.id))
                        .accessibilityIdentifier("taskCenter.cancel.\(entry.id)")
                    } else if entry.showsRunningLockHint {
                        Label("运行中不支持强停", systemImage: "lock")
                            .fachuanFont(.micro)
                            .foregroundStyle(FachuanColor.mutedForeground)
                    }
                    Spacer(minLength: 0)
                }
                if let feedback {
                    Text(feedback.text)
                        .fachuanFont(.micro)
                        .foregroundStyle(feedback.tone == .failure ? FachuanColor.statusRedFg : FachuanColor.mutedForeground)
                        .accessibilityIdentifier("taskCenter.cancelFeedback.\(entry.id)")
                }
            }
        }
    }

    private func pendingItemID(for entry: TaskCenterEntry) -> String? {
        PendingQueueOrdering.taskCenterPendingItemID(from: entry.id)
    }

    private func cancel(_ entry: TaskCenterEntry, sessionId: String,
                        onCancelTask: @escaping (String) async -> TaskCancelOutcome) {
        guard !cancelling.contains(entry.id) else { return }
        cancelling.insert(entry.id)
        Task { @MainActor in
            let outcome = await onCancelTask(sessionId)
            cancelFeedback[entry.id] = TaskCenterModel.cancelFeedback(for: outcome)
            cancelling.remove(entry.id)
        }
    }

    private func resync(clearing entryId: String?) {
        if let entryId {
            cancelFeedback.removeValue(forKey: entryId)
        } else {
            cancelFeedback.removeAll()
        }
        onResync()
    }

    private func metaTag(_ text: String) -> some View {
        Text(text)
            .fachuanFont(.micro, weight: .medium)
            .foregroundStyle(FachuanColor.mutedForeground)
            .lineLimit(1)
            .padding(.horizontal, 7)
            .padding(.vertical, 2)
            .background(FachuanColor.muted, in: Capsule())
    }

    private func statusBadge(_ entry: TaskCenterEntry) -> some View {
        let colors = toneColors(entry.statusTone)
        return HStack(spacing: 4) {
            Circle().fill(colors.dot).frame(width: 5.5, height: 5.5)
            Text(entry.statusText)
                .fachuanFont(.micro, weight: .medium)
        }
        .foregroundStyle(colors.fg)
        .padding(.horizontal, 8)
        .padding(.vertical, 2.5)
        .background(colors.bg, in: Capsule())
        .fixedSize()
    }

    private func toneColors(_ tone: TaskCenterStatusTone) -> (bg: Color, fg: Color, dot: Color) {
        switch tone {
        case .pending: return (FachuanColor.statusYellowBg, FachuanColor.statusYellowFg, FachuanColor.statusYellow)
        case .running: return (FachuanColor.statusBlueBg, FachuanColor.statusBlueFg, FachuanColor.statusBlue)
        case .success: return (FachuanColor.statusGreenBg, FachuanColor.statusGreenFg, FachuanColor.statusGreen)
        case .failure: return (FachuanColor.statusRedBg, FachuanColor.statusRedFg, FachuanColor.statusRed)
        case .muted: return (FachuanColor.muted, FachuanColor.mutedForeground, FachuanColor.mutedForeground)
        }
    }

    private func clockText(_ date: Date) -> String {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "zh_CN")
        formatter.dateFormat = "HH:mm"
        return formatter.string(from: date)
    }

    private func timeText(_ entry: TaskCenterEntry) -> String {
        guard let raw = entry.updatedAt?.trimmingCharacters(in: .whitespacesAndNewlines), !raw.isEmpty else {
            return "时间未知"
        }
        guard let date = FachuanTime.parse(raw) else { return raw }
        return date.formatted(.dateTime.month().day().hour().minute())
    }
}
