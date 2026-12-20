import XCTest
@testable import FachuanKit

private actor MockCopilotAPI: CopilotAPI {
    struct SentCall: Sendable, Equatable {
        var sessionId: String
        var message: String
        var agents: [AgentSpec]
        var idempotencyKey: String
    }

    struct UploadCall: Sendable, Equatable {
        var sessionId: String
        var filename: String
        var mime: String
        var data: Data
    }

    struct ApprovalCall: Sendable, Equatable {
        var approvalId: String
        var approved: Bool
        var reason: String
    }

    struct AnswerCall: Sendable, Equatable {
        var questionId: String
        var answers: [QuestionAnswerItem]
        var skipped: Bool
    }

    struct RenameCall: Sendable, Equatable {
        var sessionId: String
        var title: String
    }

    struct UiActionResultCall: Sendable, Equatable {
        var callId: String
        var outcome: String
        var code: String
    }

    var sessions: [AgentSession]
    var history: [String: [AgentHistoryMessage]]
    var pendingApprovalRows: [PendingApproval]
    var pendingQuestionRows: [PendingQuestion]
    var backends: [BackendOption]
    var uploadReceipt: AttachmentReceipt
    var approvalResult = ApprovalDecideResult(success: true, approved: true, error: nil)
    var answerReceipt = QuestionAnswerReceipt(success: true, accepted: true, note: nil, error: nil)
    var sendError: FachuanAPIError?

    var sentCalls: [SentCall] = []
    var uploadCalls: [UploadCall] = []
    var abortCalls: [String] = []
    var approvalCalls: [ApprovalCall] = []
    var answerCalls: [AnswerCall] = []
    var createdAgentKinds: [String?] = []
    var createdScopes: [SessionScope] = []
    var renameCalls: [RenameCall] = []
    var deleteCalls: [String] = []
    var listSessionsCount = 0
    var historyBefore: [String: [AgentHistoryMessage]] = [:]
    var backgroundReturn = BackgroundOut(sessionId: "s1")
    var submitTaskReturn = AgentTaskReceipt(sessionId: "s1", taskId: "t1", taskState: "queued")
    var cancelTaskReceipt = TaskCancelReceipt(success: true, taskState: "cancelled")
    var skillsReturn: [SkillOut] = []
    var usageReturn = UsageSummary()
    var folderEntriesReturn = FolderEntries(browsable: false)
    var folderEntriesBySubpath: [String: FolderEntries] = [:]
    var searchReturn = GlobalSearchResult()
    var submitTaskCalls: [SubmitTaskCall] = []
    var cancelTaskCalls: [String] = []
    var toggleSkillCalls: [ToggleSkillCall] = []
    var folderEntriesCalls: [FolderEntriesCall] = []
    var uiActionResultCalls: [UiActionResultCall] = []
    var uiSnapshotCalls: [String] = []

    struct SubmitTaskCall: Sendable, Equatable {
        var message: String
        var title: String
        var scope: SessionScope
    }

    struct ToggleSkillCall: Sendable, Equatable {
        var key: String
        var enabled: Bool
    }

    struct FolderEntriesCall: Sendable, Equatable {
        var origin: String
        var refId: Int?
        var subpath: String
    }

    private var continuation: AsyncThrowingStream<SSEFrame, Error>.Continuation?

    init(
        sessions: [AgentSession],
        history: [String: [AgentHistoryMessage]],
        pendingApprovals: [PendingApproval],
        pendingQuestions: [PendingQuestion],
        backends: [BackendOption] = [],
        uploadReceipt: AttachmentReceipt = AttachmentReceipt(
            attachmentId: "att-1",
            filename: "材料.pdf",
            size: 3,
            mime: "application/pdf"
        )
    ) {
        self.sessions = sessions
        self.history = history
        self.pendingApprovalRows = pendingApprovals
        self.pendingQuestionRows = pendingQuestions
        self.backends = backends
        self.uploadReceipt = uploadReceipt
    }

    func setSendError(_ error: FachuanAPIError?) {
        sendError = error
    }

    func setBackground(_ value: BackgroundOut) {
        backgroundReturn = value
    }

    func setHistoryBefore(_ value: [String: [AgentHistoryMessage]]) {
        historyBefore = value
    }

    func setSubmitTaskReturn(_ value: AgentTaskReceipt) {
        submitTaskReturn = value
    }

    func setSkills(_ value: [SkillOut]) {
        skillsReturn = value
    }

    func setUsage(_ value: UsageSummary) {
        usageReturn = value
    }

    func setFolderEntries(_ value: FolderEntries, bySubpath: [String: FolderEntries]) {
        folderEntriesReturn = value
        folderEntriesBySubpath = bySubpath
    }

    func setSearch(_ value: GlobalSearchResult) {
        searchReturn = value
    }

    // MARK: - CopilotAPI

    func listSessions(limit: Int, origin: String?, caseId: Int?, contractId: Int?) async throws -> [AgentSession] {
        listSessionsCount += 1
        return sessions
    }

    func createSession(title: String, agentKind: String?, scope: SessionScope) async throws -> AgentSession {
        createdAgentKinds.append(agentKind)
        createdScopes.append(scope)
        let session = AgentSession(
            sessionId: "created-\(sessions.count + 1)",
            title: title,
            agentKind: agentKind ?? "pi",
            origin: scope.origin,
            caseId: scope.kind == .caseGroup ? scope.refId : nil,
            contractId: scope.kind == .contract ? scope.refId : nil
        )
        sessions.append(session)
        return session
    }

    func renameSession(sessionId: String, title: String) async throws -> AgentSession {
        renameCalls.append(RenameCall(sessionId: sessionId, title: title))
        if let index = sessions.firstIndex(where: { $0.sessionId == sessionId }) {
            sessions[index].title = title
            return sessions[index]
        }
        return AgentSession(sessionId: sessionId, title: title)
    }

    func deleteSession(sessionId: String) async throws -> Int {
        deleteCalls.append(sessionId)
        let before = sessions.count
        sessions.removeAll { $0.sessionId == sessionId }
        return before - sessions.count
    }

    func fetchHistory(sessionId: String, limit: Int, beforeId: Int?) async throws -> [AgentHistoryMessage] {
        if beforeId != nil, let rows = historyBefore[sessionId] {
            return rows
        }
        return history[sessionId] ?? []
    }

    func fetchBackends() async throws -> [BackendOption] {
        backends
    }

    func sessionStats(sessionId: String) async throws -> SessionStats {
        SessionStats(
            outputTokens: 0,
            inputTokens: 0,
            cacheReadTokens: 0,
            cacheWriteTokens: 0,
            contextUsedTokens: nil,
            contextTotalTokens: nil,
            contextPercent: nil
        )
    }

    func compact(sessionId: String) async throws -> CompactReceipt {
        CompactReceipt(compacted: true, contextUsedTokens: 100, contextTotalTokens: 1000)
    }

    func fetchScopeOptions() async throws -> [ScopeOption] {
        []
    }

    var steerCalls: [SteerCall] = []
    var followUpCalls: [SteerCall] = []
    var clearQueueCalls: [String] = []
    var cancelToolCalls: [(String, String)] = []
    var regenerated: [(String, Int, RegenerateMode, String?)] = []
    var replayReturn: [AgentStreamEvent] = []
    var steerResult = SteerReceipt(success: true, disposition: "queued")

    struct SteerCall: Sendable, Equatable {
        var sessionId: String
        var message: String
    }

    func steer(sessionId: String, message: String) async throws -> SteerReceipt {
        steerCalls.append(SteerCall(sessionId: sessionId, message: message))
        return steerResult
    }

    func followUp(sessionId: String, message: String) async throws -> SteerReceipt {
        followUpCalls.append(SteerCall(sessionId: sessionId, message: message))
        return steerResult
    }

    func clearQueue(sessionId: String) async throws -> ClearQueueReceipt {
        clearQueueCalls.append(sessionId)
        return ClearQueueReceipt(success: true, messages: ["已撤回"])
    }

    func cancelTool(sessionId: String, toolCallId: String) async throws -> ToolCancelReceipt {
        cancelToolCalls.append((sessionId, toolCallId))
        return ToolCancelReceipt(ok: true, reason: "已请求取消", toolCallId: toolCallId)
    }

    func replayEvents(sessionId: String, lastEventId: Int) async throws -> [AgentStreamEvent] {
        replayReturn
    }

    func regenerate(
        sessionId: String,
        fromMessageId: Int,
        mode: RegenerateMode,
        agent: String?
    ) async throws -> AsyncThrowingStream<SSEFrame, Error> {
        regenerated.append((sessionId, fromMessageId, mode, agent))
        let (stream, continuation) = AsyncThrowingStream<SSEFrame, Error>.makeStream()
        self.continuation = continuation
        return stream
    }

    func sendMessage(
        sessionId: String,
        message: String,
        agents: [AgentSpec],
        idempotencyKey: String
    ) async throws -> AsyncThrowingStream<SSEFrame, Error> {
        if let sendError { throw sendError }
        sentCalls.append(SentCall(
            sessionId: sessionId,
            message: message,
            agents: agents,
            idempotencyKey: idempotencyKey
        ))
        let (stream, continuation) = AsyncThrowingStream<SSEFrame, Error>.makeStream()
        self.continuation = continuation
        return stream
    }

    func abort(sessionId: String) async throws -> AbortReceipt {
        abortCalls.append(sessionId)
        return AbortReceipt(success: true, disposition: "aborted")
    }

    func decideApproval(approvalId: String, approved: Bool, reason: String) async throws -> ApprovalDecideResult {
        approvalCalls.append(ApprovalCall(approvalId: approvalId, approved: approved, reason: reason))
        return approvalResult
    }

    func pendingApprovals() async throws -> [PendingApproval] {
        pendingApprovalRows
    }

    func answerQuestion(questionId: String, answers: [QuestionAnswerItem], skipped: Bool) async throws -> QuestionAnswerReceipt {
        answerCalls.append(AnswerCall(questionId: questionId, answers: answers, skipped: skipped))
        return answerReceipt
    }

    func pendingQuestions() async throws -> [PendingQuestion] {
        pendingQuestionRows
    }

    func rateMessage(messageId: Int, rating: String) async throws -> RatingReceipt {
        RatingReceipt(messageId: messageId, rating: rating)
    }

    func uploadAttachment(sessionId: String, filename: String, mime: String, data: Data) async throws -> AttachmentReceipt {
        uploadCalls.append(UploadCall(sessionId: sessionId, filename: filename, mime: mime, data: data))
        return uploadReceipt
    }

    func submitUiActionResult(
        callId: String,
        outcome: String,
        code: String,
        detail: String,
        observedLocation: String
    ) async throws {
        uiActionResultCalls.append(UiActionResultCall(callId: callId, outcome: outcome, code: code))
    }

    func submitUiSnapshot(
        requestId: String,
        state: [String: JSONValue],
        route: String,
        note: String?,
        availableActions: [String],
        blockedActions: [String],
        privateState: [String: JSONValue]
    ) async throws {
        uiSnapshotCalls.append(requestId)
    }

    // MARK: - Test controls

    func yield(_ event: AgentStreamEvent, id: Int? = nil) {
        continuation?.yield(SSEFrame(id: id, event: event))
    }

    func finishStream() {
        continuation?.finish()
        continuation = nil
    }

    // MARK: - 域补充方法

    func fetchBackground(sessionId: String) async throws -> BackgroundOut {
        backgroundReturn
    }

    func submitTask(message: String, title: String, scope: SessionScope) async throws -> AgentTaskReceipt {
        submitTaskCalls.append(SubmitTaskCall(message: message, title: title, scope: scope))
        return submitTaskReturn
    }

    func cancelTask(sessionId: String) async throws -> TaskCancelReceipt {
        cancelTaskCalls.append(sessionId)
        return cancelTaskReceipt
    }

    func fetchSkills() async throws -> [SkillOut] {
        skillsReturn
    }

    func toggleSkill(key: String, enabled: Bool) async throws -> SkillToggleReceipt {
        toggleSkillCalls.append(ToggleSkillCall(key: key, enabled: enabled))
        return SkillToggleReceipt(key: key, enabled: enabled)
    }

    func fetchUsage(days: Int) async throws -> UsageSummary {
        usageReturn
    }

    func fetchFolderEntries(scope: SessionScope, subpath: String) async throws -> FolderEntries {
        folderEntriesCalls.append(FolderEntriesCall(origin: scope.origin, refId: scope.refId, subpath: subpath))
        return folderEntriesBySubpath[subpath] ?? folderEntriesReturn
    }

    func globalSearch(query: String, limit: Int) async throws -> GlobalSearchResult {
        searchReturn
    }
}

