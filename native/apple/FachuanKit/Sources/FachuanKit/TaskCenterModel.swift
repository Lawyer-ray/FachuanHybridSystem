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
    let allEntries: [TaskCenterEntry]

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
