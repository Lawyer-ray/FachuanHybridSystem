import XCTest
@testable import FachuanKit

/// 审计 R1 P1-3 / P2-9 回归：
/// - 新会话首轮流式里 SSE 推来的 `approval_request` / `question_request` 必须当场可行动
///   （`ensureSession` 广播 `onSessionsRefreshed` → `TaskMonitor.registerSessionIDs`），
///   不能再等 8s/30s 轮询；
/// - 归属确认（`registerSessionIDs` / 轮询列表 / 任务回执）时，已暂存为 `.unverifiedSession`
///   的同会话待办立即转为 `.verifiedSession`；
/// - `TaskMonitor.observePending` 默认按完整快照收敛（移除缺席且曾被服务端快照确认过的条目），
///   但绝不误删仅在途到达的纯 SSE 新条目，也不把观察删除计成「他端已处理」；
/// - `CopilotStore.refreshPending` 在待办接口失败时不发布空快照，避免误删全局索引条目。
final class TaskMonitorApprovalOwnershipR1Tests: XCTestCase {
    private let account = AccountNamespace(apiURL: URL(string: "https://h1.test/api/v1")!, userID: 1)

    // MARK: - Test API

    /// 同时充当 `CopilotAPI` 与 `TaskMonitorAPI` 的测试替身。
    private actor OwnershipMockAPI: CopilotAPI, TaskMonitorAPI {
        var sessions: [AgentSession]
        var pendingApprovalRows: [PendingApproval]
        var pendingQuestionRows: [PendingQuestion]
        var pendingError: FachuanAPIError?
        var createdSessions: [AgentSession] = []
        var sentSessions: [String] = []
        private var continuations: [String: AsyncThrowingStream<SSEFrame, Error>.Continuation] = [:]
        private var latestSession: String?

        init(sessions: [AgentSession] = [],
             pendingApprovals: [PendingApproval] = [],
             pendingQuestions: [PendingQuestion] = []) {
            self.sessions = sessions
            self.pendingApprovalRows = pendingApprovals
            self.pendingQuestionRows = pendingQuestions
        }

        func setPendingApprovals(_ rows: [PendingApproval]) { pendingApprovalRows = rows }
        func setPendingQuestions(_ rows: [PendingQuestion]) { pendingQuestionRows = rows }
        func setPendingError(_ error: FachuanAPIError?) { pendingError = error }
        func sent() -> [String] { sentSessions }

        func yield(_ event: AgentStreamEvent) {
            guard let target = latestSession else { return }
            continuations[target]?.yield(SSEFrame(id: nil, event: event))
        }

        func finishStream() {
            guard let target = latestSession else { return }
            continuations.removeValue(forKey: target)?.finish()
            latestSession = nil
        }

        // MARK: CopilotAPI

        func listSessions(limit: Int, origin: String?, caseId: Int?, contractId: Int?) async throws -> [AgentSession] {
            sessions
        }

        func createSession(title: String, agentKind: String?, scope: SessionScope) async throws -> AgentSession {
            let session = AgentSession(sessionId: "new-\(createdSessions.count + 1)", title: title,
                                       agentKind: agentKind ?? "pi", origin: scope.origin,
                                       caseId: scope.kind == .caseGroup ? scope.refId : nil,
                                       contractId: scope.kind == .contract ? scope.refId : nil)
            createdSessions.append(session)
            sessions.append(session)
            return session
        }

        func renameSession(sessionId: String, title: String) async throws -> AgentSession {
            AgentSession(sessionId: sessionId, title: title)
        }

        func deleteSession(sessionId: String) async throws -> Int { 1 }

        func fetchHistory(sessionId: String, limit: Int, beforeId: Int?) async throws -> [AgentHistoryMessage] { [] }

        func fetchBackends() async throws -> [BackendOption] {
            [BackendOption(kind: "pi", label: "示例", description: "", available: true, reason: "")]
        }

        func sessionStats(sessionId: String) async throws -> SessionStats {
            SessionStats(outputTokens: 0, inputTokens: 0, cacheReadTokens: 0, cacheWriteTokens: 0,
                         contextUsedTokens: nil, contextTotalTokens: nil, contextPercent: nil)
        }

        func compact(sessionId: String) async throws -> CompactReceipt {
            CompactReceipt(compacted: false)
        }

        func fetchScopeOptions() async throws -> [ScopeOption] { [] }

        func steer(sessionId: String, message: String) async throws -> SteerReceipt {
            SteerReceipt(success: false, disposition: "none")
        }

        func followUp(sessionId: String, message: String) async throws -> SteerReceipt {
            SteerReceipt(success: false, disposition: "none")
        }

        func clearQueue(sessionId: String) async throws -> ClearQueueReceipt {
            ClearQueueReceipt(success: true, messages: [])
        }

        func cancelTool(sessionId: String, toolCallId: String) async throws -> ToolCancelReceipt {
            ToolCancelReceipt(ok: false)
        }

        func replayEvents(sessionId: String, lastEventId: Int) async throws -> [AgentStreamEvent] { [] }

        func sendMessage(sessionId: String, message: String, agents: [AgentSpec],
                         idempotencyKey: String) async throws -> AsyncThrowingStream<SSEFrame, Error> {
            sentSessions.append(sessionId)
            let (stream, continuation) = AsyncThrowingStream<SSEFrame, Error>.makeStream()
            continuations[sessionId] = continuation
            latestSession = sessionId
            return stream
        }

        func regenerate(sessionId: String, fromMessageId: Int, mode: RegenerateMode,
                        agent: String?) async throws -> AsyncThrowingStream<SSEFrame, Error> {
            let (stream, continuation) = AsyncThrowingStream<SSEFrame, Error>.makeStream()
            continuations[sessionId] = continuation
            latestSession = sessionId
            return stream
        }

        func abort(sessionId: String) async throws -> AbortReceipt {
            AbortReceipt(success: true, disposition: "aborted")
        }

        func decideApproval(approvalId: String, approved: Bool, reason: String) async throws -> ApprovalDecideResult {
            ApprovalDecideResult(success: true, approved: approved, error: nil)
        }

        func pendingApprovals() async throws -> [PendingApproval] {
            if let pendingError { throw pendingError }
            return pendingApprovalRows
        }

        func answerQuestion(questionId: String, answers: [QuestionAnswerItem], skipped: Bool) async throws -> QuestionAnswerReceipt {
            QuestionAnswerReceipt(success: true, accepted: true, note: nil, error: nil)
        }

        func pendingQuestions() async throws -> [PendingQuestion] {
            if let pendingError { throw pendingError }
            return pendingQuestionRows
        }

        func rateMessage(messageId: Int, rating: String) async throws -> RatingReceipt {
            RatingReceipt(messageId: messageId, rating: rating)
        }

        func uploadAttachment(sessionId: String, filename: String, mime: String, data: Data) async throws -> AttachmentReceipt {
            AttachmentReceipt(attachmentId: "att-1", filename: filename, size: data.count, mime: mime)
        }

        // MARK: TaskMonitorAPI

        func taskStatus(sessionId: String) async throws -> AgentTaskReceipt {
            throw FachuanAPIError.http(status: 404, body: "{}")
        }

        func cancelTask(sessionId: String) async throws -> TaskCancelReceipt {
            TaskCancelReceipt(success: true, taskState: "cancelled")
        }

        func fetchBackground(sessionId: String) async throws -> BackgroundOut {
            BackgroundOut(sessionId: sessionId)
        }
    }

