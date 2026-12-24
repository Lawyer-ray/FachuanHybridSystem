import Foundation

// MARK: - 全局任务中心纯模型

public enum TaskCenterCategory: String, CaseIterable, Identifiable, Sendable {
    case pending
    case running
    case ended

    public var id: String { rawValue }

    public var title: String {
        switch self {
        case .pending: return "待处理"
        case .running: return "运行中"
        case .ended: return "已结束"
        }
    }
}

public enum TaskCenterEntryKind: String, CaseIterable, Sendable {
    case approval
    case question
    case chatRun
    case sessionSubtask
    case standaloneTask
    case followUpJob
    case other

    public var displayName: String {
        switch self {
        case .approval: return "工具审批"
        case .question: return "待答提问"
        case .chatRun: return "在线聊天"
        case .sessionSubtask: return "会话内后台子任务"
        case .standaloneTask: return "独立任务"
        case .followUpJob: return "后续综合"
        case .other: return "其他后台工作"
        }
    }

    /// `BackgroundOut.items[].kind` 只有 turn / subtask / task 三种既有取值；
    /// 后续综合类任务按 kind 关键字归类，其余未知 kind 不冒充综合任务。
    public static func backgroundKind(_ raw: String) -> TaskCenterEntryKind {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        switch trimmed.lowercased() {
        case "turn": return .chatRun
        case "subtask": return .sessionSubtask
        case "task": return .standaloneTask
        case "": return .other
        default:
            let lower = trimmed.lowercased()
            if lower.contains("synthesis") || lower.contains("job") || lower.contains("follow") {
                return .followUpJob
            }
            return .other
        }
    }
}

public enum TaskCenterStatusTone: String, Sendable {
    case pending
    case running
    case success
    case failure
    case muted
}

public struct TaskCenterCaseOption: Identifiable, Equatable, Sendable {
    public let id: Int
    public let title: String

    public init(id: Int, title: String) {
        self.id = id
        self.title = title
    }
}

public struct TaskCenterEntry: Identifiable, Equatable, Sendable {
    public let id: String
    public let kind: TaskCenterEntryKind
    public let category: TaskCenterCategory
    public let scopeText: String
    /// 仅当任务归属明确为案件时非空；用于按案件筛选。
    public let caseId: Int?
    public let title: String
    public let typeText: String
    public let updatedAt: String?
    public let statusText: String
    public let statusTone: TaskCenterStatusTone
    public let nextStepText: String
    public let failureReason: String?
    public let sessionId: String?
    public let isFailed: Bool
    public let supportsCancel: Bool
    public let requiresResync: Bool

    let sortPriority: Int
    let sortTimestamp: String
    let sortSequence: UInt64

    public var updatedAtText: String {
        let raw = (updatedAt ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        return raw.isEmpty ? "时间未知" : raw
    }

    public var canOpenSession: Bool {
        guard let sessionId else { return false }
        return !sessionId.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }

    public var showsResyncAction: Bool { isFailed || requiresResync }

    /// 行内「重新同步」显示条件：任务本身需要重新同步，或最近一次取消请求失败（状态未落定）。
    public func showsResyncAction(feedback: TaskCenterCancelFeedback?) -> Bool {
        showsResyncAction || (feedback?.needsResync ?? false)
    }

    /// 运行中的独立任务不支持强停（取消只对排队中开放）。
    /// 用结构化字段（kind / category / statusTone）判定，不比较展示文案，避免文案微调让锁提示静默消失。
    public var showsRunningLockHint: Bool {
        kind == .standaloneTask && category == .running && statusTone == .running
    }
}

public struct TaskCenterSection: Identifiable, Equatable, Sendable {
    public let category: TaskCenterCategory
    public let entries: [TaskCenterEntry]
    public let emptyText: String

    public var id: TaskCenterCategory { category }
}

public struct TaskCenterCancelFeedback: Equatable, Sendable {
    public let text: String
    public let tone: TaskCenterStatusTone
    public let isSettled: Bool

    /// 只有 `.failed`（网络/服务异常，任务状态未知）为 true；其余三种回执都有确定结论。
    public var needsResync: Bool { !isSettled }
}

/// 空态主操作：被案件筛选困住时给「查看全部案件」，其余空态给「重新同步」。
public enum TaskCenterEmptyAction: Equatable, Sendable {
    case resync
    case clearCaseFilter

    public var title: String {
        switch self {
        case .resync: return "重新同步"
        case .clearCaseFilter: return "查看全部案件"
        }
    }
}

/// 任务中心分组 / 筛选 / 排序 / 空状态纯模型。数据源只吃 `TaskMonitor` 的值。
public struct TaskCenterModel: Equatable, Sendable {
    public let tasks: [TaskItem]
    public let pendingEntries: [PendingEntry]
    public let backgroundById: [String: BackgroundOut]
    /// 本会话内综合结论 job 的客户端本地投影（`/agent/sessions/{id}/synthesize` 提交/轮询的回执）。
    /// 后端 `/background` 目前不列综合 job，TaskMonitor 也不认识它；不注入就会永远卡在「不可见」。
    public let synthesisJobs: [SynthesisTaskCenterRegistration]
    /// 会话 ID → 已核验业务归属（来自会话列表，含普通 case/contract 会话）；
    /// 让 `/background` 里的 turn/subtask 和综合 job 也能显示范围并参与按案件筛选。
    public let sessionScopes: [String: SessionScope]
    public let caseOptions: [TaskCenterCaseOption]
    private let allEntries: [TaskCenterEntry]

