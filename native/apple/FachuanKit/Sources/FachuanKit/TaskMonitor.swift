import Foundation
import Observation

// MARK: - 全局任务模型

public struct TaskItem: Identifiable, Equatable, Sendable {
    public enum State: String, Sendable {
        case queued, running, succeeded, failed, cancelled, unknown

        public var isActive: Bool { self == .queued || self == .running }
        public var isTerminal: Bool { self == .succeeded || self == .failed || self == .cancelled }

        public static func parse(_ raw: String?) -> State {
            guard let raw else { return .unknown }
            return State(rawValue: raw.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()) ?? .unknown
        }
    }

    public enum Verification: String, Sendable {
        case verifiedTask
        case unavailable
    }

    public var sessionId: String
    public var taskId: String?
    public var title: String
    public var state: State
    public var taskError: String?
    public var taskFinishedAt: String?
    public var updatedAt: String?
    public var scope: SessionScope?
    public var verification: Verification

    public var id: String { sessionId }
    public var terminalVersion: String {
        taskFinishedAt ?? updatedAt ?? ""
    }

    public init(sessionId: String, taskId: String? = nil, title: String = "", state: State = .unknown,
                taskError: String? = nil, taskFinishedAt: String? = nil, updatedAt: String? = nil,
                scope: SessionScope? = nil, verification: Verification = .verifiedTask) {
        self.sessionId = sessionId
        self.taskId = taskId
        self.title = title
        self.state = state
        self.taskError = taskError
        self.taskFinishedAt = taskFinishedAt
        self.updatedAt = updatedAt
        self.scope = scope
        self.verification = verification
    }
}

// MARK: - 全局待办索引

public enum PendingKind: String, Sendable {
    case approval, question
}

public enum PendingSource: String, Hashable, Sendable {
    case sse, snapshot, observed
}

public enum PendingOwnership: String, Equatable, Sendable {
    case verifiedSession
    case unverifiedSession
    case unassigned
}

public struct PendingKey: Hashable, Sendable {
    public let accountID: String
    /// 空串表示服务端未提供 session_id；绝不匹配任何当前会话。
    public let sessionID: String
    public let kind: PendingKind
    public let itemID: String

    public init(accountID: String, sessionID: String?, kind: PendingKind, itemID: String) {
        self.accountID = accountID
        self.sessionID = Self.normalize(sessionID)
        self.kind = kind
        self.itemID = itemID
    }

    static func normalize(_ value: String?) -> String {
        let trimmed = value?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        return trimmed
    }
}

public struct PendingEntry: Identifiable, Equatable, Sendable {
    public let key: PendingKey
    public var approval: PendingApproval?
    public var question: PendingQuestion?
    public var sources: Set<PendingSource>
    public var ownership: PendingOwnership
    public var stale: Bool
    public var arrivedSeq: UInt64

    public var id: String { "\(key.sessionID)|\(key.kind.rawValue)|\(key.itemID)" }
    public var isActionable: Bool { ownership == .verifiedSession && !stale }
}

/// 应用级待办索引：`(account, sessionID, type, itemID)` 去重，SSE 与完整快照共用同一张表。
/// 本地已决定的条目留下墓碑，后到的旧快照不能把它复活。
public struct PendingIndex: Equatable, Sendable {
    public let accountID: String
    public private(set) var entries: [PendingKey: PendingEntry] = [:]
    public private(set) var handled: Set<PendingKey> = []
    public private(set) var sequence: UInt64 = 0

    public init(accountID: String = "account") {
        self.accountID = accountID
    }

    public mutating func beginSnapshot() -> UInt64 { sequence }

    private func makeKey(_ itemID: String, sessionID: String?, kind: PendingKind) -> PendingKey {
        PendingKey(accountID: accountID, sessionID: sessionID, kind: kind, itemID: itemID)
    }

    private func ownership(for sessionID: String, verified: Set<String>) -> PendingOwnership {
        if sessionID.isEmpty { return .unassigned }
        return verified.contains(sessionID) ? .verifiedSession : .unverifiedSession
    }

    private static func mergeApproval(_ existing: PendingApproval?, _ incoming: PendingApproval,
                                      fromSnapshot: Bool) -> PendingApproval {
        guard var out = existing else { return incoming }
        if !incoming.toolName.isEmpty { out.toolName = incoming.toolName }
        if !incoming.toolArgs.isEmpty { out.toolArgs = incoming.toolArgs }
        if !incoming.message.isEmpty { out.message = incoming.message }
        if let risk = incoming.riskLevel, !risk.isEmpty { out.riskLevel = risk }
        if incoming.needsSecondConfirmation { out.needsSecondConfirmation = true }
        if let agent = incoming.agent, !agent.isEmpty { out.agent = agent }
        if let created = incoming.createdAt, !created.isEmpty { out.createdAt = created }
        if PendingKey.normalize(out.sessionId).isEmpty,
           !PendingKey.normalize(incoming.sessionId).isEmpty {
            out.sessionId = incoming.sessionId
        }
        if fromSnapshot {
            out.waiterDead = incoming.waiterDead
        } else if incoming.waiterDead {
            out.waiterDead = true
        }
        return out
    }

