import XCTest
@testable import FachuanKit

/// 可控时钟：记录每次请求的延迟，测试可推进一步触发下一轮。
/// 用锁而不是 actor，以满足 `TaskMonitorClock` 的 Sendable 约束。
final class ManualTaskMonitorClock: TaskMonitorClock, @unchecked Sendable {
    private let lock = NSLock()
    private var pending: [(Duration, CheckedContinuation<Void, Error>)] = []
    private var recordedStorage: [Duration] = []
    private let nowDate = Date(timeIntervalSince1970: 1_800_000_000)

    var recorded: [Duration] { lock.withLock { recordedStorage } }

    func sleep(for duration: Duration) async throws {
        try await withCheckedThrowingContinuation { (cont: CheckedContinuation<Void, Error>) in
            lock.withLock {
                recordedStorage.append(duration)
                pending.append((duration, cont))
            }
        }
    }

    func now() -> Date { nowDate }

    /// 释放当前挂起的 sleep（模拟定时器到点）。
    func fireNext() {
        let item: (Duration, CheckedContinuation<Void, Error>)? = lock.withLock {
            guard !pending.isEmpty else { return nil }
            return pending.removeFirst()
        }
        item?.1.resume()
    }

    func waitForSleep(count: Int, timeout: TimeInterval = 2) async -> Bool {
        let deadline = Date().addingTimeInterval(timeout)
        while Date() < deadline {
            if recorded.count >= count { return true }
            try? await Task.sleep(for: .milliseconds(2))
        }
        return recorded.count >= count
    }

    func resetRecorded() { lock.withLock { recordedStorage = [] } }
}