final class StateCopilotStoreTests: XCTestCase {
    private func makeEvent(_ type: String, _ configure: (inout AgentStreamEvent) -> Void = { _ in }) -> AgentStreamEvent {
        var event = AgentStreamEvent(type: type)
        configure(&event)
        return event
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

    @MainActor
    func testSendAppendsMessagesAndStreamsToDone() async {
        let mock = MockCopilotAPI(
            sessions: [AgentSession(sessionId: "s1", title: "示例会话")],
            history: [:],
            pendingApprovals: [],
            pendingQuestions: []
        )
        let store = CopilotStore(api: mock)
        await store.loadSessions()
        XCTAssertEqual(store.sessions.map(\.sessionId), ["s1"])

        await store.selectSession("s1")
        XCTAssertEqual(store.currentSessionId, "s1")
        XCTAssertFalse(store.isLoadingHistory)
        XCTAssertTrue(store.messages.isEmpty)

        store.selectedBackend = "pi"
        store.selectedModel = "kimi-test"
        store.send(text: "  你好  ", attachments: [])

        XCTAssertTrue(store.isStreaming)
        XCTAssertEqual(store.messages.count, 2)
        XCTAssertEqual(store.messages[0].role, .user)
        XCTAssertEqual(store.messages[0].content, "你好")
        XCTAssertEqual(store.messages[1].role, .assistant)
        XCTAssertTrue(store.messages[1].streaming)

        var matched = await eventually { await mock.sentCalls.count == 1 }
        XCTAssertTrue(matched)
        let sent = await mock.sentCalls[0]
        XCTAssertEqual(sent.sessionId, "s1")
        XCTAssertEqual(sent.message, "你好")
        XCTAssertEqual(sent.agents, [AgentSpec(kind: "pi", model: "kimi-test")])
        XCTAssertFalse(sent.idempotencyKey.isEmpty)
        XCTAssertNotNil(UUID(uuidString: sent.idempotencyKey))

        await mock.yield(makeEvent("thinking") { $0.content = "想" })
        await mock.yield(makeEvent("delta") { $0.content = "答" })
        matched = await eventually { store.messages[1].content == "答" }
        XCTAssertTrue(matched)
        XCTAssertEqual(store.messages[1].thinking, "想")
        XCTAssertTrue(store.messages[1].thinkingDone)

        await mock.yield(makeEvent("delta") { $0.content = "案" })
        await mock.yield(makeEvent("citations") {
            $0.citations = [Citation(
                citeNo: 1, kind: "statute", refId: 1, name: "示例法条",
                page: 2, clause: nil, chunkId: nil, text: nil, keywords: nil
            )]
        })
        await mock.yield(makeEvent("usage") {
            $0.outputTokens = 10
            $0.inputTokens = 20
            $0.cacheReadTokens = 3
            $0.cacheWriteTokens = 4
        })
        await mock.yield(makeEvent("approval_request") {
            $0.approvalId = "ap-1"
            $0.toolName = "delete_file"
            $0.message = "确认？"
        })
        let spec = QuestionSpec(
            id: "q1", question: "请选择", context: nil, options: nil,
            allowFreeform: nil, allowMultiple: nil, allowComment: nil
        )
        await mock.yield(makeEvent("question_request") {
            $0.questionId = "q-1"
            $0.questions = [spec]
            $0.timeoutSeconds = 30
        })
        await mock.yield(makeEvent("done") {
            $0.messageId = 101
            $0.finishReason = "ok"
            $0.sessionId = "s1"
        })
        await mock.finishStream()

        matched = await eventually { !store.isStreaming }
        XCTAssertTrue(matched)
        XCTAssertEqual(store.messages[1].content, "答案")
        XCTAssertEqual(store.messages[1].serverId, 101)
        XCTAssertFalse(store.messages[1].streaming)
        XCTAssertFalse(store.messages[1].failed)
        XCTAssertEqual(store.messages[1].citations.count, 1)
        XCTAssertEqual(store.approvals.count, 1)
        XCTAssertEqual(store.approvals[0].sessionId, "s1")
        XCTAssertEqual(store.questions.count, 1)
        XCTAssertEqual(store.questions[0].sessionId, "s1")
        XCTAssertEqual(store.questions[0].timeoutSeconds, 30)
        XCTAssertEqual(store.turnOutputTokens, 10)
        XCTAssertEqual(store.turnInputTokens, 20)
        XCTAssertEqual(store.turnCacheReadTokens, 3)
        XCTAssertEqual(store.turnCacheWriteTokens, 4)
        XCTAssertNil(store.errorMessage)
    }

    @MainActor
    func testSendUploadsAttachmentsBeforeSending() async {
        let mock = MockCopilotAPI(
            sessions: [AgentSession(sessionId: "s1")],
            history: [:],
            pendingApprovals: [],
            pendingQuestions: []
        )
        let store = CopilotStore(api: mock)
        await store.selectSession("s1")
        store.send(text: "请分析", attachments: [
            OutgoingAttachment(filename: "合同.pdf", mime: "application/pdf", data: Data([1, 2, 3])),
            OutgoingAttachment(filename: "证据.png", mime: "image/png", data: Data([4])),
        ])

        let matched = await eventually { await mock.sentCalls.count == 1 }
        XCTAssertTrue(matched)

        let uploads = await mock.uploadCalls
        XCTAssertEqual(uploads.count, 2)
        XCTAssertEqual(uploads[0].sessionId, "s1")
        XCTAssertEqual(uploads[0].filename, "合同.pdf")
        XCTAssertEqual(uploads[0].mime, "application/pdf")
        XCTAssertEqual(uploads[0].data, Data([1, 2, 3]))
        XCTAssertEqual(uploads[1].sessionId, "s1")
        XCTAssertEqual(uploads[1].filename, "证据.png")
        XCTAssertEqual(uploads[1].mime, "image/png")
        XCTAssertEqual(uploads[1].data, Data([4]))

        let expected = "请分析\n\n[已上传附件：材料.pdf (attachment_id=att-1)]\n[已上传附件：材料.pdf (attachment_id=att-1)]"
        let sent = await mock.sentCalls[0]
        XCTAssertEqual(sent.message, expected)
        XCTAssertEqual(store.messages[0].content, expected)

        await mock.finishStream()
        let finished = await eventually { !store.isStreaming }
        XCTAssertTrue(finished)
        let abortCalls = await mock.abortCalls
        XCTAssertTrue(abortCalls.isEmpty)
    }

    @MainActor
    func testStopCancelsStreamAndCallsAbort() async {
        let mock = MockCopilotAPI(
            sessions: [AgentSession(sessionId: "s1")],
            history: [:],
            pendingApprovals: [],
            pendingQuestions: []
        )
        let store = CopilotStore(api: mock)
        await store.selectSession("s1")
        store.send(text: "停止测试")

        var matched = await eventually { await mock.sentCalls.count == 1 }
        XCTAssertTrue(matched)
        await mock.yield(makeEvent("delta") { $0.content = "部分" })
        matched = await eventually { store.messages[1].content == "部分" }
        XCTAssertTrue(matched)

        store.stop()
        XCTAssertFalse(store.isStreaming)
        XCTAssertFalse(store.messages[1].streaming)
        XCTAssertNil(store.errorMessage)

        matched = await eventually { await mock.abortCalls == ["s1"] }
        XCTAssertTrue(matched)

        await mock.finishStream()
        try? await Task.sleep(nanoseconds: 20_000_000)
        XCTAssertEqual(store.messages[1].content, "部分")
        XCTAssertFalse(store.messages[1].failed)
        XCTAssertNil(store.errorMessage)
    }

    @MainActor
    func testSelectSessionResetsAndLoadsHistoryAndPending() async {
        let history: [String: [AgentHistoryMessage]] = [
            "s1": [AgentHistoryMessage(messageId: 1, role: "user", content: "旧问题")],
            "s2": [
                AgentHistoryMessage(messageId: 7, role: "user", content: "[当前页面：页面A]\n问题二"),
                AgentHistoryMessage(messageId: 8, role: "assistant", content: "回答二",
                                    metadata: ["model": .string("m1")]),
            ],
        ]
        let mock = MockCopilotAPI(
            sessions: [AgentSession(sessionId: "s1"), AgentSession(sessionId: "s2")],
            history: history,
            pendingApprovals: [
                PendingApproval(approvalId: "a2", sessionId: "s1", toolName: "tool_a"),
                PendingApproval(approvalId: "a1", sessionId: "s2", toolName: "tool_b"),
            ],
            pendingQuestions: [
                PendingQuestion(questionId: "q2", sessionId: "s1", questions: []),
                PendingQuestion(questionId: "q1", sessionId: "s2", questions: []),
            ]
        )
        let store = CopilotStore(api: mock)
        await store.loadSessions()
        await store.selectSession("s1")
        XCTAssertEqual(store.messages.map(\.content), ["旧问题"])
        XCTAssertEqual(store.approvals.map(\.approvalId), ["a2"])
        XCTAssertEqual(store.questions.map(\.questionId), ["q2"])

        await store.selectSession("s2")
        XCTAssertEqual(store.currentSessionId, "s2")
        XCTAssertEqual(store.messages.count, 2)
        XCTAssertEqual(store.messages[0].content, "问题二")
        XCTAssertEqual(store.messages[0].pageHint, "页面A")
        XCTAssertEqual(store.messages[1].content, "回答二")
        XCTAssertEqual(store.messages[1].model, "m1")
        XCTAssertEqual(store.approvals.map(\.approvalId), ["a1"])
        XCTAssertEqual(store.questions.map(\.questionId), ["q1"])
        XCTAssertFalse(store.isLoadingHistory)
    }

    @MainActor
    func testErrorFrameMarksPlaceholderFailedAndSetsErrorMessage() async {
        let mock = MockCopilotAPI(
            sessions: [AgentSession(sessionId: "s1")],
            history: [:],
            pendingApprovals: [],
            pendingQuestions: []
        )
        let store = CopilotStore(api: mock)
        await store.selectSession("s1")
        store.send(text: "会失败")
        var matched = await eventually { await mock.sentCalls.count == 1 }
        XCTAssertTrue(matched)

        await mock.yield(makeEvent("error") { $0.message = "示例错误" })
        await mock.yield(makeEvent("done") { $0.messageId = 55; $0.finishReason = "error" })
        await mock.finishStream()
        matched = await eventually { !store.isStreaming }
        XCTAssertTrue(matched)
        XCTAssertEqual(store.errorMessage, "示例错误")
        XCTAssertTrue(store.messages[1].failed)
        XCTAssertFalse(store.messages[1].streaming)
        XCTAssertEqual(store.messages[1].serverId, 55)
    }

    @MainActor
    func testSendMessageThrowMarksPlaceholderFailed() async {
        let mock = MockCopilotAPI(
            sessions: [AgentSession(sessionId: "s1")],
            history: [:],
            pendingApprovals: [],
            pendingQuestions: []
        )
        await mock.setSendError(.network("模拟断网"))
        let store = CopilotStore(api: mock)
        await store.selectSession("s1")
        store.send(text: "断网测试")

        let matched = await eventually { !store.isStreaming }
        XCTAssertTrue(matched)
        XCTAssertTrue(store.messages[1].failed)
        XCTAssertFalse(store.messages[1].streaming)
        XCTAssertNotNil(store.errorMessage)
        XCTAssertTrue(store.errorMessage?.contains("模拟断网") == true)
    }

    @MainActor
    func testApproveAndAnswerRemoveCardsAfterSuccess() async {
        let mock = MockCopilotAPI(
            sessions: [],
            history: [:],
            pendingApprovals: [],
            pendingQuestions: []
        )
        let store = CopilotStore(api: mock)

        let approval = PendingApproval(approvalId: "ap-1", sessionId: "s1", toolName: "delete_file")
        store.approvals = [approval]
        await store.approve(approval, approved: true, reason: "同意")
        XCTAssertTrue(store.approvals.isEmpty)
        let approvalCalls = await mock.approvalCalls
        XCTAssertEqual(approvalCalls.count, 1)
        XCTAssertEqual(approvalCalls[0].approvalId, "ap-1")
        XCTAssertTrue(approvalCalls[0].approved)
        XCTAssertEqual(approvalCalls[0].reason, "同意")

        let question = PendingQuestion(questionId: "q-1", sessionId: "s1", questions: [])
        store.questions = [question]
        let answer = QuestionAnswerItem(id: "q1", selections: ["A"], text: "", comment: "")
        await store.answer(question: question, answers: [answer], skipped: false)
        XCTAssertTrue(store.questions.isEmpty)
        let answerCalls = await mock.answerCalls
        XCTAssertEqual(answerCalls.count, 1)
        XCTAssertEqual(answerCalls[0].questionId, "q-1")
        XCTAssertEqual(answerCalls[0].answers, [answer])
        XCTAssertFalse(answerCalls[0].skipped)
    }

    @MainActor
    func testSessionCRUDAndBackendDefaultSelection() async {
        let option = BackendOption(
            kind: "pi",
            label: "示例后端",
            description: "示例",
            available: true,
            reason: "",
            capabilities: nil,
            models: ["m1"],
            defaultModel: "m1",
            modelsAgeSeconds: nil,
            modelsStale: nil,
            action: nil,
            actionLabel: nil
        )
        let mock = MockCopilotAPI(
            sessions: [AgentSession(sessionId: "old", title: "旧会话")],
            history: [:],
            pendingApprovals: [],
            pendingQuestions: [],
            backends: [option]
        )
        let store = CopilotStore(api: mock)
        await store.loadSessions()
        await store.loadBackends()
        XCTAssertEqual(store.backends.map(\.kind), ["pi"])
        XCTAssertEqual(store.selectedBackend, "pi")
        XCTAssertEqual(store.selectedModel, "m1")

        await store.renameSession(id: "old", title: "新标题")
        XCTAssertEqual(store.sessions.first?.title, "新标题")

        await store.newSession(agentKind: "pi")
        XCTAssertEqual(store.currentSessionId, "created-2")
        XCTAssertEqual(store.sessions.count, 2)
        let createdKinds = await mock.createdAgentKinds
        XCTAssertEqual(createdKinds, ["pi"])

        await store.deleteSession("created-2")
        XCTAssertNil(store.currentSessionId)
        XCTAssertEqual(store.sessions.map(\.sessionId), ["old"])
        let deleted = await mock.deleteCalls
        XCTAssertEqual(deleted, ["created-2"])
    }

    // MARK: - 后台 / 历史 / 任务 / 技能 / 用量 / 文件夹 / 搜索 / 错误

    @MainActor
    func testRefreshBackgroundWritesBackground() async {
        let mock = MockCopilotAPI(
            sessions: [AgentSession(sessionId: "s1")],
            history: [:],
            pendingApprovals: [],
            pendingQuestions: []
        )
        await mock.setBackground(BackgroundOut(sessionId: "s1", items: [], running: 2))
        let store = CopilotStore(api: mock)
        await store.refreshBackground()
        XCTAssertNil(store.background)

        await store.selectSession("s1")
        await store.refreshBackground()
        XCTAssertEqual(store.background?.running, 2)
        XCTAssertEqual(store.background?.sessionId, "s1")
    }

    @MainActor
    func testCompleteRunRefreshesSessions() async {
        let mock = MockCopilotAPI(
            sessions: [AgentSession(sessionId: "s1")],
            history: [:],
            pendingApprovals: [],
            pendingQuestions: []
        )
        let store = CopilotStore(api: mock)
        await store.selectSession("s1")
        let before = await mock.listSessionsCount
        store.send(text: "示例问题")
        var matched = await eventually { await mock.sentCalls.count == 1 }
        XCTAssertTrue(matched)
        await mock.finishStream()
        matched = await eventually { await mock.listSessionsCount > before }
        XCTAssertTrue(matched, "completeRun 后应刷新会话列表")
    }

    @MainActor
    func testLoadOlderHistoryPrependsAndStopsPaging() async {
        let latest = (1...200).map { AgentHistoryMessage(messageId: 100 + $0, role: "user", content: "问题\($0)") }
        let older: [AgentHistoryMessage] = [AgentHistoryMessage(messageId: 100, role: "user", content: "更早的问题")]
        let mock = MockCopilotAPI(
            sessions: [AgentSession(sessionId: "s1"), AgentSession(sessionId: "s2")],
            history: ["s1": latest, "s2": latest],
            pendingApprovals: [],
            pendingQuestions: []
        )
        await mock.setHistoryBefore(["s1": older, "s2": older])
        let store = CopilotStore(api: mock)
        await store.loadSessions()
        await store.selectSession("s1")
        XCTAssertFalse(store.noMoreHistory)
        XCTAssertEqual(store.messages.count, 200)

        await store.loadOlderHistory()
        XCTAssertEqual(store.messages.count, 201)
        XCTAssertEqual(store.messages.first?.content, "更早的问题")
        XCTAssertEqual(store.messages.first?.serverId, 100)
        XCTAssertTrue(store.noMoreHistory)
        XCTAssertFalse(store.isLoadingOlder)

        // 再翻一次不再请求（已到头、已去重）
        await store.loadOlderHistory()
        XCTAssertEqual(store.messages.count, 201)

        // 切会话清分页标记
        await store.selectSession("s2")
        XCTAssertFalse(store.noMoreHistory)
        XCTAssertFalse(store.isLoadingOlder)
        XCTAssertEqual(store.messages.count, 200)
    }

    @MainActor
    func testSubmitTaskSelectsReceiptSessionAndCancelTaskInvokesAPI() async {
        let mock = MockCopilotAPI(
            sessions: [AgentSession(sessionId: "task-1", origin: "task", taskState: "running")],
            history: [:],
            pendingApprovals: [],
            pendingQuestions: []
        )
        await mock.setSubmitTaskReturn(
            AgentTaskReceipt(sessionId: "task-1", taskId: "t1", taskState: "running")
        )
        let store = CopilotStore(api: mock)
        await store.loadSessions()
        await store.submitTask(text: "  示例任务  ")
        XCTAssertEqual(store.currentSessionId, "task-1")
        let calls = await mock.submitTaskCalls
        XCTAssertEqual(calls.count, 1)
        XCTAssertEqual(calls[0].message, "示例任务")
        XCTAssertEqual(calls[0].scope, .chat)

        await store.cancelTask()
        let cancelled = await mock.cancelTaskCalls
        XCTAssertEqual(cancelled, ["task-1"])
        XCTAssertNil(store.errorMessage)
    }

    @MainActor
    func testLoadSkillsToggleSkillAndLoadUsage() async {
        let mock = MockCopilotAPI(
            sessions: [],
            history: [:],
            pendingApprovals: [],
            pendingQuestions: []
        )
        await mock.setSkills([SkillOut(key: "skill-a", name: "示例技能", enabled: true)])
        await mock.setUsage(UsageSummary(runs: 3, totalTokens: 100))
        let store = CopilotStore(api: mock)
        await store.loadSkills()
        XCTAssertEqual(store.skills.map(\.key), ["skill-a"])

        await store.toggleSkill(key: "skill-a", enabled: false)
        XCTAssertFalse(store.skills[0].enabled)
        let toggles = await mock.toggleSkillCalls
        XCTAssertEqual(toggles, [MockCopilotAPI.ToggleSkillCall(key: "skill-a", enabled: false)])

        await store.loadUsage(days: 7)
        XCTAssertEqual(store.usage?.runs, 3)
        XCTAssertEqual(store.usage?.totalTokens, 100)
    }

    @MainActor
    func testLoadFolderEntriesAndScopeRows() async {
        let mock = MockCopilotAPI(
            sessions: [],
            history: [:],
            pendingApprovals: [],
            pendingQuestions: []
        )
        await mock.setFolderEntries(
            FolderEntries(
                browsable: true,
                folders: [FolderEntry(name: "子目录", subpath: "子目录")],
                files: [FolderFileEntry(name: "根文件.pdf", subpath: "根文件.pdf")]
            ),
            bySubpath: [
                "子目录": FolderEntries(
                    browsable: true,
                    files: [FolderFileEntry(name: "子文件.pdf", subpath: "子目录/子文件.pdf")]
                ),
            ]
        )
        let store = CopilotStore(api: mock)
        let scope = SessionScope(kind: .contract, refId: 9, title: "示例合同")
        let entries = await store.loadFolderEntries(scope: scope, subpath: "")
        XCTAssertEqual(entries?.files.map(\.name), ["根文件.pdf"])

        let rows = await store.loadScopeFolderRows(scope: scope)
        XCTAssertEqual(rows.map(\.name), ["根文件.pdf", "子文件.pdf"])

        // 不可浏览 → 空行
        let hiddenMock = MockCopilotAPI(
            sessions: [],
            history: [:],
            pendingApprovals: [],
            pendingQuestions: []
        )
        await hiddenMock.setFolderEntries(FolderEntries(browsable: false, message: "示例无权限"), bySubpath: [:])
        let hiddenStore = CopilotStore(api: hiddenMock)
        let hiddenRows = await hiddenStore.loadScopeFolderRows(
            scope: SessionScope(kind: .contract, refId: 10, title: "示例合同")
        )
        XCTAssertTrue(hiddenRows.isEmpty)
    }

    @MainActor
    func testGlobalSearchCombinesCasesAndContracts() async {
        let mock = MockCopilotAPI(
            sessions: [],
            history: [:],
            pendingApprovals: [],
            pendingQuestions: []
        )
        await mock.setSearch(GlobalSearchResult(
            cases: [SearchResultItem(id: 1, title: "示例案件")],
            contracts: [SearchResultItem(id: 2, title: "示例合同")]
        ))
        let store = CopilotStore(api: mock)
        let results = await store.globalSearch(query: "  示例  ")
        XCTAssertEqual(results.map(\.id), [1, 2])
        let empty = await store.globalSearch(query: "   ")
        XCTAssertTrue(empty.isEmpty)
    }

    @MainActor
    func testErrorFrameRecordsCodeScopeDetailAndDismissClears() async {
        let mock = MockCopilotAPI(
            sessions: [AgentSession(sessionId: "s1")],
            history: [:],
            pendingApprovals: [],
            pendingQuestions: []
        )
        let store = CopilotStore(api: mock)
        await store.selectSession("s1")
        store.send(text: "示例问题")
        var matched = await eventually { await mock.sentCalls.count == 1 }
        XCTAssertTrue(matched)

        await mock.yield(makeEvent("error") { event in
            event.message = "示例限流"
            event.code = "RATE_LIMITED"
            event.scope = "model"
            event.detail = ["retryAfterSeconds": .int(4)]
        })
        await mock.finishStream()
        matched = await eventually { !store.isStreaming }
        XCTAssertTrue(matched)
        XCTAssertEqual(store.errorMessage, "示例限流")
        XCTAssertEqual(store.lastErrorCode, "RATE_LIMITED")
        XCTAssertEqual(store.lastErrorScope, "model")
        XCTAssertEqual(store.lastErrorDetail?["retryAfterSeconds"], .int(4))

        store.dismissError()
        XCTAssertNil(store.errorMessage)
        XCTAssertNil(store.lastErrorCode)
        XCTAssertNil(store.lastErrorScope)
        XCTAssertNil(store.lastErrorDetail)
    }

    @MainActor
    func testSelectSessionWhileStreamingAbortsPreviousSession() async {
        let mock = MockCopilotAPI(
            sessions: [AgentSession(sessionId: "s1"), AgentSession(sessionId: "s2")],
            history: [:],
            pendingApprovals: [],
            pendingQuestions: []
        )
        let store = CopilotStore(api: mock)
        await store.loadSessions()
        await store.selectSession("s1")
        store.send(text: "示例问题")
        var matched = await eventually { await mock.sentCalls.count == 1 }
        XCTAssertTrue(matched)
        XCTAssertTrue(store.isStreaming)

        await store.selectSession("s2")
        XCTAssertEqual(store.currentSessionId, "s2")
        matched = await eventually { await mock.abortCalls.contains("s1") }
        XCTAssertTrue(matched, "切会话应 abort 旧会话")
    }

    @MainActor
    func testPollingRequestedResumesAfterSelectSessionAndStopsOnNewSession() async {
        let mock = MockCopilotAPI(
            sessions: [AgentSession(sessionId: "s1"), AgentSession(sessionId: "s2")],
            history: [:],
            pendingApprovals: [],
            pendingQuestions: []
        )
        let store = CopilotStore(api: mock)
        await store.loadSessions()
        XCTAssertFalse(store.pollingRequested)

        store.startPolling(intervalNanoseconds: 3_600_000_000_000)
        XCTAssertTrue(store.pollingRequested)
        await store.selectSession("s1")
        XCTAssertTrue(store.pollingRequested, "切会话后恢复轮询")
        await store.newSession(agentKind: "pi")
        XCTAssertFalse(store.pollingRequested, "新建会话停止轮询")
        store.stopPolling()
    }

    // MARK: - 多栏 / 锚点 / 引用 / UI 动作

    @MainActor
    func testSendMultiLaneRoutesEventsByAgent() async {
        let mock = MockCopilotAPI(
            sessions: [AgentSession(sessionId: "s1")],
            history: [:],
            pendingApprovals: [],
            pendingQuestions: []
        )
        let store = CopilotStore(api: mock)
        await store.selectSession("s1")
        store.selectedAgents = [AgentSpec(kind: "pi"), AgentSpec(kind: "dsh")]
        store.send(text: "问")

        let assistants = store.messages.filter { $0.role == .assistant }
        XCTAssertEqual(assistants.count, 2)
        XCTAssertEqual(assistants.map(\.agentKind), ["pi", "dsh"])
        XCTAssertTrue(assistants.allSatisfy(\.streaming))
        XCTAssertEqual(store.activeLaneAgents, ["pi", "dsh"])

        var matched = await eventually { await mock.sentCalls.count == 1 }
        XCTAssertTrue(matched)
        let sent = await mock.sentCalls[0]
        XCTAssertEqual(sent.agents, [AgentSpec(kind: "pi"), AgentSpec(kind: "dsh")])

        await mock.yield(makeEvent("delta") { $0.agent = "pi"; $0.content = "甲" })
        matched = await eventually { store.messages.first { $0.agentKind == "pi" }?.content == "甲" }
        XCTAssertTrue(matched)
        XCTAssertEqual(store.messages.first { $0.agentKind == "dsh" }?.content, "")

        await mock.yield(makeEvent("done") { $0.agent = "pi" })
        matched = await eventually { store.activeLaneAgents == ["dsh"] }
        XCTAssertTrue(matched)
        XCTAssertTrue(store.isStreaming, "还有栏没收尾，轮不应结束")

        await mock.yield(makeEvent("done") { $0.agent = "dsh" })
        matched = await eventually { !store.isStreaming }
        XCTAssertTrue(matched)
        XCTAssertTrue(store.activeLaneAgents.isEmpty)
    }

    @MainActor
    func testSendInjectsBizHintAnchorAndKeepsBubbleClean() async {
        let mock = MockCopilotAPI(
            sessions: [AgentSession(sessionId: "s1")],
            history: [:],
            pendingApprovals: [],
            pendingQuestions: []
        )
        let store = CopilotStore(api: mock)
        await store.selectSession("s1")
        store.currentScope = SessionScope(kind: .contract, refId: 8, title: "示例")
        store.currentScopeTitle = "示例"
        store.send(text: "问")

        XCTAssertEqual(store.messages[0].content, "问")
        XCTAssertEqual(store.messages[0].bizHint, BizHint(kind: "contract", title: "示例", refId: 8))

        var matched = await eventually { await mock.sentCalls.count == 1 }
        XCTAssertTrue(matched)
        let sent = await mock.sentCalls[0]
        XCTAssertEqual(sent.message, "[当前业务：本委托“示例” contract_id=8]\n问")
        XCTAssertEqual(store.messages[0].content, "问")
    }

    @MainActor
    func testSendInjectsPendingQuoteBlockAndRestoresBubbleQuote() async {
        let mock = MockCopilotAPI(
            sessions: [AgentSession(sessionId: "s1")],
            history: [:],
            pendingApprovals: [],
            pendingQuestions: []
        )
        let store = CopilotStore(api: mock)
        await store.selectSession("s1")
        store.setPendingQuote(SelectionQuote(
            kind: "contract", ownerId: 8, subpath: "a.docx", name: "a.docx", text: "条款"
        ))
        store.send(text: "问")

        var matched = await eventually { await mock.sentCalls.count == 1 }
        XCTAssertTrue(matched)
        let sent = await mock.sentCalls[0]
        XCTAssertTrue(sent.message.hasPrefix("[已引用选段：\"条款\" (contract_id=8, subpath=\"a.docx\")]\n"))
        XCTAssertTrue(sent.message.hasSuffix("\n问"))

        matched = await eventually { store.pendingQuote == nil }
        XCTAssertTrue(matched, "出站成功后清待发引用")
        XCTAssertEqual(store.messages[0].content, "问")
        XCTAssertEqual(store.messages[0].quote, SelectionQuote(
            kind: "contract", ownerId: 8, subpath: "a.docx", name: "a.docx", text: "条款"
        ))
    }

    @MainActor
    func testSendInjectsPendingMentionsDedupedAndRestoresRefs() async {
        let mock = MockCopilotAPI(
            sessions: [AgentSession(sessionId: "s1")],
            history: [:],
            pendingApprovals: [],
            pendingQuestions: []
        )
        let store = CopilotStore(api: mock)
        await store.selectSession("s1")
        let mention = MentionCandidate(
            kind: "document", label: "证据.docx", subpath: "一审/证据.docx",
            ownerKind: "contract", ownerId: 8
        )
        store.addMention(mention)
        store.addMention(mention)
        XCTAssertEqual(store.pendingMentions.count, 1, "同 (kind, refId, label, subpath) 去重")
        store.send(text: "问")

        var matched = await eventually { await mock.sentCalls.count == 1 }
        XCTAssertTrue(matched)
        let sent = await mock.sentCalls[0]
        XCTAssertTrue(sent.message.contains("[已引用文件：证据.docx (contract_id=8, subpath=\"一审/证据.docx\")]"))

        matched = await eventually { store.pendingMentions.isEmpty }
        XCTAssertTrue(matched, "出站成功后清待发 @ 引用")
        XCTAssertEqual(store.messages[0].content, "问")
        XCTAssertEqual(store.messages[0].refs, [SentRefMeta(
            kind: "contract", ownerId: 8, subpath: "一审/证据.docx", name: "证据.docx"
        )])

        store.addMention(MentionCandidate(kind: "case", label: "示例案件", subpath: ".", ownerKind: "case", ownerId: 3))
        store.removeMention(at: 0)
        XCTAssertTrue(store.pendingMentions.isEmpty)
        store.addMention(mention)
        store.clearMentions()
        XCTAssertTrue(store.pendingMentions.isEmpty)
    }

    @MainActor
    func testUiActionFrameSubmitsReceiptAndShowsBanner() async {
        let mock = MockCopilotAPI(
            sessions: [AgentSession(sessionId: "s1")],
            history: [:],
            pendingApprovals: [],
            pendingQuestions: []
        )
        let store = CopilotStore(api: mock)
        await store.selectSession("s1")
        store.send(text: "问")
        var matched = await eventually { await mock.sentCalls.count == 1 }
        XCTAssertTrue(matched)

        await mock.yield(makeEvent("ui_action") { $0.action = "ui_copilot_open"; $0.callId = "c1" })
        matched = await eventually { await mock.uiActionResultCalls.count == 1 }
        XCTAssertTrue(matched)
        let calls = await mock.uiActionResultCalls
        XCTAssertEqual(calls[0], MockCopilotAPI.UiActionResultCall(callId: "c1", outcome: "ok", code: ""))
        XCTAssertEqual(store.uiActionBanner?.action, "ui_copilot_open")

        await mock.finishStream()
        matched = await eventually { !store.isStreaming }
        XCTAssertTrue(matched)
    }

    @MainActor
    func testUiSnapshotRequestFrameSubmitsSnapshot() async {
        let mock = MockCopilotAPI(
            sessions: [AgentSession(sessionId: "s1")],
            history: [:],
            pendingApprovals: [],
            pendingQuestions: []
        )
        let store = CopilotStore(api: mock)
        await store.selectSession("s1")
        store.send(text: "问")
        var matched = await eventually { await mock.sentCalls.count == 1 }
        XCTAssertTrue(matched)

        await mock.yield(makeEvent("ui_snapshot_request") { $0.requestId = "r1" })
        matched = await eventually { await mock.uiSnapshotCalls == ["r1"] }
        XCTAssertTrue(matched)

        await mock.finishStream()
        matched = await eventually { !store.isStreaming }
        XCTAssertTrue(matched)
    }
}