    // MARK: - Helpers

    private func event(_ type: String, _ configure: (inout AgentStreamEvent) -> Void = { _ in }) -> AgentStreamEvent {
        var result = AgentStreamEvent(type: type)
        configure(&result)
        return result
    }

    @MainActor
    private func eventually(timeout: TimeInterval = 3, _ condition: @escaping @MainActor () async -> Bool) async -> Bool {
        let deadline = Date().addingTimeInterval(timeout)
        while Date() < deadline {
            if await condition() { return true }
            try? await Task.sleep(nanoseconds: 1_000_000)
        }
        return await condition()
    }

    /// 按 `AppModel.wire(store:monitor:account:epoch:)` 的真实接线复刻待办/会话回调。
    @MainActor
    private func wire(store: CopilotStore, monitor: TaskMonitor) {
        store.onPendingEvent = { [weak monitor] event in monitor?.observe(event) }
        store.onPendingSnapshot = { [weak monitor] approvals, questions in
            monitor?.observePending(approvals: approvals, questions: questions)
        }
        store.onSessionsRefreshed = { [weak monitor] rows in
            monitor?.registerSessionIDs(rows.map(\.sessionId))
        }
    }

    // MARK: - P1-3：新会话首轮流式审批/提问归属

    /// 回归（P1-3）：冷启/新建会话后首轮流式中 SSE 推来的审批与提问，必须在 `ensureSession`
    /// 返回后立即对 `approvals(forSession:)` / `questions(forSession:)` 可见且可行动，
    /// 不得依赖下一轮 8s/30s 轮询。这里不启动 `TaskMonitor`，只验证 `ensureSession` →
    /// `onSessionsRefreshed` → `registerSessionIDs` 的同步链路。
    @MainActor
    func testNewSessionFirstTurnSSEApprovalAndQuestionAreActionableWithoutPolling() async throws {
        let mock = OwnershipMockAPI()
        let store = CopilotStore(api: mock)
        let monitor = TaskMonitor(api: mock, account: account)
        wire(store: store, monitor: monitor)

        store.selectedBackend = "pi"
        store.startDraft(scope: .chat)
        store.setDraftText("新会话首问", for: store.draftOwner)
        let run = try XCTUnwrap(store.submit(store.intent()))

        let opened = await eventually { await mock.sent().contains(where: { $0.hasPrefix("new-") }) }
        XCTAssertTrue(opened, "首轮应创建会话并打开 SSE 流")
        let created = try XCTUnwrap(store.currentSessionId)
        XCTAssertTrue(created.hasPrefix("new-"), "应已绑定服务端创建的新会话")
        XCTAssertTrue(monitor.verifiedSessions.contains(created),
                      "ensureSession 成功后新 sessionID 必须立即进入 TaskMonitor.verifiedSessions")
        XCTAssertTrue(monitor.approvals(forSession: created).isEmpty)

        await mock.yield(event("approval_request") {
            $0.approvalId = "ap-first-turn"
            $0.toolName = "delete_file"
            $0.message = "确认删除？"
            $0.riskLevel = "high"
        })
        let approvalArrived = await eventually {
            store.approvals.contains { $0.approvalId == "ap-first-turn" }
        }
        XCTAssertTrue(approvalArrived)
        let approvals = monitor.approvals(forSession: created)
        XCTAssertEqual(approvals.map(\.approvalId), ["ap-first-turn"],
                       "首轮 SSE 审批不得被归属过滤隐藏（回归：旧逻辑返回空数组直到轮询）")
        let approvalEntry = try XCTUnwrap(approvals.first.flatMap { monitor.pending.entry(for: $0) })
        XCTAssertTrue(approvalEntry.isActionable, "已确认归属的首轮审批必须可行动")
        XCTAssertEqual(approvalEntry.ownership, .verifiedSession)
        let card = ApprovalCardModel(approval: try XCTUnwrap(approvals.first), entry: approvalEntry,
                                     isActionable: approvalEntry.isActionable)
        XCTAssertTrue(card.actionable, "内联审批条不得再显示「审批归属尚未确认」")

        let spec = QuestionSpec(id: "q1", question: "请选择方案", context: nil, options: nil,
                                allowFreeform: nil, allowMultiple: nil, allowComment: nil)
        await mock.yield(event("question_request") {
            $0.questionId = "q-first-turn"
            $0.questions = [spec]
            $0.timeoutSeconds = 60
        })
        let questionArrived = await eventually {
            store.questions.contains { $0.questionId == "q-first-turn" }
        }
        XCTAssertTrue(questionArrived)
        let questions = monitor.questions(forSession: created)
        XCTAssertEqual(questions.map(\.questionId), ["q-first-turn"],
                       "首轮 SSE 提问不得被归属过滤隐藏")
        let questionEntry = try XCTUnwrap(questions.first.flatMap { monitor.pending.entry(for: $0) })
        XCTAssertTrue(questionEntry.isActionable, "已确认归属的首轮提问必须可行动")

        await mock.yield(event("done") { $0.messageId = 7; $0.finishReason = "ok" })
        await mock.finishStream()
        await run.value
        XCTAssertFalse(store.isStreaming)
        // 全程未 start monitor：以上结果只可能来自 ensureSession 的即时注册。
        XCTAssertFalse(monitor.isRunning)
    }

