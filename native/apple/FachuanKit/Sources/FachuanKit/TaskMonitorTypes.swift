import Foundation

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

    /// 非完整观察（`complete == false`，或快照满额可能被截断）只合并不删除。
    public mutating func observeApprovals(_ rows: [PendingApproval], verifiedSessionIDs: Set<String>, now: Date = Date()) {
        for row in rows { upsertApproval(row, verified: verifiedSessionIDs, source: .observed, now: now) }
    }

    public mutating func observeQuestions(_ rows: [PendingQuestion], verifiedSessionIDs: Set<String>) {
        for row in rows { upsertQuestion(row, verified: verifiedSessionIDs, source: .observed) }
    }

    /// 观察型完整快照的收敛（`TaskMonitor.observePending` 用）：合并本次观察到的条目，并在
    /// `complete` 时移除本次缺席的条目。
    ///
    /// 与轮询快照（`mergeApprovalsSnapshot`）不同，观察回调只传数组、不携带发起前代次，
    /// 因此不能无条件删除：纯 SSE 新到的条目（`sources == [.sse]`）可能是在拉取在途期间
    /// 才到达的（服务端记录早于 SSE 落库，但响应可能先于记录可见），误删会让刚到的审批
    /// 从内联条上消失。这里只移除此前已被某次服务端快照确认过（`sources` 含 `.snapshot`
    /// 或 `.observed`）的缺席条目；纯 SSE 新条目留给下一轮带 `startedAt` 的轮询快照判定。
    @discardableResult
    public mutating func mergeObservedApprovalsSnapshot(_ rows: [PendingApproval], verifiedSessionIDs: Set<String>,
                                                        complete: Bool, now: Date = Date()) -> Int {
        var seen = Set<PendingKey>()
        for row in rows {
            let sid = PendingKey.normalize(row.sessionId)
            seen.insert(makeKey(row.approvalId, sessionID: sid, kind: .approval))
            upsertApproval(row, verified: verifiedSessionIDs, source: .observed, now: now)
        }
        guard complete else { return 0 }
        var removed = 0
        for (key, entry) in entries where key.accountID == accountID && key.kind == .approval {
            guard !seen.contains(key), entry.sources.contains(.snapshot) || entry.sources.contains(.observed) else { continue }
            entries[key] = nil
            if !handled.contains(key) { removed += 1 }
        }
        return removed
    }

    @discardableResult
    public mutating func mergeObservedQuestionsSnapshot(_ rows: [PendingQuestion], verifiedSessionIDs: Set<String>,
                                                        complete: Bool) -> Int {
        var seen = Set<PendingKey>()
        for row in rows {
            let sid = PendingKey.normalize(row.sessionId)
            seen.insert(makeKey(row.questionId, sessionID: sid, kind: .question))
            upsertQuestion(row, verified: verifiedSessionIDs, source: .observed)
        }
        guard complete else { return 0 }
        var removed = 0
        for (key, entry) in entries where key.accountID == accountID && key.kind == .question {
            guard !seen.contains(key), entry.sources.contains(.snapshot) || entry.sources.contains(.observed) else { continue }
            entries[key] = nil
            if !handled.contains(key) { removed += 1 }
        }
        return removed
    }

    /// 会话归属确认后，把此前因归属未确认而暂存（`.unverifiedSession`）的同会话条目转为可行动。
    /// 空 sessionID 的 `.unassigned` 条目永不被这里确认（无会话可证明归属）。
    @discardableResult
    public mutating func claimVerifiedSessions(_ verifiedSessionIDs: Set<String>) -> Int {
        guard !verifiedSessionIDs.isEmpty else { return 0 }
        var claimed = 0
        for (key, var entry) in entries where entry.ownership == .unverifiedSession {
            guard !key.sessionID.isEmpty, verifiedSessionIDs.contains(key.sessionID) else { continue }
            entry.ownership = .verifiedSession
            entries[key] = entry
            claimed += 1
        }
        return claimed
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

// MARK: - 通知与动作回执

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

// MARK: - 监控器协议与策略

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

// MARK: - NOW-2/3：回答完成 + 审批/提问到达通知（固定通用文案 + 去重键）与运行中防睡眠纯逻辑

/// 本轮回答终态（只用于通知文案分流，绝不携带正文/提问/标题）。
public enum RunFinishOutcome: String, Equatable, Sendable {
    /// 流式成功结束（含 degraded 降级完成）。
    case completed
    /// 未完成（error / needsSync / retryable / 创建失败等）。
    case failed
    /// 用户主动停止或停止前取消。
    case stopped
}

/// 回答终态回调载荷：只带不透明 ID 与结果枚举，绝不含回答正文、提问原文、会话标题或工具参数。
public struct RunFinishNotice: Equatable, Sendable {
    public let sessionId: String
    public let runId: UUID
    public let outcome: RunFinishOutcome

    public init(sessionId: String, runId: UUID, outcome: RunFinishOutcome) {
        self.sessionId = sessionId
        self.runId = runId
        self.outcome = outcome
    }
}

/// 三类通知（回答完成 / 审批到达 / 提问到达）的固定通用文案与去重键。
/// 全部为常量文案：绝不拼接案名、会话标题、提问正文、工具名/参数、文件路径或错误原文。
public enum AppNoticeCopy {
    public static func answerKind(_ outcome: RunFinishOutcome) -> String {
        switch outcome {
        case .completed: return "answer_completed"
        case .failed: return "answer_failed"
        case .stopped: return "answer_stopped"
        }
    }

    public static func answerTitle(_ outcome: RunFinishOutcome) -> String {
        switch outcome {
        case .completed: return "回答已完成"
        case .failed: return "回答生成失败"
        case .stopped: return "回答已停止"
        }
    }

    public static func answerBody(_ outcome: RunFinishOutcome) -> String {
        switch outcome {
        case .completed: return "法穿已回答，打开查看。"
        case .failed: return "本轮回答未完成，打开法穿查看。"
        case .stopped: return "本轮回答已停止，打开法穿查看。"
        }
    }

    public static func pendingTitle(_ kind: PendingKind) -> String {
        switch kind {
        case .approval: return "需要审批"
        case .question: return "需要回答提问"
        }
    }

    public static func pendingBody(_ kind: PendingKind) -> String {
        switch kind {
        case .approval: return "有一项操作等待你确认，打开法穿查看。"
        case .question: return "有一个提问等待你回答，打开法穿查看。"
        }
    }

    /// 回答完成去重键：同一账号 + 同一会话 + 同一 run 只提醒一次。
    public static func answerDedupeKey(accountID: String, sessionId: String, runId: UUID) -> String {
        "\(accountID)|answer|\(sessionId)|\(runId.uuidString)"
    }

    /// 审批/提问到达去重键：SSE 重放同一 approvalId/questionId 只提醒一次。
    public static func pendingDedupeKey(accountID: String, kind: PendingKind, sessionId: String, itemID: String) -> String {
        "\(accountID)|pending|\(kind.rawValue)|\(sessionId)|\(itemID)"
    }
}

/// 有上限的通知去重键集合（先进先出淘汰），避免长会话期间无限增长。
public struct NoticeDeduplicator: Equatable, Sendable {
    public let capacity: Int
    private var keys: Set<String> = []
    private var order: [String] = []

    public init(capacity: Int = 256) {
        self.capacity = max(1, capacity)
    }

    /// 首次出现返回 true；重复键返回 false（调用方据此跳过通知）。
    @discardableResult
    public mutating func insert(_ key: String) -> Bool {
        guard !keys.contains(key) else { return false }
        keys.insert(key)
        order.append(key)
        if order.count > capacity {
            let evicted = order.removeFirst()
            keys.remove(evicted)
        }
        return true
    }

    public mutating func remove(_ key: String) {
        guard keys.remove(key) != nil else { return }
        order.removeAll { $0 == key }
    }

    public mutating func removeAll() {
        keys.removeAll()
        order.removeAll()
    }

    public func contains(_ key: String) -> Bool { keys.contains(key) }
    public var count: Int { keys.count }
}

/// 运行中防睡眠断言状态机（NOW-3）：活跃 run 数 > 0 恰好持有一个 activity，归零/释放时结束。
/// begin/end 闭包注入（生产走 `ProcessInfo.beginActivity(.idleSystemSleepDisabled)`，单测注入计数替身）。
/// `@unchecked Sendable`：只由主线程状态驱动；`AppModel.deinit` 兜底释放时读取。
public final class PowerAssertionState: @unchecked Sendable {
    private let begin: () -> Void
    private let end: () -> Void
    private var activeRuns = 0
    public private(set) var isHolding = false
    public private(set) var beginCount = 0
    public private(set) var endCount = 0

    public init(begin: @escaping () -> Void, end: @escaping () -> Void) {
        self.begin = begin
        self.end = end
    }

    public static func shouldHold(activeRuns: Int) -> Bool { activeRuns > 0 }

    /// 活跃 run 数变化：>0 时只 begin 一次（重复变化不重复 begin）；归零时只 end 一次。
    public func update(activeRuns count: Int) {
        let clamped = max(0, count)
        activeRuns = clamped
        guard Self.shouldHold(activeRuns: clamped) else {
            release()
            return
        }
        guard !isHolding else { return }
        isHolding = true
        beginCount += 1
        begin()
    }

    /// 幂等释放（退登 / 账号交接 / AppModel 释放兜底）。
    public func release() {
        activeRuns = 0
        guard isHolding else { return }
        isHolding = false
        endCount += 1
        end()
    }
}