    public init(
        tasks: [TaskItem] = [],
        pendingEntries: [PendingEntry] = [],
        backgroundById: [String: BackgroundOut] = [:],
        synthesisJobs: [SynthesisTaskCenterRegistration] = [],
        sessionScopes: [String: SessionScope] = [:]
    ) {
        self.tasks = tasks
        self.pendingEntries = pendingEntries
        self.backgroundById = backgroundById
        self.synthesisJobs = synthesisJobs
        self.sessionScopes = sessionScopes

        var entries: [TaskCenterEntry] = []
        for task in tasks {
            entries.append(Self.entry(for: task))
        }
        for job in synthesisJobs {
            entries.append(Self.entry(forSynthesis: job, tasks: tasks, sessionScopes: sessionScopes))
        }

        let taskSessionIDs = Set(tasks.map(\.sessionId))
        let taskIDs = Set(tasks.compactMap { task -> String? in
            guard let id = task.taskId?.trimmingCharacters(in: .whitespacesAndNewlines), !id.isEmpty else { return nil }
            return id
        })
        for sessionId in backgroundById.keys.sorted() {
            guard let out = backgroundById[sessionId] else { continue }
            for item in out.items {
                // 任务式会话同时出现在 tasks 与 /background(kind=task) 时只保留一条。
                if item.kind.lowercased() == "task",
                   taskSessionIDs.contains(sessionId) || taskIDs.contains(item.id) {
                    continue
                }
                entries.append(Self.entry(for: item, sessionId: sessionId, tasks: tasks, sessionScopes: sessionScopes))
            }
        }

        for pending in pendingEntries {
            if let entry = Self.entry(for: pending, tasks: tasks, sessionScopes: sessionScopes) {
                entries.append(entry)
            }
        }
        self.allEntries = entries

        var caseTitles: [Int: String] = [:]
        func noteCase(_ scope: SessionScope?) {
            guard let scope, scope.kind == .caseGroup, let id = scope.refId else { return }
            let title = scope.title.trimmingCharacters(in: .whitespacesAndNewlines)
            if let existing = caseTitles[id] {
                if existing.hasPrefix("案件 #") && !title.isEmpty { caseTitles[id] = title }
            } else {
                caseTitles[id] = title.isEmpty ? "案件 #\(id)" : title
            }
        }
        for task in tasks { noteCase(task.scope) }
        for scope in sessionScopes.values { noteCase(scope) }
        self.caseOptions = caseTitles.map { TaskCenterCaseOption(id: $0.key, title: $0.value) }
            .sorted { lhs, rhs in
                if lhs.title != rhs.title { return lhs.title < rhs.title }
                return lhs.id < rhs.id
            }
    }

    // MARK: Queries

    public func entries(in category: TaskCenterCategory, caseId: Int? = nil) -> [TaskCenterEntry] {
        allEntries
            .filter { entry in
                guard entry.category == category else { return false }
                guard let caseId else { return true }
                return entry.caseId == caseId
            }
            .sorted(by: Self.isOrderedBefore)
    }

    public func count(in category: TaskCenterCategory, caseId: Int? = nil) -> Int {
        entries(in: category, caseId: caseId).count
    }

    public func sections(caseId: Int? = nil) -> [TaskCenterSection] {
        TaskCenterCategory.allCases.map { category in
            TaskCenterSection(
                category: category,
                entries: entries(in: category, caseId: caseId),
                emptyText: emptyStateText(for: category, caseId: caseId)
            )
        }
    }

    public func emptyStateText(for category: TaskCenterCategory, caseId: Int? = nil) -> String {
        let scoped = caseId != nil
        switch category {
        case .pending:
            return scoped ? "该案件暂无待处理事项" : "暂无待处理事项"
        case .running:
            return scoped ? "该案件当前没有运行中的任务" : "当前没有运行中的任务"
        case .ended:
            return scoped ? "该案件还没有已结束的任务" : "还没有已结束的任务"
        }
    }

    /// 空态动作：筛选后为空、但该分类全量有任务 → 解除筛选；其余空态 → 重新同步。
    public func emptyStateAction(for category: TaskCenterCategory, caseId: Int? = nil) -> TaskCenterEmptyAction {
        guard let caseId,
              entries(in: category, caseId: caseId).isEmpty,
              count(in: category) > 0 else {
            return .resync
        }
        return .clearCaseFilter
    }

    /// 微信来件条数口径：服务端 total 已知才报「共 N 条」，未知时只声明「已加载最近 N 条」，
    /// 不把客户端 `limit=20` 的抓取上限说成总数。
    public static func wechatIntakeSummaryText(loaded: Int, total: Int?) -> String {
        guard let total, total >= loaded else { return "已加载最近 \(loaded) 条" }
        return total == loaded ? "共 \(total) 条" : "共 \(total) 条 · 已加载最近 \(loaded) 条"
    }

    public static func cancelFeedback(for outcome: TaskCancelOutcome) -> TaskCenterCancelFeedback {
        switch outcome {
        case .cancelled:
            return TaskCenterCancelFeedback(
                text: "取消成功（服务端回执已确认）",
                tone: .muted,
                isSettled: true
            )
        case .notCancelled(let message):
            return TaskCenterCancelFeedback(
                text: message.isEmpty ? "任务未能取消（以服务端回执为准）" : message,
                tone: .failure,
                isSettled: true
            )
        case .runningUnsupported(let message):
            return TaskCenterCancelFeedback(
                text: message.isEmpty ? "任务已开始运行，暂不支持强停" : message,
                tone: .muted,
                isSettled: true
            )
        case .failed(let message):
            let raw = message.isEmpty ? "网络或服务异常" : message
            let detail = raw.hasSuffix("。") ? String(raw.dropLast()) : raw
            return TaskCenterCancelFeedback(
                text: "取消请求失败：\(detail)。请点「重新同步」确认任务状态。",
                tone: .failure,
                isSettled: false
            )
        }
    }