    /// `ensureSession` 广播的是完整 `sessions`（不是单条新会话）：`AppModel.onSessionsRefreshed`
    /// 同时驱动 Spotlight 整表 diff，只传单条会误删其它已索引会话。
    @MainActor
    func testEnsureSessionBroadcastsFullSessionListWhileExplicitNewSessionAlsoRegisters() async throws {
        let mock = OwnershipMockAPI(sessions: [AgentSession(sessionId: "old", title: "旧会话", origin: "chat")])
        let store = CopilotStore(api: mock)
        var broadcasts: [[String]] = []
        store.onSessionsRefreshed = { rows in broadcasts.append(rows.map(\.sessionId)) }

        await store.loadSessions()
        XCTAssertEqual(broadcasts.last, ["old"], "列表刷新广播完整列表")

        await store.newSession(agentKind: "pi")
        let created = try XCTUnwrap(store.currentSessionId)
        XCTAssertTrue(created.hasPrefix("new-"))
        XCTAssertEqual(store.sessions.map(\.sessionId), [created, "old"])
        let last = try XCTUnwrap(broadcasts.last)
        XCTAssertEqual(Set(last), Set([created, "old"]),
                       "ensureSession 必须广播完整 sessions 列表（供 Spotlight 整表 diff），不得只传 [new]")
        XCTAssertEqual(broadcasts.count, 2, "显式 newSession 只应触发一次 onSessionsRefreshed")
    }