    private static func mergeQuestion(_ existing: PendingQuestion?, _ incoming: PendingQuestion) -> PendingQuestion {
        guard var out = existing else { return incoming }
        if incoming.questions.isEmpty == false, out.questions.isEmpty { out.questions = incoming.questions }
        if out.timeoutSeconds == nil { out.timeoutSeconds = incoming.timeoutSeconds }
        if let agent = incoming.agentKind, !agent.isEmpty { out.agentKind = agent }
        if let submitted = incoming.submitted, !submitted.isEmpty { out.submitted = submitted }
        if let created = incoming.createdAt, !created.isEmpty { out.createdAt = created }
        if PendingKey.normalize(out.sessionId).isEmpty,
           !PendingKey.normalize(incoming.sessionId).isEmpty {
            out.sessionId = incoming.sessionId
        }
        return out
    }

    private mutating func upsertApproval(_ row: PendingApproval, verified: Set<String>,
                                         source: PendingSource, now: Date) {
        let itemID = row.approvalId.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !itemID.isEmpty else { return }
        let sid = PendingKey.normalize(row.sessionId)
        let key = makeKey(itemID, sessionID: sid, kind: .approval)
        guard !handled.contains(key) else { return }
        let existing = entries[key]
        if existing != nil, source == .sse, existing?.sources.contains(source) == true {
            // 重复 SSE 帧只更新字段，不推进 arrival 代次。
        } else if existing != nil {
            // 已有条目由 SSE / 快照更新时保留首次到达代次，便于快照判定“在途新条目”。
        } else {
            sequence &+= 1
        }
        let seq = existing?.arrivedSeq ?? sequence
        let merged = Self.mergeApproval(existing?.approval, row, fromSnapshot: source == .snapshot)
        var sources = existing?.sources ?? []
        sources.insert(source)
        let owner = ownership(for: sid, verified: verified)
        let stale = merged.waiterDead || ApprovalWindow.isExpiredOffline(createdAt: merged.createdAt, now: now)
        entries[key] = PendingEntry(key: key, approval: merged, question: nil, sources: sources,
                                    ownership: owner, stale: stale, arrivedSeq: seq)
    }

    private mutating func upsertQuestion(_ row: PendingQuestion, verified: Set<String>, source: PendingSource) {
        let itemID = row.questionId.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !itemID.isEmpty else { return }
        let sid = PendingKey.normalize(row.sessionId)
        let key = makeKey(itemID, sessionID: sid, kind: .question)
        guard !handled.contains(key) else { return }
        let existing = entries[key]
        if existing == nil { sequence &+= 1 }
        let seq = existing?.arrivedSeq ?? sequence
        let merged = Self.mergeQuestion(existing?.question, row)
        var sources = existing?.sources ?? []
        sources.insert(source)
        entries[key] = PendingEntry(key: key, approval: nil, question: merged, sources: sources,
                                    ownership: ownership(for: sid, verified: verified), stale: false,
                                    arrivedSeq: seq)
    }

    public mutating func ingestSSEApproval(_ row: PendingApproval, verifiedSessionIDs: Set<String>, now: Date = Date()) {
        upsertApproval(row, verified: verifiedSessionIDs, source: .sse, now: now)
    }

    public mutating func ingestSSEQuestion(_ row: PendingQuestion, verifiedSessionIDs: Set<String>) {
        upsertQuestion(row, verified: verifiedSessionIDs, source: .sse)
    }

    @discardableResult
    public mutating func mergeApprovalsSnapshot(_ rows: [PendingApproval], verifiedSessionIDs: Set<String>,
                                                startedAt: UInt64, complete: Bool, now: Date = Date()) -> Int {
        var seen = Set<PendingKey>()
        for row in rows {
            let sid = PendingKey.normalize(row.sessionId)
            seen.insert(makeKey(row.approvalId, sessionID: sid, kind: .approval))
            upsertApproval(row, verified: verifiedSessionIDs, source: .snapshot, now: now)
        }
        guard complete else { return 0 }
        var removed = 0
        for (key, entry) in entries where key.accountID == accountID && key.kind == .approval {
            if !seen.contains(key), entry.arrivedSeq <= startedAt {
                entries[key] = nil
                if !handled.contains(key) { removed += 1 }
            }
        }
        return removed
    }

    @discardableResult
    public mutating func mergeQuestionsSnapshot(_ rows: [PendingQuestion], verifiedSessionIDs: Set<String>,
                                                startedAt: UInt64, complete: Bool) -> Int {
        var seen = Set<PendingKey>()
        for row in rows {
            let sid = PendingKey.normalize(row.sessionId)
            seen.insert(makeKey(row.questionId, sessionID: sid, kind: .question))
            upsertQuestion(row, verified: verifiedSessionIDs, source: .snapshot)
        }
        guard complete else { return 0 }
        var removed = 0
        for (key, entry) in entries where key.accountID == accountID && key.kind == .question {
            if !seen.contains(key), entry.arrivedSeq <= startedAt {
                entries[key] = nil
                if !handled.contains(key) { removed += 1 }
            }
        }
        return removed
    }

    /// 非完整观察（例如恢复流程顺手拉到的当前会话待办）只合并不删除。
    public mutating func observeApprovals(_ rows: [PendingApproval], verifiedSessionIDs: Set<String>, now: Date = Date()) {
        for row in rows { upsertApproval(row, verified: verifiedSessionIDs, source: .observed, now: now) }
    }

    public mutating func observeQuestions(_ rows: [PendingQuestion], verifiedSessionIDs: Set<String>) {
        for row in rows { upsertQuestion(row, verified: verifiedSessionIDs, source: .observed) }
    }

    public mutating func markHandled(_ key: PendingKey) {
        entries[key] = nil
        handled.insert(key)
        sequence &+= 1
    }