    // MARK: Entry builders

    private static func entry(forSynthesis job: SynthesisTaskCenterRegistration, tasks: [TaskItem], sessionScopes: [String: SessionScope]) -> TaskCenterEntry {
        let category: TaskCenterCategory = job.isActive ? .running : .ended
        let statusText: String
        let tone: TaskCenterStatusTone
        if job.isCancelled {
            statusText = "已取消"
            tone = .muted
        } else {
            switch job.status {
            case .queued, .running:
                statusText = job.progressText
                tone = .running
            case .succeeded:
                statusText = "已完成"
                tone = .success
            case .failed:
                statusText = "失败"
                tone = .failure
            case .cancelled:
                statusText = "已取消"
                tone = .muted
            }
        }
        let error = job.error.trimmingCharacters(in: .whitespacesAndNewlines)
        let failureReason = error.isEmpty ? nil : error
        let nextStep: String
        if job.isActive {
            nextStep = !job.cancelRequested
                ? "生成中；可回原会话查看或取消"
                : "正在取消；回原会话确认终态"
        } else if job.status == .failed {
            nextStep = "失败：\(failureReason ?? "未提供原因")；回原会话查看或重新生成"
        } else if job.status == .cancelled {
            nextStep = "已取消，无需处理"
        } else {
            nextStep = "已完成；回原会话查看综合结论"
        }
        let taskScope = Self.scope(for: job.sessionId, tasks: tasks, sessionScopes: sessionScopes)
        let priority: Int
        if category == .running {
            priority = job.status == .running ? 0 : 1
        } else if job.status == .failed {
            priority = 0
        } else if job.status == .succeeded {
            priority = 2
        } else {
            priority = 3
        }
        return TaskCenterEntry(
            id: "synthesis|\(job.sessionId)|\(job.turn)|\(job.jobId)",
            kind: .followUpJob,
            category: category,
            scopeText: scopeText(taskScope),
            caseId: Self.caseId(from: taskScope),
            title: job.title,
            typeText: TaskCenterEntryKind.followUpJob.displayName,
            updatedAt: job.updatedAt,
            statusText: statusText,
            statusTone: tone,
            nextStepText: nextStep,
            failureReason: failureReason,
            sessionId: job.sessionId,
            isFailed: job.status == .failed,
            supportsCancel: false,
            requiresResync: false,
            sortPriority: priority,
            sortTimestamp: job.updatedAt,
            sortSequence: 0
        )
    }

    private static func isOrderedBefore(_ lhs: TaskCenterEntry, _ rhs: TaskCenterEntry) -> Bool {
        if lhs.sortPriority != rhs.sortPriority { return lhs.sortPriority < rhs.sortPriority }
        let leftTime = lhs.sortTimestamp.trimmingCharacters(in: .whitespacesAndNewlines)
        let rightTime = rhs.sortTimestamp.trimmingCharacters(in: .whitespacesAndNewlines)
        if leftTime != rightTime {
            if leftTime.isEmpty { return false }
            if rightTime.isEmpty { return true }
            return leftTime > rightTime
        }
        if lhs.sortSequence != rhs.sortSequence { return lhs.sortSequence > rhs.sortSequence }
        return lhs.id < rhs.id
    }

    private static func scopeText(_ scope: SessionScope?) -> String {
        guard let scope else { return "范围未提供" }
        let title = scope.title.trimmingCharacters(in: .whitespacesAndNewlines)
        switch scope.kind {
        case .chat:
            return "通用对话"
        case .contract:
            if !title.isEmpty { return "合同 · \(title)" }
            if let id = scope.refId { return "合同 #\(id)" }
            return "合同"
        case .caseGroup:
            if !title.isEmpty { return "案件 · \(title)" }
            if let id = scope.refId { return "案件 #\(id)" }
            return "案件"
        }
    }

    private static func caseId(from scope: SessionScope?) -> Int? {
        guard let scope, scope.kind == .caseGroup else { return nil }
        return scope.refId
    }

    private static func scope(for sessionId: String?, tasks: [TaskItem], sessionScopes: [String: SessionScope] = [:]) -> SessionScope? {
        guard let sessionId, !sessionId.isEmpty else { return nil }
        return tasks.first { $0.sessionId == sessionId }?.scope ?? sessionScopes[sessionId]
    }