actor MockTaskMonitorAPI: TaskMonitorAPI {
    var sessions: [AgentSession]
    var approvals: [PendingApproval]
    var questions: [PendingQuestion]
    var taskDetails: [String: AgentTaskReceipt]
    var backgrounds: [String: BackgroundOut]
    var cancelReceipt = TaskCancelReceipt(success: true, taskState: "cancelled")
    var cancelError: FachuanAPIError?
    var decideResult = ApprovalDecideResult(success: true, approved: true, error: nil)
    var answerReceipt = QuestionAnswerReceipt(success: true, accepted: true, note: nil, error: nil)
    var listError: FachuanAPIError?
    var pendingError: FachuanAPIError?
    var backgroundError: FachuanAPIError?
    var taskDetailError: FachuanAPIError?

    var listCalls: [(Int, String?)] = []
    var taskStatusCalls: [String] = []
    var pendingApprovalCalls = 0
    var pendingQuestionCalls = 0
    var backgroundCalls: [String] = []
    var cancelCalls: [String] = []
    var decideCalls: [(String, Bool, String)] = []
    var answerCalls: [(String, [QuestionAnswerItem], Bool)] = []
    private(set) var activeLists = 0
    private(set) var maxConcurrentLists = 0

    init(sessions: [AgentSession] = [], approvals: [PendingApproval] = [], questions: [PendingQuestion] = []) {
        self.sessions = sessions
        self.approvals = approvals
        self.questions = questions
        self.taskDetails = [:]
        self.backgrounds = [:]
    }

    func setSessions(_ rows: [AgentSession]) { sessions = rows }
    func setApprovals(_ rows: [PendingApproval]) { approvals = rows }
    func setQuestions(_ rows: [PendingQuestion]) { questions = rows }
    func setTaskDetail(_ receipt: AgentTaskReceipt, for id: String) { taskDetails[id] = receipt }
    func setBackground(_ out: BackgroundOut, for id: String) { backgrounds[id] = out }
    func setCancelReceipt(_ receipt: TaskCancelReceipt) { cancelReceipt = receipt }
    func setCancelError(_ error: FachuanAPIError?) { cancelError = error }
    func setDecideResult(_ result: ApprovalDecideResult) { decideResult = result }
    func setAnswerReceipt(_ receipt: QuestionAnswerReceipt) { answerReceipt = receipt }
    func setListError(_ error: FachuanAPIError?) { listError = error }
    func setPendingError(_ error: FachuanAPIError?) { pendingError = error }
    func setBackgroundError(_ error: FachuanAPIError?) { backgroundError = error }

    /// 测试用闩：开启后 `listSessions` 悬停在途中，直到 `releaseListGate()`，用于观察 busy 态。
    private var listGateEnabled = false
    private var listGateWaiters: [CheckedContinuation<Void, Never>] = []
    func setListGate(_ enabled: Bool) { listGateEnabled = enabled }
    func releaseListGate() {
        listGateEnabled = false
        let waiters = listGateWaiters
        listGateWaiters = []
        waiters.forEach { $0.resume() }
    }

    func listSessions(limit: Int, origin: String?, caseId: Int?, contractId: Int?) async throws -> [AgentSession] {
        listCalls.append((limit, origin))
        activeLists += 1
        maxConcurrentLists = max(maxConcurrentLists, activeLists)
        if listGateEnabled {
            await withCheckedContinuation { (continuation: CheckedContinuation<Void, Never>) in
                listGateWaiters.append(continuation)
            }
        }
        defer { activeLists -= 1 }
        if let listError { throw listError }
        return sessions
    }

    func taskStatus(sessionId: String) async throws -> AgentTaskReceipt {
        taskStatusCalls.append(sessionId)
        if let taskDetailError { throw taskDetailError }
        if let detail = taskDetails[sessionId] { return detail }
        throw FachuanAPIError.http(status: 404, body: "{}")
    }

    func pendingApprovals() async throws -> [PendingApproval] {
        pendingApprovalCalls += 1
        if let pendingError { throw pendingError }
        return approvals
    }

    func pendingQuestions() async throws -> [PendingQuestion] {
        pendingQuestionCalls += 1
        if let pendingError { throw pendingError }
        return questions
    }

    func decideApproval(approvalId: String, approved: Bool, reason: String) async throws -> ApprovalDecideResult {
        decideCalls.append((approvalId, approved, reason))
        return decideResult
    }

    func answerQuestion(questionId: String, answers: [QuestionAnswerItem], skipped: Bool) async throws -> QuestionAnswerReceipt {
        answerCalls.append((questionId, answers, skipped))
        return answerReceipt
    }

    func cancelTask(sessionId: String) async throws -> TaskCancelReceipt {
        cancelCalls.append(sessionId)
        if let cancelError { throw cancelError }
        return cancelReceipt
    }

    func fetchBackground(sessionId: String) async throws -> BackgroundOut {
        backgroundCalls.append(sessionId)
        if let backgroundError { throw backgroundError }
        return backgrounds[sessionId] ?? BackgroundOut(sessionId: sessionId)
    }
}

@MainActor
final class StateTaskMonitorTests: XCTestCase {
    private let account = AccountNamespace(apiURL: URL(string: "https://h1.test/api/v1")!, userID: 1)

    private func task(_ id: String, state: String, taskId: String = "t", title: String = "示例任务") -> AgentSession {
        AgentSession(sessionId: id, title: title, origin: "task", caseId: 1, scopeName: "示例案",
                     taskState: state, taskId: taskId)
    }

    private func waitUntil(_ timeout: TimeInterval = 2, _ condition: @MainActor () async -> Bool) async -> Bool {
        let end = Date().addingTimeInterval(timeout)
        while Date() < end {
            if await condition() { return true }
            try? await Task.sleep(for: .milliseconds(2))
        }
        return await condition()
    }

    // MARK: - R11