    public func entry(for approval: PendingApproval) -> PendingEntry? {
        makeEntryKey(itemID: approval.approvalId, sessionID: approval.sessionId, kind: .approval).flatMap { entries[$0] }
    }

    public func entry(for question: PendingQuestion) -> PendingEntry? {
        makeEntryKey(itemID: question.questionId, sessionID: question.sessionId, kind: .question).flatMap { entries[$0] }
    }

    public func key(approvalId: String, sessionId: String?) -> PendingKey {
        makeKey(approvalId, sessionID: sessionId, kind: .approval)
    }

    public func key(questionId: String, sessionId: String?) -> PendingKey {
        makeKey(questionId, sessionID: sessionId, kind: .question)
    }

    private func makeEntryKey(itemID: String, sessionID: String?, kind: PendingKind) -> PendingKey? {
        guard !itemID.isEmpty else { return nil }
        return makeKey(itemID, sessionID: sessionID, kind: kind)
    }

    public func approvals(forSession sessionID: String?) -> [PendingApproval] {
        guard let sessionID, !sessionID.isEmpty else { return [] }
        return entries.values
            .filter { $0.key.kind == .approval && $0.key.sessionID == sessionID && $0.ownership == .verifiedSession }
            .sorted { $0.arrivedSeq < $1.arrivedSeq }
            .compactMap(\.approval)
    }

    public func questions(forSession sessionID: String?) -> [PendingQuestion] {
        guard let sessionID, !sessionID.isEmpty else { return [] }
        return entries.values
            .filter { $0.key.kind == .question && $0.key.sessionID == sessionID && $0.ownership == .verifiedSession }
            .sorted { $0.arrivedSeq < $1.arrivedSeq }
            .compactMap(\.question)
    }

    public var unassignedEntries: [PendingEntry] {
        entries.values.filter { $0.ownership == .unassigned }.sorted { $0.arrivedSeq < $1.arrivedSeq }
    }

    public var unverifiedEntries: [PendingEntry] {
        entries.values.filter { $0.ownership == .unverifiedSession }.sorted { $0.arrivedSeq < $1.arrivedSeq }
    }

    public var allEntries: [PendingEntry] {
        entries.values.sorted { $0.arrivedSeq < $1.arrivedSeq }
    }
}

// MARK: - 通知

public struct TaskNotice: Equatable, Sendable {
    public let accountID: String
    public let sessionId: String
    public let taskId: String?
    public let state: TaskItem.State
    public let version: String

    public init(accountID: String, sessionId: String, taskId: String?, state: TaskItem.State, version: String) {
        self.accountID = accountID
        self.sessionId = sessionId
        self.taskId = taskId
        self.state = state
        self.version = version
    }

    public var dedupeKey: String {
        "\(accountID)|\(sessionId)|\(taskId ?? "")|\(state.rawValue)|\(version)"
    }

    public var title: String {
        switch state {
        case .succeeded: return "后台任务已完成"
        case .failed: return "后台任务失败"
        case .cancelled: return "后台任务已取消"
        default: return "后台任务状态更新"
        }
    }

    /// 锁屏/横幅只给通用描述，绝不带案名、会话标题、错误正文或工具参数。
    public var body: String {
        switch state {
        case .succeeded: return "一项后台任务已完成，打开法穿查看。"
        case .failed: return "一项后台任务未完成，打开法穿查看。"
        case .cancelled: return "一项后台任务已取消。"
        default: return "一项后台任务状态已更新，打开法穿查看。"
        }
    }

    public var userInfo: [String: String] {
        [
            "sessionId": sessionId,
            "accountID": accountID,
            "noticeID": dedupeKey,
        ]
    }
}

// MARK: - 动作回执

public enum TaskDecisionOutcome: Equatable, Sendable {
    case decided
    case rejected(message: String)
    case stale
    case failed(message: String)
}

public enum TaskAnswerOutcome: Equatable, Sendable {
    case answered
    case acceptedAfterTimeout(note: String)
    case failed(message: String)
    case stale
}

public enum TaskCancelOutcome: Equatable, Sendable {
    case cancelled
    case notCancelled(message: String)
    case runningUnsupported(message: String)
    case failed(message: String)
}

public struct PendingEvent: Equatable, Sendable {
    public var sessionId: String?
    public var approval: PendingApproval?
    public var question: PendingQuestion?

    public init(sessionId: String?, approval: PendingApproval? = nil, question: PendingQuestion? = nil) {
        self.sessionId = sessionId
        self.approval = approval
        self.question = question
    }
}

// MARK: - 应用级监控器

public protocol TaskMonitorAPI: Sendable {
    func listSessions(limit: Int, origin: String?, caseId: Int?, contractId: Int?) async throws -> [AgentSession]
    func taskStatus(sessionId: String) async throws -> AgentTaskReceipt
    func pendingApprovals() async throws -> [PendingApproval]
    func pendingQuestions() async throws -> [PendingQuestion]
    func decideApproval(approvalId: String, approved: Bool, reason: String) async throws -> ApprovalDecideResult
    func answerQuestion(questionId: String, answers: [QuestionAnswerItem], skipped: Bool) async throws -> QuestionAnswerReceipt
    func cancelTask(sessionId: String) async throws -> TaskCancelReceipt
    func fetchBackground(sessionId: String) async throws -> BackgroundOut
}

public protocol TaskMonitorClock: Sendable {
    func sleep(for duration: Duration) async throws
    func now() -> Date
}