    private static func entry(for task: TaskItem) -> TaskCenterEntry {
        let state = task.state
        let category: TaskCenterCategory = state.isActive ? .running : .ended
        var statusText: String
        var tone: TaskCenterStatusTone
        switch state {
        case .queued:
            statusText = "排队中"
            tone = .pending
        case .running:
            statusText = "运行中"
            tone = .running
        case .succeeded:
            statusText = "已完成"
            tone = .success
        case .failed:
            statusText = "失败"
            tone = .failure
        case .cancelled:
            statusText = "已取消"
            tone = .muted
        case .unknown:
            statusText = "状态未知"
            tone = .muted
        }
        if task.verification == .unavailable {
            statusText = "状态不可用"
            tone = .muted
        }

        let failureReason = (task.taskError ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        let reason = failureReason.isEmpty ? nil : failureReason
        let title: String
        if !task.title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            title = task.title
        } else if let id = task.taskId?.trimmingCharacters(in: .whitespacesAndNewlines), !id.isEmpty {
            title = "任务 \(id)"
        } else {
            title = "后台任务"
        }

        let nextStep: String
        if task.verification == .unavailable {
            nextStep = "任务状态不可用，请重新同步确认"
        } else {
            switch state {
            case .queued:
                nextStep = "等待执行；可取消排队（以服务端回执为准）"
            case .running:
                nextStep = "正在运行，不支持强停；回原会话查看进度"
            case .succeeded:
                nextStep = "已完成；打开原会话查看结果"
            case .failed:
                if let reason {
                    nextStep = "失败：\(reason)；可重新同步或查看原会话"
                } else {
                    nextStep = "任务失败；可重新同步或查看原会话"
                }
            case .cancelled:
                nextStep = "已取消，无需处理"
            case .unknown:
                nextStep = "状态未知；请重新同步确认"
            }
        }

        let supportsCancel = state == .queued && task.verification == .verifiedTask
        let requiresResync = state == .failed || state == .unknown || task.verification == .unavailable
        let priority: Int
        if category == .running {
            priority = state == .running ? 0 : 1
        } else {
            if state == .failed { priority = 0 }
            else if state == .unknown || task.verification == .unavailable { priority = 1 }
            else if state == .succeeded { priority = 2 }
            else { priority = 3 }
        }

        return TaskCenterEntry(
            id: "task|\(task.sessionId)",
            kind: .standaloneTask,
            category: category,
            scopeText: scopeText(task.scope),
            caseId: caseId(from: task.scope),
            title: title,
            typeText: TaskCenterEntryKind.standaloneTask.displayName,
            updatedAt: task.updatedAt ?? task.taskFinishedAt,
            statusText: statusText,
            statusTone: tone,
            nextStepText: nextStep,
            failureReason: reason,
            sessionId: task.sessionId,
            isFailed: state == .failed,
            supportsCancel: supportsCancel,
            requiresResync: requiresResync,
            sortPriority: priority,
            sortTimestamp: task.updatedAt ?? task.taskFinishedAt ?? "",
            sortSequence: 0
        )
    }

    private static func entry(for item: BackgroundItem, sessionId: String, tasks: [TaskItem], sessionScopes: [String: SessionScope] = [:]) -> TaskCenterEntry {
        let kind = TaskCenterEntryKind.backgroundKind(item.kind)
        let rawStatus = item.status.trimmingCharacters(in: .whitespacesAndNewlines)
        let lower = rawStatus.lowercased()
        let isActive = lower == "queued" || lower == "running"
        let isFailure = lower == "failed" || lower == "error"
        let isSuccess = lower == "succeeded" || lower == "success" || lower == "done"
        let isCancelled = lower == "cancelled" || lower == "canceled" || lower == "stopped"
        let category: TaskCenterCategory = isActive ? .running : .ended

        let statusText: String
        let tone: TaskCenterStatusTone
        switch lower {
        case "queued":
            statusText = "排队中"
            tone = .pending
        case "running":
            statusText = "运行中"
            tone = .running
        case "succeeded", "success", "done":
            statusText = "已完成"
            tone = .success
        case "failed", "error":
            statusText = "失败"
            tone = .failure
        case "cancelled", "canceled", "stopped":
            statusText = "已取消"
            tone = .muted
        default:
            statusText = rawStatus.isEmpty ? "状态未知" : rawStatus
            tone = .muted
        }

        let nextStep: String
        if lower == "queued" {
            nextStep = "排队中；暂不支持在此取消，回原会话查看"
        } else if lower == "running" {
            switch kind {
            case .chatRun:
                nextStep = "在线聊天轮次仍在后台继续，回原会话查看"
            case .sessionSubtask:
                nextStep = "会话内后台子任务运行中，回原会话查看"
            case .standaloneTask:
                nextStep = "运行中，不支持强停；回原会话查看进度"
            case .followUpJob:
                nextStep = "后续综合任务生成中，完成后回原会话查看"
            default:
                nextStep = "后台工作运行中，回原会话查看"
            }
        } else if isFailure {
            nextStep = "后台工作失败；可重新同步或回原会话查看"
        } else if isSuccess {
            nextStep = "已完成；回原会话查看结果"
        } else if isCancelled {
            nextStep = "已取消，无需处理"
        } else {
            nextStep = "状态未知；请重新同步确认"
        }

        let title: String
        let label = item.label.trimmingCharacters(in: .whitespacesAndNewlines)
        if !label.isEmpty {
            title = label
        } else if !item.id.isEmpty {
            title = item.id
        } else {
            title = "后台工作"
        }

        let taskScope = Self.scope(for: sessionId, tasks: tasks, sessionScopes: sessionScopes)
        let requiresResync = !isActive && !isFailure && !isSuccess && !isCancelled
        let priority: Int
        if category == .running {
            priority = lower == "running" ? 0 : 1
        } else {
            if isFailure { priority = 0 }
            else if !isSuccess && !isCancelled { priority = 1 }
            else if isSuccess { priority = 2 }
            else { priority = 3 }
        }

        return TaskCenterEntry(
            id: "background|\(sessionId)|\(item.kind)|\(item.id)",
            kind: kind,
            category: category,
            scopeText: scopeText(taskScope),
            caseId: Self.caseId(from: taskScope),
            title: title,
            typeText: kind.displayName,
            updatedAt: item.startedAt,
            statusText: statusText,
            statusTone: tone,
            nextStepText: nextStep,
            failureReason: nil,
            sessionId: sessionId.isEmpty ? nil : sessionId,
            isFailed: isFailure,
            supportsCancel: false,
            requiresResync: requiresResync,
            sortPriority: priority,
            sortTimestamp: item.startedAt,
            sortSequence: 0
        )
    }