    // MARK: - 归属确认时把已到的未确认待办转为可行动

    func testRegisterSessionIDsClaimsPreviouslyUnverifiedPendingEntries() {
        var index = PendingIndex(accountID: "acct")
        let approval = PendingApproval(approvalId: "ap-late", sessionId: "new-1", toolName: "delete_file")
        let question = PendingQuestion(questionId: "q-late", sessionId: "new-1", questions: [])
        index.ingestSSEApproval(approval, verifiedSessionIDs: [])
        index.ingestSSEQuestion(question, verifiedSessionIDs: [])
        XCTAssertTrue(index.approvals(forSession: "new-1").isEmpty, "归属未确认前不可见")
        XCTAssertEqual(index.unverifiedEntries.map(\.key.itemID).sorted(), ["ap-late", "q-late"])

        let claimed = index.claimVerifiedSessions(["new-1"])
        XCTAssertEqual(claimed, 2)
        XCTAssertEqual(index.approvals(forSession: "new-1").map(\.approvalId), ["ap-late"])
        XCTAssertEqual(index.questions(forSession: "new-1").map(\.questionId), ["q-late"])
        XCTAssertTrue(index.entries.values.allSatisfy(\.isActionable))
        XCTAssertTrue(index.unverifiedEntries.isEmpty)

        // 空 sessionID（.unassigned）永不被映射确认。
        index.ingestSSEApproval(PendingApproval(approvalId: "ap-nil", sessionId: nil, toolName: "delete_file"),
                                verifiedSessionIDs: ["new-1"])
        XCTAssertEqual(index.claimVerifiedSessions(["new-1"]), 0)
        XCTAssertEqual(index.unassignedEntries.map(\.key.itemID), ["ap-nil"])
    }