public struct SystemTaskMonitorClock: TaskMonitorClock {
    public init() {}
    public func sleep(for duration: Duration) async throws { try await Task.sleep(for: duration) }
    public func now() -> Date { Date() }
}

public struct TaskPollingPolicy: Equatable, Sendable {
    public var activeInterval: Duration = .seconds(8)
    public var idleInterval: Duration = .seconds(30)
    public var maxBackoff: Duration = .seconds(60)
    public var sessionsLimit: Int = 200
    public var maxTaskDetailPerPass: Int = 4
    public var maxBackgroundPerPass: Int = 4

    public init(activeInterval: Duration = .seconds(8), idleInterval: Duration = .seconds(30),
                maxBackoff: Duration = .seconds(60), sessionsLimit: Int = 200,
                maxTaskDetailPerPass: Int = 4, maxBackgroundPerPass: Int = 4) {
        self.activeInterval = activeInterval
        self.idleInterval = idleInterval
        self.maxBackoff = maxBackoff
        self.sessionsLimit = sessionsLimit
        self.maxTaskDetailPerPass = maxTaskDetailPerPass
        self.maxBackgroundPerPass = maxBackgroundPerPass
    }

    public static let `default` = TaskPollingPolicy()
}

public struct TaskPresence: Equatable, Sendable {
    public var token: UUID
    public var windowVisible: Bool
    public var appActive: Bool
    public var botVisible: Bool

    public init(token: UUID, windowVisible: Bool, appActive: Bool, botVisible: Bool) {
        self.token = token
        self.windowVisible = windowVisible
        self.appActive = appActive
        self.botVisible = botVisible
    }
}

public enum TaskSyncState: Equatable, Sendable {
    case initial, fresh, stale, unauthorized
}

@MainActor
@Observable
public final class TaskMonitor {
    public private(set) var tasks: [TaskItem] = []
    public private(set) var pending: PendingIndex
    public private(set) var background: [String: BackgroundOut] = [:]
    public private(set) var sessionsState: TaskSyncState = .initial
    public private(set) var pendingState: TaskSyncState = .initial
    /// 最近一次同步失败的传输分类；`.stale` 语义不变，仅供横幅区分“离线/服务器不可达”与普通同步失败。
    public private(set) var lastSyncFailureKind: TransportFailureKind?
    public private(set) var backgroundState: TaskSyncState = .initial
    public private(set) var actionMessage: String?
    public private(set) var peerHandledNoticeCount = 0
    public private(set) var isRunning = false
    /// 是否有刷新轮在途（含已排队等待尾随刷新）。由 `refreshTask` / `queuedRefresh` 推导，
    /// 与 `waitUntilIdle()` 同口径，不额外维护第二份状态；供任务中心「同步中…」busy 态只读订阅。
    public var isRefreshing: Bool { refreshTask != nil || queuedRefresh }
    public private(set) var selectedSessionID: String?

    public var onNotice: ((TaskNotice) -> Void)?
    public var onTasksUpdated: (([TaskItem]) -> Void)?

    private let api: any TaskMonitorAPI
    private let accountID: String
    private let policy: TaskPollingPolicy
    private let clock: any TaskMonitorClock
    private var generation: UInt64 = 0
    private var refreshTask: Task<Void, Never>?
    private var timerTask: Task<Void, Never>?
    private var queuedRefresh = false
    private var consecutiveFailures = 0
    private var lastListedSessionIDs: Set<String> = []
    private var verifiedSessions: Set<String> = []
    private var knownTaskIDs: [String: String] = [:]
    private var terminalObserved: [String: TaskItem.State] = [:]
    private var activeObserved: Set<String> = []
    private var notified: Set<String> = []
    private var presences: [UUID: TaskPresence] = [:]
    private var selectedStreaming = false
    private var cancelling: Set<String> = []
    private var handlingApprovals: Set<String> = []
    private var handlingQuestions: Set<String> = []

    public init(api: any TaskMonitorAPI, account: AccountNamespace,
                policy: TaskPollingPolicy = .default, clock: any TaskMonitorClock = SystemTaskMonitorClock()) {
        self.api = api
        self.accountID = account.identifier
        self.policy = policy
        self.clock = clock
        self.pending = PendingIndex(accountID: account.identifier)
    }

    // MARK: Lifecycle / presence

    public func start() {
        guard !isRunning else { return }
        isRunning = true
        generation &+= 1
        queuedRefresh = false
        consecutiveFailures = 0
        triggerPass()
    }

    public func stop() {
        isRunning = false
        generation &+= 1
        queuedRefresh = false
        refreshTask?.cancel()
        refreshTask = nil
        timerTask?.cancel()
        timerTask = nil
        tasks = []
        pending = PendingIndex(accountID: accountID)
        background = [:]
        sessionsState = .initial
        pendingState = .initial
        backgroundState = .initial
        actionMessage = nil
        peerHandledNoticeCount = 0
        lastListedSessionIDs = []
        verifiedSessions = []
        knownTaskIDs = [:]
        terminalObserved = [:]
        activeObserved = []
        notified = []
        presences = [:]
        selectedSessionID = nil
        selectedStreaming = false
        cancelling = []
        handlingApprovals = []
        handlingQuestions = []
    }