    private static func entry(for pending: PendingEntry, tasks: [TaskItem], sessionScopes: [String: SessionScope] = [:]) -> TaskCenterEntry? {
        let sessionId = pending.key.sessionID.isEmpty ? nil : pending.key.sessionID
        let taskScope = Self.scope(for: sessionId, tasks: tasks, sessionScopes: sessionScopes)
        let kind: TaskCenterEntryKind = pending.key.kind == .approval ? .approval : .question
        let title: String
        var statusText: String
        var tone: TaskCenterStatusTone
        var updatedAt: String?
        var waiterDead = false

        if pending.key.kind == .approval {
            let approval = pending.approval
            waiterDead = approval?.waiterDead ?? false
            let message = (approval?.message ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            if !message.isEmpty {
                title = message
            } else if let approval {
                title = "工具审批：\(ToolView.shortName(approval.toolName))"
            } else {
                title = "工具审批"
            }
            updatedAt = approval?.createdAt
            if waiterDead {
                statusText = "等待进程已失效"
                tone = .failure
            } else if pending.stale {
                statusText = "可能已失效"
                tone = .muted
            } else if pending.ownership != .verifiedSession {
                statusText = "归属未确认"
                tone = .muted
            } else {
                statusText = "待审批"
                tone = .pending
            }
        } else {
            let question = pending.question
            let first = question?.questions.first?.question.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            title = first.isEmpty ? "待答提问" : first
            updatedAt = question?.createdAt
            if pending.ownership != .verifiedSession {
                statusText = "归属未确认"
                tone = .muted
            } else if pending.stale {
                statusText = "可能已失效"
                tone = .muted
            } else {
                statusText = "待回答"
                tone = .pending
            }
        }

        let nextStep: String
        if !pending.isActionable {
            if pending.ownership == .unassigned {
                nextStep = "归属不明，暂不能处理；请重新同步确认"
            } else if pending.ownership == .unverifiedSession {
                nextStep = "会话归属尚未确认，暂不能处理；请回原会话或重新同步"
            } else if waiterDead {
                nextStep = "等待进程已失效，审批可能已超时；请重新同步确认"
            } else if pending.key.kind == .approval {
                nextStep = "审批可能已超时或失效；请重新同步确认"
            } else {
                nextStep = "提问可能已失效；请重新同步确认"
            }
        } else if pending.key.kind == .approval {
            nextStep = "打开原会话处理审批"
        } else {
            nextStep = "打开原会话回答问题"
        }

        return TaskCenterEntry(
            id: "pending|\(pending.id)",
            kind: kind,
            category: .pending,
            scopeText: scopeText(taskScope),
            caseId: Self.caseId(from: taskScope),
            title: title,
            typeText: kind.displayName,
            updatedAt: updatedAt,
            statusText: statusText,
            statusTone: tone,
            nextStepText: nextStep,
            failureReason: nil,
            sessionId: sessionId,
            isFailed: false,
            supportsCancel: false,
            requiresResync: !pending.isActionable,
            sortPriority: pending.isActionable ? 0 : 1,
            sortTimestamp: updatedAt ?? "",
            sortSequence: pending.arrivedSeq
        )
    }
}

// MARK: - 审批卡片纯模型

public enum ApprovalImpact: String, Equatable, Sendable {
    case readOnly
    case write
    case delete
    case external
    case unknown

    public var label: String {
        switch self {
        case .readOnly: return "只读"
        case .write: return "写入"
        case .delete: return "删除"
        case .external: return "对外"
        case .unknown: return "影响未知"
        }
    }

    public var detail: String {
        switch self {
        case .readOnly: return "不改变业务数据"
        case .write: return "可能修改文件或业务数据"
        case .delete: return "会删除文件或业务数据"
        case .external: return "会向外部服务发送请求或数据"
        case .unknown: return "无法仅从工具名判断影响，请人工核对"
        }
    }

    public var reversibilityText: String {
        switch self {
        case .readOnly: return "只读操作，不修改数据，无需撤回"
        case .write: return "写入类操作；能否撤回取决于服务端是否保留原版本（未确认）"
        case .delete: return "删除类操作，通常无法撤回"
        case .external: return "对外发送 / 请求，发出后可能无法撤回"
        case .unknown: return "撤回能力未知，请核对工具与参数后再决定"
        }
    }
}

public enum ApprovalSubmitState: Equatable, Sendable {
    case idle
    case submitting(approved: Bool)
    case decided(approved: Bool)
    case stale(message: String)
    case rejected(message: String)
    case networkFailed(message: String)

    public var message: String? {
        switch self {
        case .idle:
            return nil
        case .submitting(let approved):
            return approved ? "正在提交同意决定…" : "正在提交拒绝决定…"
        case .decided(let approved):
            if approved {
                return "同意决定已提交。这只代表决定已送达，不代表工具已执行成功；工具结果以原会话的执行记录为准。"
            }
            return "拒绝决定已提交。等待进程收到后不会执行该工具；若等待已超时则按拒绝处理。"
        case .stale(let message):
            return message
        case .rejected(let message):
            return "服务端未接受该决定：\(message)"
        case .networkFailed(let message):
            return "网络或服务异常，决定是否送达未知：\(message)。请重新同步确认，不要假定已生效。"
        }
    }