    func testR11MonitorRefreshesTaskStatesWithoutCurrentSessionOrWhileStreaming() async throws {
        let mock = MockTaskMonitorAPI(sessions: [task("T", state: "queued")])
        let clock = ManualTaskMonitorClock()
        let monitor = TaskMonitor(api: mock, account: account,
                                  policy: TaskPollingPolicy(activeInterval: .seconds(8), idleInterval: .seconds(30)),
                                  clock: clock)
        var notices: [TaskNotice] = []
        monitor.onNotice = { notices.append($0) }
        monitor.start()
        try await waitUntil { await mock.listCalls.count == 1 }
        try await waitUntil { monitor.tasks.first?.state == .queued }

        // 模拟停留在 B 且 B 正在流式、无当前聊天：monitor 仍按活跃 8s 节奏刷新。
        monitor.updateBotSelection(sessionID: "B", streaming: true)
        try await waitUntil { await clock.waitForSleep(count: 1) }
        let firstDelay = await clock.recorded.first
        XCTAssertEqual(firstDelay, .seconds(8))

        await mock.setSessions([task("T", state: "running")])
        await clock.fireNext()
        try await waitUntil { monitor.tasks.first?.state == .running }

        try await waitUntil { await clock.waitForSleep(count: 2) }
        await mock.setSessions([task("T", state: "succeeded")])
        await clock.fireNext()
        try await waitUntil { monitor.tasks.first?.state == .succeeded }
        XCTAssertEqual(notices.count, 1)
        XCTAssertEqual(notices.first?.title, "后台任务已完成")
        XCTAssertEqual(notices.first?.sessionId, "T")
        // 文本不泄漏案名/标题。
        XCTAssertFalse(notices.first?.body.contains("示例案") == true)
        XCTAssertFalse(notices.first?.title.contains("示例任务") == true)

        // 没有当前会话/流式时列表刷新不会覆盖当前 store 选择：这里验证 monitor 独立于任何 store。
        XCTAssertEqual(monitor.selectedSessionID, "B")
        monitor.stop()
    }

    func testR11NewDeleteFailureAndForeignCancelDoNotStopSyncOrTouchCurrentSelection() async throws {
        let mock = MockTaskMonitorAPI(sessions: [task("T", state: "queued"), AgentSession(sessionId: "B", origin: "chat")])
        let clock = ManualTaskMonitorClock()
        let monitor = TaskMonitor(api: mock, account: account,
                                  policy: TaskPollingPolicy(activeInterval: .seconds(8), idleInterval: .seconds(30)),
                                  clock: clock)
        monitor.start()
        try await waitUntil { await mock.listCalls.count == 1 && monitor.tasks.count == 1 }

        // 列表一次失败不永久停：下一次 tick 仍发请求，旧任务保留。
        await mock.setListError(.network("离线"))
        try await waitUntil { await clock.waitForSleep(count: 1) }
        let first = await clock.recorded.first
        XCTAssertEqual(first, .seconds(8))
        await clock.fireNext()
        try await waitUntil { monitor.sessionsState == .stale }
        XCTAssertEqual(monitor.tasks.map(\.sessionId), ["T"], "网络失败不清空旧任务")

        await mock.setListError(nil)
        try await waitUntil { await clock.waitForSleep(count: 2) }
        await clock.fireNext()
        try await waitUntil { monitor.sessionsState == .fresh }
        let callsAfterFailure = await mock.listCalls.count
        XCTAssertGreaterThanOrEqual(callsAfterFailure, 3)

        // 取消指定 T：只传 T；当前前台是 B 时绝不偷用 B。
        monitor.updateBotSelection(sessionID: "B", streaming: true)
        let outcome = await monitor.cancelTask(sessionId: "T")
        XCTAssertEqual(outcome, .cancelled)
        let cancelled = await mock.cancelCalls
        XCTAssertEqual(cancelled, ["T"])
        XCTAssertEqual(monitor.tasks.first(where: { $0.sessionId == "T" })?.state, .cancelled)
        XCTAssertEqual(monitor.selectedSessionID, "B")
        monitor.stop()
    }