    public func updatePresence(_ presence: TaskPresence) {
        let wasForeground = isForeground
        if presence.windowVisible && presence.appActive {
            presences[presence.token] = presence
        } else {
            presences[presence.token] = presence
        }
        let nowForeground = isForeground
        if nowForeground && !wasForeground {
            requestRefresh()
        } else if !nowForeground && wasForeground {
            timerTask?.cancel()
            timerTask = nil
        }
        selectedStreaming = presences.values.contains { $0.botVisible && $0.appActive } && selectedStreaming
    }

    public func removePresence(token: UUID) {
        presences.removeValue(forKey: token)
    }

    public func reportBusyStreaming(_ streaming: Bool) {
        selectedStreaming = streaming
    }

    public func updateBotSelection(sessionID: String?, streaming: Bool) {
        selectedSessionID = sessionID?.trimmingCharacters(in: .whitespacesAndNewlines)
        selectedStreaming = streaming
    }

    public func registerSessionIDs(_ ids: [String]) {
        for id in ids {
            let trimmed = id.trimmingCharacters(in: .whitespacesAndNewlines)
            if !trimmed.isEmpty { verifiedSessions.insert(trimmed) }
        }
    }

    public func clearActionMessage() {
        actionMessage = nil
    }

    public func clearPeerHandledNotices() {
        peerHandledNoticeCount = 0
    }

    // MARK: Hooks from CopilotStore

    public func observe(_ event: PendingEvent) {
        let now = clock.now()
        if let approval = event.approval {
            pending.ingestSSEApproval(approval, verifiedSessionIDs: verifiedSessions, now: now)
        }
        if let question = event.question {
            pending.ingestSSEQuestion(question, verifiedSessionIDs: verifiedSessions)
        }
    }

    public func observePending(approvals: [PendingApproval], questions: [PendingQuestion]) {
        let started = pending.beginSnapshot()
        if !approvals.isEmpty {
            pending.mergeApprovalsSnapshot(approvals, verifiedSessionIDs: verifiedSessions,
                                           startedAt: started, complete: false, now: clock.now())
        }
        if !questions.isEmpty {
            pending.mergeQuestionsSnapshot(questions, verifiedSessionIDs: verifiedSessions,
                                           startedAt: started, complete: false)
        }
    }

    public func markHandled(kind: PendingKind, itemID: String, sessionID: String?) {
        let key = PendingKey(accountID: accountID, sessionID: sessionID, kind: kind, itemID: itemID)
        pending.markHandled(key)
    }

    public func observe(receipt: AgentTaskReceipt) {
        guard !receipt.sessionId.isEmpty else { return }
        let state = TaskItem.State.parse(receipt.taskState)
        let item = TaskItem(
            sessionId: receipt.sessionId,
            taskId: receipt.taskId.isEmpty ? nil : receipt.taskId,
            title: receipt.title,
            state: state,
            scope: verifiedScope(for: receipt.sessionId),
            verification: .verifiedTask
        )
        verifiedSessions.insert(receipt.sessionId)
        if !receipt.taskId.isEmpty { knownTaskIDs[receipt.sessionId] = receipt.taskId }
        upsertTask(item)
        handleTransition(for: item)
        onTasksUpdated?(tasks)
    }

    // MARK: Queries

    public func approvals(forSession sessionID: String?) -> [PendingApproval] {
        pending.approvals(forSession: sessionID)
    }

    public func questions(forSession sessionID: String?) -> [PendingQuestion] {
        pending.questions(forSession: sessionID)
    }

    public func background(for sessionID: String?) -> BackgroundOut? {
        guard let sessionID, !sessionID.isEmpty else { return nil }
        return background[sessionID]
    }

    public func taskState(for sessionID: String) -> TaskItem.State? {
        tasks.first { $0.sessionId == sessionID }?.state
    }

    // MARK: Actions

    @discardableResult
    public func decide(approval: PendingApproval, approved: Bool, reason: String = "") async -> TaskDecisionOutcome {
        guard let entry = pending.entry(for: approval) else {
            actionMessage = "该审批已处理或等待重新同步。"
            return .stale
        }
        guard entry.isActionable else {
            actionMessage = entry.ownership == .verifiedSession ? "审批可能已失效，请先重新同步。" : "审批归属尚未确认，暂不能处理。"
            return .stale
        }
        guard handlingApprovals.insert(approval.approvalId).inserted else { return .stale }
        defer { handlingApprovals.remove(approval.approvalId) }
        do {
            let result = try await api.decideApproval(approvalId: approval.approvalId, approved: approved, reason: reason)
            guard result.success else {
                let message = result.error ?? "审批提交失败"
                actionMessage = message
                requestRefresh()
                return .rejected(message: message)
            }
            markHandled(kind: .approval, itemID: approval.approvalId, sessionID: approval.sessionId)
            actionMessage = nil
            requestRefresh()
            return .decided
        } catch {
            let message = Self.describe(error)
            actionMessage = message
            requestRefresh()
            return .failed(message: message)
        }
    }