    @MainActor
    func testRegisterSessionIDsOnMonitorMakesSSEEntryActionable() {
        let mock = OwnershipMockAPI()
        let monitor = TaskMonitor(api: mock, account: account)
        monitor.observe(PendingEvent(sessionId: "s-new",
                                     approval: PendingApproval(approvalId: "ap-1", sessionId: "s-new", toolName: "write_file")))
        XCTAssertTrue(monitor.approvals(forSession: "s-new").isEmpty)
        XCTAssertEqual(monitor.pending.unverifiedEntries.map(\.key.itemID), ["ap-1"])

        monitor.registerSessionIDs(["s-new"])
        XCTAssertEqual(monitor.approvals(forSession: "s-new").map(\.approvalId), ["ap-1"])
        XCTAssertTrue(monitor.pending.entry(for: PendingApproval(approvalId: "ap-1", sessionId: "s-new", toolName: ""))?.isActionable == true)
    }

    // MARK: - P2-9：observePending 完整快照收敛

    @MainActor
    func testObservePendingCompleteSnapshotRemovesAbsentObservedEntriesOnly() {
        let mock = OwnershipMockAPI()
        let monitor = TaskMonitor(api: mock, account: account)
        monitor.registerSessionIDs(["S"])

        let ap1 = PendingApproval(approvalId: "ap-1", sessionId: "S", toolName: "write_file")
        let ap2 = PendingApproval(approvalId: "ap-2", sessionId: "S", toolName: "delete_file")
        let q1 = PendingQuestion(questionId: "q-1", sessionId: "S", questions: [])

        // 第一次恢复观察：两条审批 + 一条提问（默认 complete = true）。
        monitor.observePending(approvals: [ap1, ap2], questions: [q1])
        XCTAssertEqual(Set(monitor.approvals(forSession: "S").map(\.approvalId)), ["ap-1", "ap-2"])
        XCTAssertEqual(monitor.questions(forSession: "S").map(\.questionId), ["q-1"])

        // 在途新到的纯 SSE 条目（拉取期间才到达，服务端响应尚未包含它）。
        let inflight = PendingApproval(approvalId: "ap-inflight", sessionId: "S", toolName: "write_file")
        monitor.observe(PendingEvent(sessionId: "S", approval: inflight))

        // 第二次完整快照：ap-1 已处理/过期缺席 → 删除；ap-2 仍在；q-1 缺席 → 删除；
        // 纯 SSE 的 ap-inflight 不得被这次快照误删（留给下一轮带 startedAt 的轮询判定）。
        monitor.observePending(approvals: [ap2], questions: [])
        XCTAssertEqual(Set(monitor.approvals(forSession: "S").map(\.approvalId)), ["ap-2", "ap-inflight"])
        XCTAssertNil(monitor.pending.entry(for: ap1), "缺席且此前被快照确认过的审批应被移除")
        XCTAssertNil(monitor.pending.entry(for: q1), "缺席且此前被快照确认过的提问应被移除")
        XCTAssertNotNil(monitor.pending.entry(for: inflight), "纯 SSE 在途条目不得被 observePending 误删")
        XCTAssertEqual(monitor.peerHandledNoticeCount, 0, "观察快照的缺席删除不能断言「其他端已处理」")

        // 下一轮完整快照包含 ap-inflight：其 sources 加入 observed 后可被后续缺席收敛。
        monitor.observePending(approvals: [ap2, inflight], questions: [])
        monitor.observePending(approvals: [], questions: [])
        XCTAssertTrue(monitor.approvals(forSession: "S").isEmpty)
        XCTAssertEqual(monitor.peerHandledNoticeCount, 0)
    }

