import Foundation
import Observation

@MainActor
@Observable
public final class TaskMonitor {
    public internal(set) var tasks: [TaskItem] = []
    public internal(set) var pending: PendingIndex
    public internal(set) var background: [String: BackgroundOut] = [:]
    public internal(set) var sessionsState: TaskSyncState = .initial
    public internal(set) var pendingState: TaskSyncState = .initial
    /// 最近一次同步失败的传输分类；`.stale` 语义不变，仅供横幅区分“离线/服务器不可达”与普通同步失败。
    public internal(set) var lastSyncFailureKind: TransportFailureKind?
    public internal(set) var backgroundState: TaskSyncState = .initial
    public internal(set) var actionMessage: String?
    public internal(set) var peerHandledNoticeCount = 0
    public internal(set) var isRunning = false
    /// 是否有刷新轮在途（含已排队等待尾随刷新）。由 `refreshTask` / `queuedRefresh` 推导，
    /// 与 `waitUntilIdle()` 同口径，不额外维护第二份状态；供任务中心「同步中…」busy 态只读订阅。
    public var isRefreshing: Bool { refreshTask != nil || queuedRefresh }
    public internal(set) var selectedSessionID: String?

    public var onNotice: ((TaskNotice) -> Void)?
    public var onTasksUpdated: (([TaskItem]) -> Void)?

    let api: any TaskMonitorAPI
    let accountID: String
    let policy: TaskPollingPolicy
    let clock: any TaskMonitorClock
    var generation: UInt64 = 0
    var refreshTask: Task<Void, Never>?
    var timerTask: Task<Void, Never>?
    var queuedRefresh = false
    var consecutiveFailures = 0
    var lastListedSessionIDs: Set<String> = []
    var verifiedSessions: Set<String> = []
    var knownTaskIDs: [String: String] = [:]
    var terminalObserved: [String: TaskItem.State] = [:]
    var activeObserved: Set<String> = []
    var notified: Set<String> = []
    var presences: [UUID: TaskPresence] = [:]
    var selectedStreaming = false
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
        presences[presence.token] = presence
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
        var newlyVerified = Set<String>()
        for id in ids {
            let trimmed = id.trimmingCharacters(in: .whitespacesAndNewlines)
            if !trimmed.isEmpty, verifiedSessions.insert(trimmed).inserted { newlyVerified.insert(trimmed) }
        }
        // 归属确认后，此前已按 SSE 到达但标为 .unverifiedSession 的同会话待办应立即转为
        // 可行动，而不是等下一轮待办快照重新 upsert ownership（首轮新建会话的审批/提问就靠这条兜底）。
        pending.claimVerifiedSessions(newlyVerified)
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

    /// 应用级待办观察快照：`CopilotStore+Recovery.refreshPending` 只在 `/approvals/pending`
    /// 与 `/questions/pending` 都成功拉到时才调用（失败路径不调用，避免把失败当空结果误删）。
    /// `complete: true`（默认）按完整快照移除本次缺席、且此前已被服务端快照确认过的条目；
    /// 返回满额（审批 100 / 提问 20）视为可能被截断，不做缺席删除。
    /// 这里的删除不计入 `peerHandledNoticeCount`（恢复观察可能只是过期/超时，不能断言是“其他端已处理”）。
    public func observePending(approvals: [PendingApproval], questions: [PendingQuestion], complete: Bool = true) {
        let now = clock.now()
        if complete {
            pending.mergeObservedApprovalsSnapshot(approvals, verifiedSessionIDs: verifiedSessions,
                                                   complete: approvals.count < Self.approvalSnapshotLimit, now: now)
            pending.mergeObservedQuestionsSnapshot(questions, verifiedSessionIDs: verifiedSessions,
                                                   complete: questions.count < Self.questionSnapshotLimit)
        } else {
            pending.observeApprovals(approvals, verifiedSessionIDs: verifiedSessions, now: now)
            pending.observeQuestions(questions, verifiedSessionIDs: verifiedSessions)
        }
    }

    /// 后端 `/approvals/pending`（`list_pending_for_user` `[:100]`）与 `/questions/pending`（`[:20]`）的返回上限。
    static let approvalSnapshotLimit = 100
    static let questionSnapshotLimit = 20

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
        if verifiedSessions.insert(receipt.sessionId).inserted {
            pending.claimVerifiedSessions([receipt.sessionId])
        }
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
}