    @discardableResult
    public func answer(question: PendingQuestion, answers: [QuestionAnswerItem], skipped: Bool = false) async -> TaskAnswerOutcome {
        guard let entry = pending.entry(for: question) else {
            actionMessage = "该提问已处理或等待重新同步。"
            return .stale
        }
        guard entry.isActionable else {
            actionMessage = "提问归属尚未确认，暂不能回答。"
            return .stale
        }
        guard handlingQuestions.insert(question.questionId).inserted else { return .stale }
        defer { handlingQuestions.remove(question.questionId) }
        do {
            let receipt = try await api.answerQuestion(questionId: question.questionId, answers: answers, skipped: skipped)
            if receipt.success {
                markHandled(kind: .question, itemID: question.questionId, sessionID: question.sessionId)
                actionMessage = nil
                requestRefresh()
                return .answered
            }
            if receipt.accepted == true {
                markHandled(kind: .question, itemID: question.questionId, sessionID: question.sessionId)
                let note = receipt.note?.isEmpty == false ? receipt.note! : "回答已记录，但本轮对话已按超时继续。"
                actionMessage = note
                requestRefresh()
                return .acceptedAfterTimeout(note: note)
            }
            let message = receipt.error ?? receipt.note ?? "提交答案失败"
            actionMessage = message
            requestRefresh()
            return .failed(message: message)
        } catch {
            let message = Self.describe(error)
            actionMessage = message
            requestRefresh()
            return .failed(message: message)
        }
    }

    @discardableResult
    public func cancelTask(sessionId: String) async -> TaskCancelOutcome {
        guard let item = tasks.first(where: { $0.sessionId == sessionId }),
              item.verification == .verifiedTask else {
            actionMessage = "未找到可取消的任务。"
            return .failed(message: "未找到可取消的任务。")
        }
        guard item.state.isActive else {
            actionMessage = "任务已结束，无需取消。"
            return .notCancelled(message: "任务已结束，无需取消。")
        }
        guard cancelling.insert(sessionId).inserted else {
            return .failed(message: "取消请求正在处理中。")
        }
        defer { cancelling.remove(sessionId) }
        do {
            let receipt = try await api.cancelTask(sessionId: sessionId)
            if receipt.success {
                applyCancelState(receipt.taskState.isEmpty ? "cancelled" : receipt.taskState, to: item)
                actionMessage = nil
                requestRefresh()
                return .cancelled
            }
            if !receipt.taskState.isEmpty, TaskItem.State.parse(receipt.taskState).isTerminal {
                applyCancelState(receipt.taskState, to: item)
            }
            let message = receipt.message.isEmpty ? "任务未能取消。" : receipt.message
            actionMessage = message
            requestRefresh()
            return .notCancelled(message: message)
        } catch FachuanAPIError.http(409, let body) {
            let message = Self.serverMessage(from: body) ?? "任务已开始，暂不支持中止。"
            actionMessage = message
            requestRefresh()
            return .runningUnsupported(message: message)
        } catch {
            let message = Self.describe(error)
            actionMessage = message
            requestRefresh()
            return .failed(message: message)
        }
    }

    private func applyCancelState(_ rawState: String, to item: TaskItem) {
        var updated = item
        let parsed = TaskItem.State.parse(rawState)
        if parsed != .unknown { updated.state = parsed }
        if let index = tasks.firstIndex(where: { $0.sessionId == item.sessionId }) {
            tasks[index] = updated
        }
        handleTransition(for: updated)
        onTasksUpdated?(tasks)
    }

    // MARK: Refresh loop

    public func requestRefresh() {
        guard isRunning else { return }
        queuedRefresh = true
        timerTask?.cancel()
        timerTask = nil
        if refreshTask == nil {
            queuedRefresh = false
            triggerPass()
        }
    }

    /// 测试或显式“立即刷新”入口：等待当前在途轮结束后再返回。
    public func refreshNow() async {
        requestRefresh()
        await waitUntilIdle()
    }

    public func waitUntilIdle() async {
        while refreshTask != nil || queuedRefresh {
            try? await Task.sleep(for: .milliseconds(2))
        }
    }

    private var isForeground: Bool {
        if presences.isEmpty { return true }
        return presences.values.contains { $0.windowVisible && $0.appActive }
    }

    private func triggerPass() {
        guard isRunning, refreshTask == nil else { return }
        timerTask?.cancel()
        timerTask = nil
        let gen = generation
        refreshTask = Task { [weak self] in
            guard let self else { return }
            await self.performPass(gen: gen)
            self.refreshTask = nil
            guard self.isRunning, gen == self.generation else { return }
            if self.queuedRefresh {
                self.queuedRefresh = false
                self.triggerPass()
            } else {
                self.scheduleNext(gen: gen)
            }
        }
    }

    private func scheduleNext(gen: UInt64) {
        timerTask?.cancel()
        timerTask = nil
        guard isRunning, gen == generation, isForeground else { return }
        let delay = nextDelay()
        let clock = self.clock
        timerTask = Task { [weak self] in
            do { try await clock.sleep(for: delay) } catch { return }
            guard !Task.isCancelled else { return }
            self?.triggerPass()
        }
    }

    private func nextDelay() -> Duration {
        let hasActiveWork = tasks.contains { $0.state.isActive }
            || pending.entries.values.contains { $0.isActionable && $0.ownership == .verifiedSession }
            || background.values.contains { $0.running > 0 }
            || selectedStreaming
        let base = Self.seconds(hasActiveWork ? policy.activeInterval : policy.idleInterval)
        let exponent = min(consecutiveFailures, 3)
        let scaled = base * Double(1 << exponent)
        return .seconds(min(Self.seconds(policy.maxBackoff), scaled))
    }

    private static func seconds(_ duration: Duration) -> Double {
        let components = duration.components
        return Double(components.seconds) + Double(components.attoseconds) / 1e18
    }

