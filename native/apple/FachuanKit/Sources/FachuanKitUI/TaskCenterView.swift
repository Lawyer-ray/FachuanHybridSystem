// 全局任务中心：按「待处理 / 运行中 / 已结束」查看 TaskMonitor 聚合出的任务与待办，
// 支持按案件筛选；点入回原会话，失败项可重新同步/查看，取消排队只展示服务端回执结果。
import Foundation
import SwiftUI
import FachuanKit

/// 任务中心待办行「审批 / 回答」的处理回调载体。
/// 由 `BotChatView` 在根布局注入环境，macOS 右侧画布的 `TaskCenterView` 与 iOS sheet 都能拿到，
/// 壳层无需修改既有 `TaskCenterView` 构造调用点。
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
    /// 当前会话综合结论 job 的客户端投影（后端 `/background` 未列综合 job，由 `SynthesisJobModel` 提供）。
    public let synthesisJobs: [SynthesisTaskCenterRegistration]
    /// 会话 ID → 已核验业务归属（来自会话列表，供范围标签 / 按案件筛选）。
    public let sessionScopes: [String: SessionScope]
    public let onOpenSession: (String) -> Void
    public let onResync: () -> Void
    /// 任务监控器是否有刷新轮在途；true 时「重新同步」进入「同步中…」busy 态（禁用 + 小 spinner）。
    public let isResyncing: Bool
    public let onCancelTask: ((String) async -> TaskCancelOutcome)?
    /// 可选：微信来件自动入卷记录（`GET /api/v1/wechat-intake/records`）。
    public let wechatIntakeRecords: [WeChatIntakeRecord]
    /// 微信来件服务端总数（nil = 未知）。
    public let wechatIntakeTotal: Int?
    public let onAskAboutIntake: ((WeChatIntakeRecord) -> Void)?
    public let onOpenIntakeInWeb: ((WeChatIntakeRecord) -> Void)?
    /// 待审批 / 待答提问行的直接处理入口：`(kind, itemID, sessionID)`，壳层切到对应会话并选中该条。
    public let onOpenPending: ((PendingKind, String, String?) -> Void)?
    /// 内嵌在 macOS 右侧画布时的返回对话回调（nil = 独立弹窗模式）。
    public let onClose: (() -> Void)?

    @State private var category: TaskCenterCategory = .pending
    @State private var selectedCaseId: Int?
    @State private var cancelFeedback: [String: TaskCenterCancelFeedback] = [:]
    @State private var cancelling: Set<String> = []
    @State private var intakeExpanded = false
    @State private var showIntake = true
    @State private var keyboardSelectedEntryId: String?
    /// 本 sheet 内完成过一次同步的时刻；仅用于头部「已同步 HH:mm」回执。
    @State private var lastSyncedAt: Date?
    /// 壳层通过根布局注入的待办处理回调（macOS 画布 / iOS sheet 通用）。
    @Environment(\.taskCenterPendingOpen) private var pendingOpenHandler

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
        VStack(alignment: .leading, spacing: 0) {
            header(model)
            Divider().overlay(FachuanColor.border)
            ScrollView {
                VStack(alignment: .leading, spacing: FachuanSpacing.md) {
                    if entries.isEmpty {
                        emptyState(
                            model.emptyStateText(for: category, caseId: selectedCaseId),
                            action: model.emptyStateAction(for: category, caseId: selectedCaseId)
                        )
                    } else {
                        LazyVStack(alignment: .leading, spacing: FachuanSpacing.sm) {
                            ForEach(entries) { entry in
                                row(entry)
                            }
                        }
                        .padding(.horizontal, FachuanSpacing.lg)
                        .padding(.top, FachuanSpacing.lg)
                    }
                    if !wechatIntakeRecords.isEmpty {
                        wechatIntakeSection
                            .padding(.horizontal, FachuanSpacing.lg)
                            .padding(.bottom, FachuanSpacing.lg)
                    }
                }
            }
        }
        .background(FachuanColor.background)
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

    private func header(_ model: TaskCenterModel) -> some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.sm) {
            HStack(alignment: .center, spacing: FachuanSpacing.sm) {
                Text("任务中心")
                    .font(FachuanType.title)
                    .foregroundStyle(FachuanColor.foreground)
                Spacer(minLength: 0)
                if let lastSyncedAt, !isResyncing {
                    Text("已同步 \(clockText(lastSyncedAt))")
                        .font(FachuanType.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .accessibilityIdentifier("taskCenter.lastSynced")
                }
                Button {
                    resync(clearing: nil)
                } label: {
                    if isResyncing {
                        HStack(spacing: FachuanSpacing.xs) {
                            ProgressView().controlSize(.mini)
                            Text("同步中…")
                        }
                    } else {
                        Label("重新同步", systemImage: "arrow.clockwise")
                    }
                }
                .buttonStyle(.bordered)
                .controlSize(.small)
                .disabled(isResyncing)
                .accessibilityLabel(isResyncing ? "同步中" : "重新同步")
                .accessibilityIdentifier("taskCenter.resync")

                if let onClose {
                    Button(action: onClose) {
                        HStack(spacing: 4) {
                            Image(systemName: "arrow.left")
                                .font(.system(size: 10.5, weight: .medium))
                                .accessibilityHidden(true)
                            Text("返回对话")
                                .fachuanFont(.small, weight: .medium)
                        }
                    }
                    .buttonStyle(.bordered)
                    .controlSize(.small)
                    .help("返回当前对话（Esc）")
                }
            }

            HStack(spacing: FachuanSpacing.sm) {
                Picker("分类", selection: $category) {
                    ForEach(TaskCenterCategory.allCases) { item in
                        Text("\(item.title) \(model.count(in: item, caseId: selectedCaseId))")
                            .tag(item)
                    }
                }
                .pickerStyle(.segmented)
                .labelsHidden()
                .accessibilityIdentifier("taskCenter.category")

                caseMenu(model)
            }
        }
        .padding(FachuanSpacing.lg)
    }

    /// 微信来件区默认展示条数；其余收进「还有 N 条」（对齐 `SessionListView` 的分组截断做法）。
    private let intakeVisibleLimit = 12

    private var wechatIntakeSection: some View {
        let visible = intakeExpanded ? wechatIntakeRecords : Array(wechatIntakeRecords.prefix(intakeVisibleLimit))
        let hidden = wechatIntakeRecords.count - visible.count
        return DisclosureGroup("微信来件自动入卷（\(TaskCenterModel.wechatIntakeSummaryText(loaded: wechatIntakeRecords.count, total: wechatIntakeTotal))）", isExpanded: $showIntake) {
            VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
                ForEach(visible) { record in
                    intakeRow(record)
                }
                if hidden > 0 {
                    Button {
                        intakeExpanded = true
                    } label: {
                        HStack(spacing: FachuanSpacing.xs) {
                            Text("还有 \(hidden) 条")
                            Image(systemName: "chevron.down")
                                .font(.system(size: 9, weight: .semibold))
                        }
                        .font(FachuanType.meta)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(.leading, FachuanSpacing.sm)
                        .frame(height: 24)
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .accessibilityIdentifier("taskCenter.intake.showMore")
                    .accessibilityLabel("还有 \(hidden) 条微信来件")
                    .accessibilityHint("展开其余 \(hidden) 条来件记录")
                    .help("展开其余 \(hidden) 条来件记录")
                }
            }
            .padding(.top, FachuanSpacing.xs)
        }
        .font(FachuanType.meta.weight(.semibold))
        .foregroundStyle(FachuanColor.foreground)
    }

    private func intakeRow(_ record: WeChatIntakeRecord) -> some View {
        HStack(alignment: .center, spacing: FachuanSpacing.sm) {
            VStack(alignment: .leading, spacing: 2) {
                Text(record.fileTitle.isEmpty ? "未命名来件" : record.fileTitle)
                    .font(FachuanType.small.weight(.medium))
                    .foregroundStyle(FachuanColor.foreground)
                    .lineLimit(1)
                Text([record.contractName.isEmpty ? nil : record.contractName,
                      record.status.isEmpty ? nil : record.status].compactMap { $0 }.joined(separator: " · "))
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .lineLimit(1)
            }
            Spacer(minLength: 0)
            if record.contractId != nil, let onAskAboutIntake {
                Button("追问") { onAskAboutIntake(record) }
                    .buttonStyle(.bordered)
                    .controlSize(.mini)
            }
            if record.contractId != nil, let onOpenIntakeInWeb {
                Button("Web") { onOpenIntakeInWeb(record) }
                    .buttonStyle(.borderless)
                    .controlSize(.mini)
            }
        }
        .padding(FachuanSpacing.sm)
        .background(FachuanColor.card, in: RoundedRectangle(cornerRadius: FachuanRadius.card))
        .overlay(RoundedRectangle(cornerRadius: FachuanRadius.card).stroke(FachuanColor.border.opacity(0.7), lineWidth: 1))
    }

    private func caseMenu(_ model: TaskCenterModel) -> some View {
        let selectedTitle: String
        if let selectedCaseId, let option = model.caseOptions.first(where: { $0.id == selectedCaseId }) {
            selectedTitle = option.title
        } else if let selectedCaseId {
            selectedTitle = "案件 #\(selectedCaseId)"
        } else {
            selectedTitle = "全部案件"
        }
        return Menu {
            Button("全部案件") { selectedCaseId = nil }
            ForEach(model.caseOptions) { option in
                Button(option.title) { selectedCaseId = option.id }
            }
        } label: {
            HStack(spacing: FachuanSpacing.xs) {
                Image(systemName: "line.3.horizontal.decrease.circle")
                Text(selectedTitle)
                    .lineLimit(1)
                Image(systemName: "chevron.down")
                    .font(.system(size: 9, weight: .semibold))
            }
            .font(FachuanType.meta)
            .foregroundStyle(FachuanColor.foreground)
        }
        .menuStyle(.borderlessButton)
        .fixedSize()
        .accessibilityLabel("按案件筛选：\(selectedTitle)")
    }

    private func emptyState(_ text: String, action: TaskCenterEmptyAction) -> some View {
        VStack(spacing: FachuanSpacing.sm) {
            Image(systemName: "tray")
                .font(FachuanType.title)
                .foregroundStyle(FachuanColor.mutedForeground)
            Text(text)
                .font(FachuanType.small)
                .foregroundStyle(FachuanColor.mutedForeground)
            Button(action.title) {
                switch action {
                case .resync:
                    resync(clearing: nil)
                case .clearCaseFilter:
                    selectedCaseId = nil
                }
            }
            .buttonStyle(.bordered)
            .controlSize(.small)
            .accessibilityIdentifier("taskCenter.emptyState.action")
        }
        .frame(maxWidth: .infinity)
        .padding(.vertical, 64)
    }

    private func row(_ entry: TaskCenterEntry) -> some View {
        let isKeyboardSelected = keyboardSelectedEntryId == entry.id
        return VStack(alignment: .leading, spacing: FachuanSpacing.sm) {
            Button {
                if let sessionId = entry.sessionId, !sessionId.isEmpty {
                    onOpenSession(sessionId)
                }
            } label: {
                VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
                    HStack(spacing: FachuanSpacing.xs) {
                        tag(entry.scopeText)
                        tag(entry.typeText)
                        Spacer(minLength: 0)
                        statusBadge(entry)
                    }
                    Text(entry.title)
                        .font(FachuanType.body.weight(.medium))
                        .foregroundStyle(FachuanColor.foreground)
                        .lineLimit(2)
                        .multilineTextAlignment(.leading)
                    HStack(spacing: FachuanSpacing.xs) {
                        Text("更新：\(timeText(entry))")
                            .monospacedDigit()
                        Spacer(minLength: 0)
                        if entry.canOpenSession {
                            Text("打开原会话")
                            Image(systemName: "chevron.right")
                                .font(.system(size: 9, weight: .semibold))
                        }
                    }
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    Text("下一步：\(entry.nextStepText)")
                        .font(FachuanType.meta)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .multilineTextAlignment(.leading)
                    if let reason = entry.failureReason, !reason.isEmpty {
                        Text("失败原因：\(reason)")
                            .font(FachuanType.micro)
                            .foregroundStyle(FachuanColor.statusRedFg)
                            .textSelection(.enabled)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityLabel("\(entry.title)，\(entry.statusText)")
            .accessibilityHint(entry.canOpenSession ? "打开原会话" : "没有可打开的原会话")

            actionRow(entry)
        }
        .padding(FachuanSpacing.md)
        .background(FachuanColor.card, in: RoundedRectangle(cornerRadius: FachuanRadius.card))
        .overlay(RoundedRectangle(cornerRadius: FachuanRadius.card).stroke(
            isKeyboardSelected ? FachuanColor.primary
                : (entry.isFailed ? FachuanColor.statusRed.opacity(0.4) : FachuanColor.border),
            lineWidth: isKeyboardSelected ? 1.5 : 1
        ))
        .accessibilityAddTraits(isKeyboardSelected ? [.isSelected] : [])
    }
    /// 显式参数优先，其次用环境注入的壳层回调（macOS 侧栏画布调用点未直接传参）。
    private var resolvedPendingOpen: ((PendingKind, String, String?) -> Void)? {
        onOpenPending ?? pendingOpenHandler?.open
    }

    /// 待审批/待答提问行显示「审批」/「回答」直接处理按钮的条件。
    private func pendingActionTitle(for entry: TaskCenterEntry) -> String? {
        guard entry.category == .pending, resolvedPendingOpen != nil else { return nil }
        guard entry.statusTone == .pending else { return nil }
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
            VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
                HStack(spacing: FachuanSpacing.sm) {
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
                            .font(FachuanType.micro)
                            .foregroundStyle(FachuanColor.mutedForeground)
                    }
                    Spacer(minLength: 0)
                }
                if let feedback {
                    Text(feedback.text)
                        .font(FachuanType.micro)
                        .foregroundStyle(feedback.tone == .failure ? FachuanColor.statusRedFg : FachuanColor.mutedForeground)
                        .accessibilityIdentifier("taskCenter.cancelFeedback.\(entry.id)")
                }
            }
        }
    }

    /// 待办行 id 形如 `pending|<sessionID>|<kind>|<itemID>`（`TaskCenterModel+Builders`），取出末段 itemID。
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

    /// 手动重新同步前清掉未落定的取消反馈，避免旧红字挂在新状态旁。
    private func resync(clearing entryId: String?) {
        if let entryId {
            cancelFeedback.removeValue(forKey: entryId)
        } else {
            cancelFeedback.removeAll()
        }
        onResync()
    }

    private func tag(_ text: String) -> some View {
        Text(text)
            .font(FachuanType.micro)
            .foregroundStyle(FachuanColor.mutedForeground)
            .lineLimit(1)
            .padding(.horizontal, 5)
            .padding(.vertical, 1)
            .background(FachuanColor.muted, in: RoundedRectangle(cornerRadius: FachuanRadius.tag))
    }

    private func statusBadge(_ entry: TaskCenterEntry) -> some View {
        let colors = toneColors(entry.statusTone)
        return Text(entry.statusText)
            .font(FachuanType.micro)
            .foregroundStyle(colors.fg)
            .padding(.horizontal, FachuanSpacing.sm)
            .padding(.vertical, 2)
            .background(colors.bg, in: Capsule())
            .fixedSize()
    }

    private func toneColors(_ tone: TaskCenterStatusTone) -> (bg: Color, fg: Color) {
        switch tone {
        case .pending: return (FachuanColor.statusYellowBg, FachuanColor.statusYellowFg)
        case .running: return (FachuanColor.statusBlueBg, FachuanColor.statusBlueFg)
        case .success: return (FachuanColor.statusGreenBg, FachuanColor.statusGreenFg)
        case .failure: return (FachuanColor.statusRedBg, FachuanColor.statusRedFg)
        case .muted: return (FachuanColor.muted, FachuanColor.mutedForeground)
        }
    }

    /// 「已同步 HH:mm」用的本地钟点（只在本 sheet 同步完成后渲染一行，不是每行列表项）。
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