    func testR11CancelFailure409AndNotCancelledDoNotPretendCancelled() async throws {
        let mock = MockTaskMonitorAPI(sessions: [task("T", state: "running"), task("Q", state: "queued")])
        let clock = ManualTaskMonitorClock()
        let monitor = TaskMonitor(api: mock, account: account, clock: clock)
        monitor.start()
        try await waitUntil { await mock.listCalls.count == 1 && monitor.tasks.count == 2 }

        await mock.setCancelError(.http(status: 409, body: #"{"detail":"任务已开始，暂不支持中止"}"#))
        let running = await monitor.cancelTask(sessionId: "T")
        XCTAssertEqual(running, .runningUnsupported(message: "任务已开始，暂不支持中止"))
        XCTAssertEqual(monitor.tasks.first { $0.sessionId == "T" }?.state, .running)
        XCTAssertEqual(monitor.actionMessage, "任务已开始，暂不支持中止")

        await mock.setCancelError(nil)
        await mock.setCancelReceipt(TaskCancelReceipt(success: false, taskState: "succeeded", message: "任务已结束，无需取消"))
        let ended = await monitor.cancelTask(sessionId: "Q")
        XCTAssertEqual(ended, .notCancelled(message: "任务已结束，无需取消"))
        XCTAssertEqual(monitor.tasks.first { $0.sessionId == "Q" }?.state, .succeeded)
        monitor.stop()
    }

    func testR11SingleMonitorMergesConcurrentRefreshesAcrossPresenceAndStopsOnLogout() async throws {
        let mock = MockTaskMonitorAPI(sessions: [task("T", state: "queued")])
        let clock = ManualTaskMonitorClock()
        let monitor = TaskMonitor(api: mock, account: account, clock: clock)
        monitor.start()
        try await waitUntil { await mock.listCalls.count == 1 }

        // 两个窗口共享同一个 monitor：两个 presence 不产生第二个循环，并发 requestRefresh 合并。
        let tokenA = UUID(), tokenB = UUID()
        monitor.updatePresence(TaskPresence(token: tokenA, windowVisible: true, appActive: true, botVisible: true))
        monitor.updatePresence(TaskPresence(token: tokenB, windowVisible: true, appActive: true, botVisible: true))
        for _ in 0..<5 { monitor.requestRefresh() }
        try await waitUntil { await mock.listCalls.count >= 3 }
        await monitor.waitUntilIdle()
        let calls = await mock.listCalls.count
        XCTAssertLessThanOrEqual(calls, 3, "5 次触发至多合并为当前一轮 + 一次尾随刷新")
        let maxConcurrent = await mock.maxConcurrentLists
        XCTAssertEqual(maxConcurrent, 1, "请求不重叠")

        // 移除所有窗口 presence 只暂停计时器，不销毁监控器。
        monitor.removePresence(token: tokenA)
        monitor.removePresence(token: tokenB)
        monitor.updatePresence(TaskPresence(token: UUID(), windowVisible: false, appActive: false, botVisible: false))
        monitor.stop()
        let callsAfterStop = await mock.listCalls.count
        await clock.fireNext()
        try? await Task.sleep(for: .milliseconds(20))
        let finalCalls = await mock.listCalls.count
        XCTAssertEqual(finalCalls, callsAfterStop)
    }

    func testR11MissingActiveTaskUsesPointedTaskStatusOnlyAndNeverFakesTerminal() async throws {
        let mock = MockTaskMonitorAPI(sessions: [task("T", state: "running")])
        await mock.setTaskDetail(AgentTaskReceipt(sessionId: "T", taskId: "t", taskState: "succeeded"), for: "T")
        let clock = ManualTaskMonitorClock()
        let monitor = TaskMonitor(api: mock, account: account, clock: clock)
        monitor.start()
        try await waitUntil { await mock.listCalls.count == 1 && monitor.tasks.count == 1 }
        await monitor.waitUntilIdle()

        // 活跃 T 被 200 条列表窗口截断：下一轮用 GET /agent/tasks/T 定向补查，不拉全量历史。
        await mock.setSessions([])
        monitor.requestRefresh()
        try await waitUntil { monitor.tasks.first?.state == .succeeded }
        let detailCalls = await mock.taskStatusCalls
        XCTAssertEqual(detailCalls, ["T"])
        XCTAssertEqual(monitor.tasks.first?.state, .succeeded)

        // 非任务或未知 ID 不点查；404 不伪造终态。
        await mock.setTaskDetail(AgentTaskReceipt(sessionId: "T", taskId: "t", taskState: "running"), for: "T")
        await mock.setSessions([])
        monitor.requestRefresh()
        try? await Task.sleep(for: .milliseconds(30))
        let callsBefore = await mock.taskStatusCalls.count
        XCTAssertEqual(callsBefore, 1, "已终态的任务不再每轮补查")
        monitor.stop()
    }

    // MARK: - R12

    func testR12SameApprovalAndQuestionFromSSEAndPendingAppearOnceAndForeignStaysOut() {
        var index = PendingIndex(accountID: "acct")
        let approval = PendingApproval(approvalId: "ap-1", sessionId: "A", toolName: "write_file",
                                       toolArgs: ["path": .string("甲.docx")], message: "确认写入", riskLevel: "high")
        index.ingestSSEApproval(approval, verifiedSessionIDs: ["A"])
        let started = index.beginSnapshot()
        index.mergeApprovalsSnapshot([
            PendingApproval(approvalId: "ap-1", sessionId: "A", toolName: "write_file", riskLevel: "high"),
            PendingApproval(approvalId: "ap-b", sessionId: "B", toolName: "delete_file"),
            PendingApproval(approvalId: "ap-nil", sessionId: nil, toolName: "delete_file"),
        ], verifiedSessionIDs: ["A", "B"], startedAt: started, complete: true)
        XCTAssertEqual(index.approvals(forSession: "A").count, 1)
        XCTAssertEqual(index.approvals(forSession: "A").first?.message, "确认写入", "已有 SSE 富字段不被离线快照空默认覆盖")
        XCTAssertEqual(index.approvals(forSession: "B").count, 1)
        XCTAssertTrue(index.approvals(forSession: "C").isEmpty)
        XCTAssertEqual(index.unassignedEntries.map(\.key.itemID), ["ap-nil"])
        XCTAssertTrue(index.entries.values.allSatisfy { $0.ownership != .unassigned || $0.key.itemID == "ap-nil" })

        let question = PendingQuestion(questionId: "q-1", sessionId: "A", questions: [], timeoutSeconds: 60)
        index.ingestSSEQuestion(question, verifiedSessionIDs: ["A"])
        let qStarted = index.beginSnapshot()
        index.mergeQuestionsSnapshot([
            PendingQuestion(questionId: "q-1", sessionId: "A", questions: []),
            PendingQuestion(questionId: "q-other", sessionId: "Z", questions: []),
        ], verifiedSessionIDs: ["A"], startedAt: qStarted, complete: true)
        XCTAssertEqual(index.questions(forSession: "A").count, 1)
        XCTAssertEqual(index.questions(forSession: "A").first?.timeoutSeconds, 60)
        XCTAssertTrue(index.questions(forSession: "Z").isEmpty)
        XCTAssertEqual(index.unverifiedEntries.map(\.key.itemID), ["q-other"])
    }

    func testR12WaiterDeadExpiredHandledElsewhereAndStaleSnapshotCannotApproveOrRevive() async {
        var index = PendingIndex(accountID: "acct")
        let now = ISO8601DateFormatter().date(from: "2026-12-20T10:00:00Z")!
        let healthy = PendingApproval(approvalId: "ap-1", sessionId: "A", toolName: "write_file")
        index.ingestSSEApproval(healthy, verifiedSessionIDs: ["A"], now: now)

        // 本地决定成功 → 墓碑；随后旧快照再带 ap-1 不能复活。
        index.markHandled(index.key(approvalId: "ap-1", sessionId: "A"))
        let started = index.beginSnapshot()
        index.mergeApprovalsSnapshot([healthy], verifiedSessionIDs: ["A"], startedAt: started, complete: true, now: now)
        XCTAssertTrue(index.approvals(forSession: "A").isEmpty)

        // waiterDead / 超窗：不可行动，但保留供复核。
        index.ingestSSEApproval(PendingApproval(approvalId: "ap-dead", sessionId: "A", toolName: "write_file", waiterDead: true),
                                verifiedSessionIDs: ["A"], now: now)
        index.ingestSSEApproval(PendingApproval(approvalId: "ap-old", sessionId: "A", toolName: "write_file",
                                                createdAt: "2026-12-20T00:00:00Z"),
                                verifiedSessionIDs: ["A"], now: now)
        XCTAssertFalse(index.entry(for: PendingApproval(approvalId: "ap-dead", sessionId: "A", toolName: ""))?.isActionable ?? true)
        XCTAssertFalse(index.entry(for: PendingApproval(approvalId: "ap-old", sessionId: "A", toolName: ""))?.isActionable ?? true)

        // 完整快照中缺席（别端已处理/过期）删除旧条目；在途 SSE 新条目不能被开始前快照删掉。
        let snapshotStart = index.beginSnapshot()
        index.ingestSSEApproval(PendingApproval(approvalId: "ap-fresh", sessionId: "A", toolName: "write_file"),
                                verifiedSessionIDs: ["A"], now: now)
        index.mergeApprovalsSnapshot([], verifiedSessionIDs: ["A"], startedAt: snapshotStart, complete: true, now: now)
        XCTAssertNotNil(index.entry(for: PendingApproval(approvalId: "ap-fresh", sessionId: "A", toolName: "")))
        XCTAssertNil(index.entry(for: PendingApproval(approvalId: "ap-dead", sessionId: "A", toolName: "")))

        // 网络失败（不 merge）保留已有条目；Monitor 层验证。
        let mock = MockTaskMonitorAPI(sessions: [AgentSession(sessionId: "A", origin: "case", caseId: 1)],
                                      approvals: [PendingApproval(approvalId: "ap-1", sessionId: "A", toolName: "write_file")])
        let clock = ManualTaskMonitorClock()
        let monitor = TaskMonitor(api: mock, account: account, clock: clock)
        monitor.start()
        try? await waitUntil { monitor.approvals(forSession: "A").count == 1 }
        await mock.setPendingError(.network("离线"))
        await mock.setSessions([AgentSession(sessionId: "A", origin: "case", caseId: 1)])
        monitor.requestRefresh()
        try? await waitUntil { monitor.pendingState == .stale }
        XCTAssertEqual(monitor.approvals(forSession: "A").map(\.approvalId), ["ap-1"], "刷新失败保留待核对，不当成空结果")
        monitor.stop()
    }

    func testR12DecideAndAnswerOutcomesExplainAcceptedTimeoutSeparately() async {
        let approval = PendingApproval(approvalId: "ap-1", sessionId: "A", toolName: "write_file")
        let question = PendingQuestion(questionId: "q-1", sessionId: "A", questions: [])
        let mock = MockTaskMonitorAPI(sessions: [AgentSession(sessionId: "A", origin: "case", caseId: 1)],
                                      approvals: [approval], questions: [question])
        let clock = ManualTaskMonitorClock()
        let monitor = TaskMonitor(api: mock, account: account, clock: clock)
        monitor.start()
        try? await waitUntil { monitor.approvals(forSession: "A").count == 1 && monitor.questions(forSession: "A").count == 1 }

        await mock.setAnswerReceipt(QuestionAnswerReceipt(success: false, accepted: true,
                                                          note: "回答已记录，但本轮对话已按超时继续", error: nil))
        let accepted = await monitor.answer(question: question, answers: [QuestionAnswerItem(id: "q1", selections: ["A"])], skipped: false)
        XCTAssertEqual(accepted, .acceptedAfterTimeout(note: "回答已记录，但本轮对话已按超时继续"))
        XCTAssertTrue(monitor.questions(forSession: "A").isEmpty)
        XCTAssertEqual(monitor.actionMessage, "回答已记录，但本轮对话已按超时继续")

        await mock.setAnswerReceipt(QuestionAnswerReceipt(success: false, accepted: false, note: nil, error: "提交失败"))
        // 新 question 再测失败保留
        let q2 = PendingQuestion(questionId: "q-2", sessionId: "A", questions: [])
        monitor.observe(PendingEvent(sessionId: "A", question: q2))
        let failed = await monitor.answer(question: q2, answers: [], skipped: false)
        XCTAssertEqual(failed, .failed(message: "提交失败"))

        await mock.setDecideResult(ApprovalDecideResult(success: false, approved: true, error: "无权审批该请求"))
        let rejected = await monitor.decide(approval: approval, approved: true, reason: "")
        XCTAssertEqual(rejected, .rejected(message: "无权审批该请求"))
        XCTAssertEqual(monitor.approvals(forSession: "A").count, 1, "失败不移除条目")
        let calls = await mock.decideCalls
        XCTAssertEqual(calls.count, 1)
        monitor.stop()
    }

    // MARK: - R13

    func testR13InitialTerminalTasksDoNotNotifyAndTransitionNotifiesOncePerVersion() async {
        let mock = MockTaskMonitorAPI(sessions: [
            task("old", state: "succeeded", taskId: "t-old"),
            task("T", state: "queued", taskId: "t-new"),
        ])
        let clock = ManualTaskMonitorClock()
        let monitor = TaskMonitor(api: mock, account: account, clock: clock)
        var notices: [TaskNotice] = []
        monitor.onNotice = { notices.append($0) }
        monitor.start()
        try? await waitUntil { monitor.tasks.count == 2 }
        XCTAssertTrue(notices.isEmpty, "初载历史终态不群发")

        await mock.setSessions([task("old", state: "succeeded", taskId: "t-old"),
                                task("T", state: "running", taskId: "t-new")])
        monitor.requestRefresh()
        try? await waitUntil { monitor.tasks.first { $0.sessionId == "T" }?.state == .running }
        XCTAssertTrue(notices.isEmpty)

        await mock.setSessions([task("old", state: "succeeded", taskId: "t-old"),
                                task("T", state: "succeeded", taskId: "t-new")])
        monitor.requestRefresh()
        try? await waitUntil { notices.count == 1 }
        // 重复轮询同一终态 → 不重复通知。
        monitor.requestRefresh()
        try? await Task.sleep(for: .milliseconds(30))
        XCTAssertEqual(notices.count, 1)
        let notice = notices[0]
        XCTAssertEqual(notice.accountID, account.identifier)
        XCTAssertEqual(notice.sessionId, "T")
        XCTAssertEqual(notice.dedupeKey, "\(account.identifier)|T|t-new|succeeded|")
        XCTAssertFalse(notice.body.contains("示例案"))
        XCTAssertFalse(notice.title.contains("示例任务"))
        XCTAssertEqual(Set(notice.userInfo.keys), ["sessionId", "accountID", "noticeID"])
        monitor.stop()
    }

    func testR13NoticeDedupeIncludesAccountAndStateVersion() {
        let a = TaskNotice(accountID: "acct-1", sessionId: "T", taskId: "t", state: .succeeded, version: "2026-12-20T10:00:00Z")
        let b = TaskNotice(accountID: "acct-2", sessionId: "T", taskId: "t", state: .succeeded, version: "2026-12-20T10:00:00Z")
        let c = TaskNotice(accountID: "acct-1", sessionId: "T", taskId: "t", state: .failed, version: "2026-12-20T10:00:00Z")
        XCTAssertNotEqual(a.dedupeKey, b.dedupeKey)
        XCTAssertNotEqual(a.dedupeKey, c.dedupeKey)
        XCTAssertEqual(a.title, "后台任务已完成")
        XCTAssertEqual(c.title, "后台任务失败")
        XCTAssertFalse(a.body.contains("示例"))
    }

    // MARK: - W18-06 M1

    func testConnectivityFailureKindReadsWrappedURLErrorCode() async throws {
        let mock = MockTaskMonitorAPI(sessions: [])
        let clock = ManualTaskMonitorClock()
        let monitor = TaskMonitor(api: mock, account: account, clock: clock)
        monitor.start()
        try await waitUntil { await mock.listCalls.count == 1 }

        // APIClient 把 URLError 包成 FachuanAPIError.network(_, urlErrorCode:) 后，
        // TaskMonitor 仍要按保留的 URLError.Code 分类，不能再恒为 nil。
        await mock.setListError(.network("请求超时", urlErrorCode: .timedOut))
        monitor.requestRefresh()
        try await waitUntil { monitor.sessionsState == .stale }
        XCTAssertEqual(monitor.lastSyncFailureKind, .serverNotResponding)

        await mock.setListError(nil)
        monitor.requestRefresh()
        try await waitUntil { monitor.sessionsState == .fresh && monitor.lastSyncFailureKind == nil }

        await mock.setListError(.network("设备离线", urlErrorCode: .notConnectedToInternet))
        monitor.requestRefresh()
        try await waitUntil { monitor.sessionsState == .stale }
        XCTAssertEqual(monitor.lastSyncFailureKind, .offline)
        monitor.stop()
    }

    // MARK: - 任务中心「重新同步」busy 态

    func testIsRefreshingTracksInFlightPassUntilIdleAndStop() async throws {
        let mock = MockTaskMonitorAPI(sessions: [task("T", state: "queued")])
        let clock = ManualTaskMonitorClock()
        let monitor = TaskMonitor(api: mock, account: account, clock: clock)
        XCTAssertFalse(monitor.isRefreshing, "未启动、无在途刷新时不应亮同步中")

        // 让第一轮悬停在 listSessions 途中，观察 busy 态。
        await mock.setListGate(true)
        monitor.start()
        let enteredBusy = await waitUntil { monitor.isRefreshing }
        XCTAssertTrue(enteredBusy, "请求在途时应为同步中")
        _ = await waitUntil { await mock.listCalls.count == 1 }
        XCTAssertTrue(monitor.isRefreshing, "listSessions 悬停在途时仍为同步中")

        // 在途期间重复点「重新同步」：只排队一次，不并发起第二轮，busy 连续为真。
        monitor.requestRefresh()
        monitor.requestRefresh()
        XCTAssertTrue(monitor.isRefreshing)
        let callsAfterRepeated = await mock.listCalls.count
        XCTAssertEqual(callsAfterRepeated, 1, "在途时重复触发不得并发请求")

        await mock.releaseListGate()
        await monitor.waitUntilIdle()
        XCTAssertFalse(monitor.isRefreshing, "一轮结束（含尾随刷新）后应退出同步中")
        XCTAssertEqual(monitor.tasks.map(\.sessionId), ["T"])
        let maxConcurrent = await mock.maxConcurrentLists
        XCTAssertEqual(maxConcurrent, 1, "刷新合并，请求不重叠")

        // stop 后即使还有旧请求在途，也不得残留 busy。
        await mock.setListGate(true)
        monitor.requestRefresh()
        let reenteredBusy = await waitUntil { monitor.isRefreshing }
        XCTAssertTrue(reenteredBusy)
        monitor.stop()
        XCTAssertFalse(monitor.isRefreshing, "stop 应立即退出同步中")
        await mock.releaseListGate()
        try? await Task.sleep(for: .milliseconds(20))
        XCTAssertFalse(monitor.isRefreshing)
    }
}