    private func performPass(gen: UInt64) async {
        guard isRunning, gen == generation else { return }
        var failed = false

        // 1) 会话列表 → 任务状态
        do {
            let rows = try await api.listSessions(limit: policy.sessionsLimit, origin: nil, caseId: nil, contractId: nil)
            guard isRunning, gen == generation, !Task.isCancelled else { return }
            sessionsState = .fresh
            lastSyncFailureKind = nil
            await applySessionRows(rows)
        } catch {
            guard isRunning, gen == generation else { return }
            sessionsState = Self.isUnauthorized(error) ? .unauthorized : .stale
            lastSyncFailureKind = Self.connectivityFailureKind(error)
            failed = true
        }

        // 2) 活跃但不在列表窗口内的已知任务：按 session_id 定向补查
        if await refreshMissingActiveTasks(gen: gen) { failed = true }

        // 3) 待办快照
        if await refreshPendingSnapshots(gen: gen) { failed = true }

        // 4) 只为需要的会话拉 /background
        if await refreshBackground(gen: gen) { failed = true }

        guard isRunning, gen == generation else { return }
        consecutiveFailures = failed ? consecutiveFailures + 1 : 0
        if sessionsState == .fresh { onTasksUpdated?(tasks) }
    }

    private func applySessionRows(_ rows: [AgentSession]) async {
        var listed = Set<String>()
        var updated = false
        for row in rows {
            let sid = row.sessionId.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !sid.isEmpty else { continue }
            listed.insert(sid)
            if row.businessScope != nil { verifiedSessions.insert(sid) }
            guard row.origin == "task" else { continue }
            let parsed = TaskItem.State.parse(row.taskState)
            let taskId = row.taskId?.trimmingCharacters(in: .whitespacesAndNewlines)
            let normalizedTaskID = (taskId?.isEmpty == false) ? taskId : nil
            let baseKey = activeKey(sessionId: sid, taskId: normalizedTaskID)
            // 终态粘滞：同一任务已观察到的终态不被后到的旧列表降回运行中。
            let resolved: TaskItem.State
            if let prior = terminalObserved[baseKey], prior.isTerminal, parsed.isActive || parsed == .unknown {
                resolved = prior
            } else {
                resolved = parsed
                if parsed.isTerminal { terminalObserved[baseKey] = parsed }
            }
            let item = TaskItem(
                sessionId: sid,
                taskId: normalizedTaskID,
                title: row.title,
                state: resolved,
                taskError: row.taskError,
                taskFinishedAt: row.taskFinishedAt,
                updatedAt: row.updatedAt,
                scope: row.businessScope,
                verification: .verifiedTask
            )
            if let normalizedTaskID { knownTaskIDs[sid] = normalizedTaskID }
            upsertTask(item)
            handleTransition(for: item)
            updated = true
        }
        lastListedSessionIDs = listed
        if updated || !rows.isEmpty {
            // 不在 task 列表里的旧任务：列表成功返回时不能直接删除；终态保留，未知保留待复核。
        }
    }

    private func refreshMissingActiveTasks(gen: UInt64) async -> Bool {
        let missing = tasks.filter { item in
            item.verification == .verifiedTask && item.state.isActive && !lastListedSessionIDs.contains(item.sessionId)
        }.prefix(policy.maxTaskDetailPerPass)
        var failed = false
        for item in missing {
            do {
                let receipt = try await api.taskStatus(sessionId: item.sessionId)
                guard isRunning, gen == generation else { return failed }
                guard receipt.sessionId == item.sessionId else {
                    failed = true
                    continue
                }
                let receiptTaskId = receipt.taskId.trimmingCharacters(in: .whitespacesAndNewlines)
                guard !receiptTaskId.isEmpty else {
                    failed = true
                    markUnavailable(item.sessionId)
                    continue
                }
                if let old = item.taskId, !old.isEmpty, old != receiptTaskId {
                    // 同一 session 的关键任务编号变了：不把旧状态套到新任务上，等下一轮列表核实。
                    failed = true
                    markUnavailable(item.sessionId)
                    continue
                }
                let state = TaskItem.State.parse(receipt.taskState)
                var updated = item
                updated.taskId = receiptTaskId
                if !receipt.title.isEmpty { updated.title = receipt.title }
                let baseKey = activeKey(sessionId: item.sessionId, taskId: receiptTaskId)
                if let prior = terminalObserved[baseKey], prior.isTerminal, state.isActive || state == .unknown {
                    updated.state = prior
                } else {
                    updated.state = state
                    if state.isTerminal { terminalObserved[baseKey] = state }
                }
                updated.verification = .verifiedTask
                knownTaskIDs[item.sessionId] = receiptTaskId
                upsertTask(updated)
                handleTransition(for: updated)
            } catch {
                guard isRunning, gen == generation else { return failed }
                failed = true
                if Self.isUnauthorized(error) { sessionsState = .unauthorized }
                if case FachuanAPIError.http(404, _) = error { markUnavailable(item.sessionId) }
            }
        }
        return failed
    }

    private func markUnavailable(_ sessionID: String) {
        guard let index = tasks.firstIndex(where: { $0.sessionId == sessionID }) else { return }
        tasks[index].verification = .unavailable
    }