    public var blocksActions: Bool {
        if case .idle = self { return false }
        return true
    }

    public var tone: TaskCenterStatusTone {
        switch self {
        case .idle, .submitting: return .muted
        case .decided: return .success
        case .stale: return .pending
        case .rejected, .networkFailed: return .failure
        }
    }
}

public struct ApprovalCardModel: Equatable, Sendable {
    public let approval: PendingApproval
    public let scopeText: String
    public let objectText: String?
    public let actionText: String
    public let impact: ApprovalImpact
    public let riskText: String
    public let needsSecondConfirmation: Bool
    public let offline: Bool
    public let windowSeconds: Int
    public let windowBasisText: String
    public let waiterDead: Bool
    public let peerHandled: Bool
    public let actionable: Bool
    public let actionabilityNote: String?
    /// 仅禁用「同意」而不禁用「拒绝」的原因（对象不明时仍可安全拒绝）。
    public let approveBlockedReason: String?

    public var canApprove: Bool { actionable && approveBlockedReason == nil }
    public var canReject: Bool { actionable }
    public var reversibilityText: String { impact.reversibilityText }

    public init(
        approval: PendingApproval,
        entry: PendingEntry? = nil,
        isActionable: Bool? = nil,
        ownershipNote: String? = nil,
        peerHandled: Bool = false
    ) {
        self.approval = approval
        let args = approval.toolArgs
        self.scopeText = Self.scopeText(from: args)
        let object = Self.objectText(from: args)
        self.objectText = object
        let classified = Self.classify(toolName: approval.toolName)
        self.actionText = classified.action
        self.impact = classified.impact

        let trimmedRisk = (approval.riskLevel ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        self.riskText = trimmedRisk.isEmpty ? "未知风险" : trimmedRisk.uppercased()
        self.needsSecondConfirmation = approval.needsSecondConfirmation
            || trimmedRisk.lowercased() == "critical"
        let offline = TaskCenterTime.parse(approval.createdAt) != nil
        self.offline = offline
        let window = ApprovalWindow.seconds(riskLevel: approval.riskLevel, offline: offline)
        self.windowSeconds = window
        self.windowBasisText = Self.windowBasisText(
            offline: offline,
            riskLevel: approval.riskLevel,
            windowSeconds: window
        )
        self.waiterDead = approval.waiterDead
        self.peerHandled = peerHandled

        var actionable = true
        var note: String?
        let providedNote = ownershipNote?.trimmingCharacters(in: .whitespacesAndNewlines)
        if peerHandled {
            actionable = false
            note = "该审批已在其他端处理，请勿重复操作。"
        } else if approval.waiterDead {
            actionable = false
            note = "等待进程已失效，该审批可能已超时；请重新同步确认。"
        } else if let isActionable, !isActionable {
            actionable = false
            note = (providedNote?.isEmpty == false ? providedNote : nil) ?? "审批归属尚未确认，暂不能处理。"
        } else if let entry, !entry.isActionable {
            actionable = false
            if let providedNote, !providedNote.isEmpty {
                note = providedNote
            } else if entry.ownership == .unassigned {
                note = "审批未关联会话，归属不明，暂不能处理。"
            } else if entry.ownership == .unverifiedSession {
                note = "审批所属会话尚未确认，暂不能处理。"
            } else {
                note = "审批可能已超时或失效，请重新同步确认。"
            }
        } else if isActionable == nil && entry == nil {
            let sid = (approval.sessionId ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            if sid.isEmpty {
                actionable = false
                note = (providedNote?.isEmpty == false ? providedNote : nil) ?? "会话身份未确认，暂不能批准。"
            }
        }
        self.actionable = actionable
        self.actionabilityNote = note
        self.approveBlockedReason = actionable && object == nil
            ? "操作对象未确认，请核对参数后再同意。"
            : nil
    }

    public func remainingSeconds(at now: Date, receivedAt: Date) -> Int {
        let start = TaskCenterTime.parse(approval.createdAt) ?? receivedAt
        return max(0, windowSeconds - Int(now.timeIntervalSince(start)))
    }

    public func isTimedOut(at now: Date, receivedAt: Date) -> Bool {
        remainingSeconds(at: now, receivedAt: receivedAt) <= 0
    }

    public static func submitState(for outcome: TaskDecisionOutcome, approved: Bool) -> ApprovalSubmitState {
        switch outcome {
        case .decided:
            return .decided(approved: approved)
        case .rejected(let message):
            return .rejected(message: message.isEmpty ? "服务端未给出原因" : message)
        case .stale:
            return .stale(message: "该审批已处理、已超时或已在其他端处理，决定未提交。请重新同步确认。")
        case .failed(let message):
            return .networkFailed(message: message.isEmpty ? "网络或服务异常" : message)
        }
    }

    static func classify(toolName: String) -> (action: String, impact: ApprovalImpact) {
        let short = ToolView.shortName(toolName)
        let lower = short.lowercased()
        if lower.contains("delete") || lower.contains("remove") {
            return ("删除（\(short)）", .delete)
        }
        switch ToolView.kind(of: toolName) {
        case .read:
            return ("读取（\(short)）", .readOnly)
        case .search:
            return ("检索（\(short)）", .readOnly)
        case .write:
            return ("写入 / 修改（\(short)）", .write)
        case .fetch:
            return ("对外请求（\(short)）", .external)
        case .execute:
            return ("执行命令（\(short)）", .unknown)
        case .other:
            return ("调用工具（\(short)）", .unknown)
        }
    }

    static func scopeText(from args: [String: JSONValue]) -> String {
        var parts: [String] = []
        if let caseId = positiveID(args["case_id"]) {
            parts.append("案件 #\(caseId)")
        }
        if let contractId = positiveID(args["contract_id"]) {
            parts.append("合同 #\(contractId)")
        }
        if parts.isEmpty,
           let ownerKind = scalarString(args["owner_kind"])?.lowercased(),
           let ownerId = positiveID(args["owner_id"]) {
            if ownerKind == "case" { parts.append("案件 #\(ownerId)") }
            if ownerKind == "contract" { parts.append("合同 #\(ownerId)") }
        }
        if parts.isEmpty {
            for key in ["scope", "business", "case_title", "contract_title"] {
                if let value = scalarString(args[key]), !value.isEmpty {
                    parts.append(ToolRedaction.redactText(value))
                    break
                }
            }
        }
        return parts.isEmpty ? "范围未提供" : parts.joined(separator: " · ")
    }

    static func objectText(from args: [String: JSONValue]) -> String? {
        guard !args.isEmpty else { return nil }
        let redactedValue = ToolRedaction.redactArgs(.object(args))
        guard case .object(let redacted) = redactedValue else { return nil }
        let preferred = [
            "subpath", "path", "filename", "file", "name", "url", "query",
            "prompt", "title", "subject", "key", "recipient", "to", "email", "command",
        ]
        for key in preferred {
            if let value = scalarString(redacted[key]), !value.isEmpty {
                return value.count > 80 ? String(value.prefix(80)) + "…" : value
            }
        }
        let idKeys = redacted.keys.sorted().filter { key in
            guard key.hasSuffix("_id") else { return false }
            return scalarString(redacted[key]) != nil
        }
        if !idKeys.isEmpty {
            let pairs = idKeys.prefix(2).compactMap { key -> String? in
                guard let value = scalarString(redacted[key]), !value.isEmpty else { return nil }
                return "\(key)=\(value)"
            }
            if !pairs.isEmpty { return pairs.joined(separator: " · ") }
        }
        // 只有布尔/数字开关（如 recursive=true）不足以确认操作对象，不拿它冒充对象。
        let hasStringValue = redacted.values.contains { value in
            if case .string(let text) = value {
                return !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            }
            return false
        }
        return hasStringValue ? ToolView.argsSummary(redactedValue) : nil
    }

    private static func positiveID(_ value: JSONValue?) -> Int? {
        switch value {
        case .int(let number)?:
            return number > 0 ? number : nil
        case .double(let number)?:
            let rounded = Int(number)
            return rounded > 0 && Double(rounded) == number ? rounded : nil
        case .string(let text)?:
            guard let number = Int(text.trimmingCharacters(in: .whitespacesAndNewlines)), number > 0 else { return nil }
            return number
        default:
            return nil
        }
    }

    private static func scalarString(_ value: JSONValue?) -> String? {
        switch value {
        case .string(let text)?:
            let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
            return trimmed.isEmpty ? nil : trimmed
        case .int(let number)?:
            return String(number)
        case .double(let number)?:
            return String(number)
        case .bool(let flag)?:
            return flag ? "true" : "false"
        default:
            return nil
        }
    }

    private static func windowBasisText(offline: Bool, riskLevel: String?, windowSeconds: Int) -> String {
        if offline {
            return "离线补拉：\(windowSeconds) 秒窗口，自服务端创建时间起算"
        }
        let risk = (riskLevel ?? "").trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        if risk == "critical" {
            return "紧急审批：\(windowSeconds) 秒窗口，自收到时刻起算"
        }
        return "默认：\(windowSeconds) 秒窗口，自收到时刻起算"
    }
}

// MARK: - 提问卡片纯模型

public enum QuestionSubmitState: Equatable, Sendable {
    case idle
    case submitting
    case answered(note: String?)
    case acceptedAfterTimeout(note: String)
    case stale(message: String)
    case rejected(message: String)
    case networkFailed(message: String)

    public var message: String? {
        switch self {
        case .idle:
            return nil
        case .submitting:
            return "正在提交答案…"
        case .answered(let note):
            if let note, !note.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty { return note }
            return "回答已提交，等待原会话继续。"
        case .acceptedAfterTimeout(let note):
            let trimmed = note.trimmingCharacters(in: .whitespacesAndNewlines)
            if trimmed.isEmpty {
                return "已超时，本轮已按假设继续，仍可补交：你的回答已记录，可在原会话查看。"
            }
            return "已超时，本轮已按假设继续，仍可补交：\(trimmed)"
        case .stale(let message):
            return message
        case .rejected(let message):
            return "服务端未接受答案：\(message)"
        case .networkFailed(let message):
            return "提交失败（网络或服务异常），答案是否送达未知：\(message)。请重新同步确认。"
        }
    }

    public var blocksActions: Bool {
        if case .idle = self { return false }
        return true
    }

    public var tone: TaskCenterStatusTone {
        switch self {
        case .idle, .submitting: return .muted
        case .answered: return .success
        case .acceptedAfterTimeout: return .pending
        case .stale: return .pending
        case .rejected, .networkFailed: return .failure
        }
    }
}

public struct QuestionCardModel: Equatable, Sendable {
    public let question: PendingQuestion
    public let scopeText: String
    public let timeoutSeconds: Int?
    public let windowBasisText: String
    public let timeoutExplanation: String
    public let peerHandled: Bool
    public let peerHandledNote: String?
    public let actionable: Bool
    public let actionabilityNote: String?

    public var canSubmit: Bool { actionable && !peerHandled }

    public init(
        question: PendingQuestion,
        entry: PendingEntry? = nil,
        scopeText: String? = nil,
        isActionable: Bool? = nil,
        ownershipNote: String? = nil,
        peerHandled: Bool = false
    ) {
        self.question = question
        let scope = scopeText?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        self.scopeText = scope.isEmpty ? "范围未提供" : scope
        let timeout = question.timeoutSeconds.flatMap { $0 > 0 ? Int($0.rounded()) : nil }
        self.timeoutSeconds = timeout
        let hasCreated = TaskCenterTime.parse(question.createdAt) != nil
        if let timeout {
            let basis = hasCreated ? "自服务端创建时间起算" : "自收到时刻起算"
            self.windowBasisText = "服务端超时 \(timeout) 秒，\(basis)；超时后本轮按假设继续，仍可补交"
        } else {
            self.windowBasisText = "未设置超时：本轮会等待你的回答"
        }
        self.timeoutExplanation = "提问超时后本轮按假设继续，但仍可补交答案；补交只记录答案，不会让已继续的轮次重来。"

        let submitted = question.submitted?.trimmingCharacters(in: .whitespacesAndNewlines)
        let submittedFlag = submitted?.isEmpty == false
        let handled = peerHandled || submittedFlag
        self.peerHandled = handled
        let handledNote: String?
        if let submitted, !submitted.isEmpty {
            switch submitted.lowercased() {
            case "answered": handledNote = "该提问已在其他端回答，请勿重复提交。"
            case "skipped": handledNote = "该提问已在其他端跳过，本轮按假设继续。"
            default: handledNote = "该提问已在其他端提交（\(submitted)），请勿重复提交。"
            }
        } else if peerHandled {
            handledNote = "该提问已在其他端处理，请勿重复提交。"
        } else {
            handledNote = nil
        }
        self.peerHandledNote = handledNote

        var actionable = true
        var note: String?
        let providedNote = ownershipNote?.trimmingCharacters(in: .whitespacesAndNewlines)
        if handled {
            actionable = false
            note = handledNote
        } else if let isActionable, !isActionable {
            actionable = false
            note = (providedNote?.isEmpty == false ? providedNote : nil) ?? "提问归属尚未确认，暂不能回答。"
        } else if let entry, !entry.isActionable {
            actionable = false
            if let providedNote, !providedNote.isEmpty {
                note = providedNote
            } else if entry.ownership == .unassigned {
                note = "提问未关联会话，归属不明，暂不能回答。"
            } else if entry.ownership == .unverifiedSession {
                note = "提问所属会话尚未确认，暂不能回答。"
            } else {
                note = "提问可能已失效，请重新同步确认。"
            }
        } else if isActionable == nil && entry == nil {
            let sid = question.sessionId.trimmingCharacters(in: .whitespacesAndNewlines)
            if sid.isEmpty {
                actionable = false
                note = (providedNote?.isEmpty == false ? providedNote : nil) ?? "会话身份未确认，暂不能回答。"
            }
        }
        self.actionable = actionable
        self.actionabilityNote = note
    }

    public func remainingSeconds(at now: Date, receivedAt: Date) -> Int? {
        guard let timeoutSeconds else { return nil }
        let start = TaskCenterTime.parse(question.createdAt) ?? receivedAt
        return max(0, timeoutSeconds - Int(now.timeIntervalSince(start)))
    }

    public func isTimedOut(at now: Date, receivedAt: Date) -> Bool {
        guard let remaining = remainingSeconds(at: now, receivedAt: receivedAt) else { return false }
        return remaining <= 0
    }

    public static func submitState(for outcome: TaskAnswerOutcome, skipped: Bool) -> QuestionSubmitState {
        switch outcome {
        case .answered:
            return .answered(note: skipped ? "已跳过，本轮按假设继续。" : "回答已提交，等待原会话继续。")
        case .acceptedAfterTimeout(let note):
            return .acceptedAfterTimeout(note: note)
        case .stale:
            return .stale(message: "该提问已处理、已超时或已在其他端处理，答案未提交。请重新同步确认。")
        case .failed(let message):
            return .networkFailed(message: message.isEmpty ? "网络或服务异常" : message)
        }
    }
}

// MARK: - Time parsing (same formats as ApprovalWindow / FachuanTime)

enum TaskCenterTime {
    static func parse(_ raw: String?) -> Date? {
        let trimmed = (raw ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return nil }
        let iso = ISO8601DateFormatter()
        iso.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        if let date = iso.date(from: trimmed) { return date }
        iso.formatOptions = [.withInternetDateTime]
        if let date = iso.date(from: trimmed) { return date }
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.timeZone = TimeZone(secondsFromGMT: 0)
        for format in ["yyyy-MM-dd'T'HH:mm:ss.SSSSSS", "yyyy-MM-dd'T'HH:mm:ss", "yyyy-MM-dd HH:mm:ss"] {
            formatter.dateFormat = format
            if let date = formatter.date(from: trimmed) { return date }
        }
        return nil
    }
}