    @MainActor
    func testObservePendingMergeOnlyWhenTruncatedOrExplicitlyIncomplete() {
        let mock = OwnershipMockAPI()
        let monitor = TaskMonitor(api: mock, account: account)
        monitor.registerSessionIDs(["S"])

        let seed = PendingApproval(approvalId: "ap-seed", sessionId: "S", toolName: "write_file")
        monitor.observePending(approvals: [seed], questions: [])

        // 满额（审批上限 100 / 提问上限 20）可能是被截断的快照：不得删缺席项。
        let full = (0..<TaskMonitor.approvalSnapshotLimit).map {
            PendingApproval(approvalId: "ap-\($0)", sessionId: "S", toolName: "write_file")
        }
        monitor.observePending(approvals: full, questions: [])
        XCTAssertNotNil(monitor.pending.entry(for: seed), "满额审批快照可能被截断，不能删除缺席条目")

        let fullQuestions = (0..<TaskMonitor.questionSnapshotLimit).map {
            PendingQuestion(questionId: "q-\($0)", sessionId: "S", questions: [])
        }
        let seedQuestion = PendingQuestion(questionId: "q-seed", sessionId: "S", questions: [])
        monitor.observePending(approvals: [], questions: [seedQuestion])
        monitor.observePending(approvals: [], questions: fullQuestions)
        XCTAssertNotNil(monitor.pending.entry(for: seedQuestion), "满额提问快照可能被截断，不能删除缺席条目")

        // 显式 complete = false：只合并、不删除（旧行为向后兼容）。
        let keep = PendingApproval(approvalId: "ap-keep", sessionId: "S", toolName: "write_file")
        monitor.observePending(approvals: [keep], questions: [], complete: false)
        monitor.observePending(approvals: [], questions: [], complete: false)
        XCTAssertNotNil(monitor.pending.entry(for: keep))
    }

    // MARK: - refreshPending 失败不发布空快照

    @MainActor
    func testRefreshPendingFailureDoesNotPublishEmptySnapshotOrDropMonitorEntries() async throws {
        let seeded = PendingApproval(approvalId: "ap-existing", sessionId: "S", toolName: "write_file")
        let mock = OwnershipMockAPI(sessions: [AgentSession(sessionId: "S", origin: "chat")],
                                    pendingApprovals: [seeded], pendingQuestions: [])
        let store = CopilotStore(api: mock)
        let monitor = TaskMonitor(api: mock, account: account)
        wire(store: store, monitor: monitor)

        await store.loadSessions()
        await store.selectSession("S")
        let seededVisible = await eventually { !monitor.approvals(forSession: "S").isEmpty }
        XCTAssertTrue(seededVisible)
        XCTAssertEqual(monitor.approvals(forSession: "S").map(\.approvalId), ["ap-existing"])

        // 待办接口失败：refreshPending 不得把失败当空快照发布（否则 observePending 完整收敛会误删）。
        await mock.setPendingError(.network("离线"))
        await mock.setPendingApprovals([])
        await mock.setPendingQuestions([])
        await store.loadPending()
        XCTAssertEqual(monitor.approvals(forSession: "S").map(\.approvalId), ["ap-existing"],
                       "待办接口失败时全局索引不得被空快照清空")

        // 接口恢复并返回空（已处理/过期）：完整快照才移除缺席项，且不计入「他端已处理」。
        await mock.setPendingError(nil)
        await store.loadPending()
        XCTAssertTrue(monitor.approvals(forSession: "S").isEmpty)
        XCTAssertEqual(monitor.peerHandledNoticeCount, 0)
    }
}