    private func refreshPendingSnapshots(gen: UInt64) async -> Bool {
        var failed = false
        let startedApprovals = pending.beginSnapshot()
        do {
            let approvals = try await api.pendingApprovals()
            guard isRunning, gen == generation, !Task.isCancelled else { return failed }
            let removedApprovals = pending.mergeApprovalsSnapshot(approvals, verifiedSessionIDs: verifiedSessions,
                                           startedAt: startedApprovals, complete: true, now: clock.now())
            if removedApprovals > 0 { peerHandledNoticeCount += removedApprovals }
            if pendingState != .unauthorized { pendingState = .fresh }
        } catch {
            guard isRunning, gen == generation else { return failed }
            failed = true
            pendingState = Self.isUnauthorized(error) ? .unauthorized : .stale
            lastSyncFailureKind = Self.connectivityFailureKind(error)
        }
        let startedQuestions = pending.beginSnapshot()
        do {
            let questions = try await api.pendingQuestions()
            guard isRunning, gen == generation, !Task.isCancelled else { return failed }
            // 后端 /questions/pending 固定 limit=20：满 20 条不能当作完整快照删缺席项。
            let removedQuestions = pending.mergeQuestionsSnapshot(questions, verifiedSessionIDs: verifiedSessions,
                                           startedAt: startedQuestions, complete: questions.count < 20)
            if removedQuestions > 0 { peerHandledNoticeCount += removedQuestions }
            if pendingState != .unauthorized { pendingState = .fresh }
        } catch {
            guard isRunning, gen == generation else { return failed }
            failed = true
            pendingState = Self.isUnauthorized(error) ? .unauthorized : .stale
            lastSyncFailureKind = Self.connectivityFailureKind(error)
        }
        return failed
    }

    private func refreshBackground(gen: UInt64) async -> Bool {
        var targets: [String] = []
        let botVisible = presences.isEmpty || presences.values.contains { $0.windowVisible && $0.appActive && $0.botVisible }
        if botVisible, let selected = selectedSessionID, !selected.isEmpty,
           verifiedSessions.contains(selected) || lastListedSessionIDs.contains(selected) {
            targets.append(selected)
        }
        for (sid, out) in background where out.running > 0 && !targets.contains(sid) {
            if verifiedSessions.contains(sid) || lastListedSessionIDs.contains(sid) {
                targets.append(sid)
            }
        }
        targets = Array(targets.prefix(policy.maxBackgroundPerPass))
        var failed = false
        for sid in targets {
            do {
                let out = try await api.fetchBackground(sessionId: sid)
                guard isRunning, gen == generation else { return failed }
                guard out.sessionId == sid else { failed = true; continue }
                background[sid] = out
            } catch {
                guard isRunning, gen == generation else { return failed }
                failed = true
                if Self.isUnauthorized(error) { backgroundState = .unauthorized }
                else { backgroundState = .stale }
                continue
            }
        }
        if !failed && (pendingState == .fresh || targets.isEmpty) { backgroundState = .fresh }
        return failed
    }

    private func upsertTask(_ item: TaskItem) {
        if let index = tasks.firstIndex(where: { $0.sessionId == item.sessionId }) {
            tasks[index] = item
        } else {
            tasks.append(item)
        }
        tasks.sort { ($0.updatedAt ?? "") > ($1.updatedAt ?? "") }
    }

    private func verifiedScope(for sessionID: String) -> SessionScope? {
        tasks.first { $0.sessionId == sessionID }?.scope
    }

    private func activeKey(sessionId: String, taskId: String?) -> String {
        "\(sessionIDKey(sessionId))|\(taskId ?? "")"
    }

    private func sessionIDKey(_ sessionId: String) -> String {
        "\(accountID)|\(sessionId)"
    }

    private func handleTransition(for item: TaskItem) {
        let baseKey = activeKey(sessionId: item.sessionId, taskId: item.taskId)
        if item.state.isActive {
            activeObserved.insert(baseKey)
            return
        }
        guard item.state.isTerminal else { return }
        terminalObserved[baseKey] = item.state
        guard activeObserved.remove(baseKey) != nil else { return }
        let notice = TaskNotice(accountID: accountID, sessionId: item.sessionId, taskId: item.taskId,
                                state: item.state, version: item.terminalVersion)
        guard notified.insert(notice.dedupeKey).inserted else { return }
        onNotice?(notice)
    }

    /// `APIClient` 会把 `URLError` 包装成 `FachuanAPIError.network(_, urlErrorCode:)`，
    /// 因此必须先解出保留的错误码再分类；直接抛裸 `URLError` 的调用方仍然兼容。
    /// 设备路径不在 TaskMonitor 手里，按 `.satisfied` 分类：`.notConnectedToInternet`
    /// 等纯离线码仍映射 `.offline`，超时/连接失败映射服务器不可达。
    private static func connectivityFailureKind(_ error: Error) -> TransportFailureKind? {
        if let apiError = error as? FachuanAPIError,
           case .network(_, let urlErrorCode) = apiError,
           let code = urlErrorCode {
            return TransportFailureClassifier.classify(URLError(code), path: .satisfied)
        }
        if let urlError = error as? URLError {
            return TransportFailureClassifier.classify(urlError, path: .satisfied)
        }
        return nil
    }

    private static func isUnauthorized(_ error: Error) -> Bool {
        if let apiError = error as? FachuanAPIError {
            switch apiError {
            case .unauthorized: return true
            case .http(let status, _): return status == 401 || status == 403
            default: return false
            }
        }
        return false
    }

    private static func describe(_ error: Error) -> String {
        if let apiError = error as? FachuanAPIError {
            return apiError.errorDescription ?? "请求失败"
        }
        return error.localizedDescription
    }

    private static func serverMessage(from body: String) -> String? {
        guard let data = body.data(using: .utf8),
              let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return nil }
        if let detail = object["detail"] as? String { return detail }
        if let message = object["message"] as? String { return message }
        return nil
    }
}
