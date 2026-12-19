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

    // MARK: - CopilotAPI

    func listSessions(limit: Int, origin: String?, caseId: Int?, contractId: Int?) async throws -> [AgentSession] {
        sessions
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
        history[sessionId] ?? []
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

    // MARK: - Test controls

    func yield(_ event: AgentStreamEvent, id: Int? = nil) {
        continuation?.yield(SSEFrame(id: id, event: event))
    }

    func finishStream() {
        continuation?.finish()
        continuation = nil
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
}