#Preview("Task center") {
    TaskCenterView(
        tasks: [
            TaskItem(
                sessionId: "task-1",
                taskId: "job-1",
                title: "整理一审证据目录",
                state: .running,
                updatedAt: "2026-12-20T09:30:00+08:00",
                scope: SessionScope(kind: .caseGroup, refId: 12, title: "示例买卖合同纠纷")
            ),
            TaskItem(
                sessionId: "task-2",
                taskId: "job-2",
                title: "批量生成回款提醒",
                state: .failed,
                taskError: "源材料不可读",
                taskFinishedAt: "2026-12-20T09:10:00+08:00",
                updatedAt: "2026-12-20T09:10:00+08:00",
                scope: SessionScope(kind: .caseGroup, refId: 12, title: "示例买卖合同纠纷")
            ),
        ],
        pendingEntries: [],
        backgroundById: [
            "chat-1": BackgroundOut(
                sessionId: "chat-1",
                items: [
                    BackgroundItem(kind: "turn", id: "run-1", label: "pi 第 2 轮（断线续跑）", status: "running", agent: "pi", startedAt: "2026-12-20T09:20:00+08:00"),
                    BackgroundItem(kind: "subtask", id: "sub-1", label: "检索类案", status: "queued", agent: "", startedAt: "2026-12-20T09:25:00+08:00"),
                ],
                running: 2
            ),
        ],
        onOpenSession: { _ in }
    )
    .frame(width: 560, height: 480)
}
