import XCTest
@testable import FachuanKit

/// 测试精确控制一次 await 的返回顺序（即使调用者已经取消）。
actor RequestGate {
    private var waiting: CheckedContinuation<Void, Never>?
    var suspended: Bool { waiting != nil }

    func wait() async {
        await withCheckedContinuation { waiting = $0 }
    }

    func release() {
        waiting?.resume()
        waiting = nil
    }
}

actor MockCopilotAPI: CopilotAPI {
    enum Pause { case create, history, search, folder, upload, task, queue, abort, replay }
    var trace: [String] = []
    var historyCalls: [String] = []
    var replayCalls: [Int] = []
    var pendingCalls = 0
    var loseCreateResponse = false
    var createResponse: AgentSession?
    var uploadFailureNumber: Int?
    var abortError: FachuanAPIError?
    func loseNextCreation() { loseCreateResponse = true }
    func setCreateResponse(_ session: AgentSession) { createResponse = session }
    func failUpload(number: Int) { uploadFailureNumber = number }
    func setAbortError(_ error: FachuanAPIError) { abortError = error }
    func setReplay(_ events: [AgentStreamEvent]) { replayReturn = events }
    private var gates: [Pause: RequestGate] = [:]
    func pauseNext(_ request: Pause) -> RequestGate {
        let gate = RequestGate()
        gates[request] = gate
        return gate
    }

    func setHistory(_ rows: [AgentHistoryMessage], for session: String) { history[session] = rows }
    func setSteerResult(_ result: SteerReceipt) { steerResult = result }
    func setSessions(_ rows: [AgentSession]) { sessions = rows }
    func setUploadReceipt(_ value: AttachmentReceipt) { uploadReceipt = value }
    private var historyError: FachuanAPIError?
    func setHistoryError(_ error: FachuanAPIError?) { historyError = error }
    private var queueError: FachuanAPIError?
    func setQueueError(_ error: FachuanAPIError?) { queueError = error }
    var deleteError: FachuanAPIError?
    func setDeleteError(_ error: FachuanAPIError?) { deleteError = error }
    var uploadError: FachuanAPIError?
    func setUploadError(_ error: FachuanAPIError?) { uploadError = error }
    var taskError: FachuanAPIError?
    func setTaskError(_ error: FachuanAPIError?) { taskError = error }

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
    var wechatIntakeReturn = WeChatIntakeRecordsPage()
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

    /// 每个会话独立的流句柄：并发会话问答（RunRegistry 多槽）需要同时存在多条活流。
    private var continuations: [String: AsyncThrowingStream<SSEFrame, Error>.Continuation] = [:]
    private var latestStreamSession: String?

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

    func setWeChatIntake(_ value: WeChatIntakeRecordsPage) {
        wechatIntakeReturn = value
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
        trace.append("create")
        createdAgentKinds.append(agentKind)
        createdScopes.append(scope)
        await gates.removeValue(forKey: .create)?.wait()
        if let createResponse { return createResponse }
        let session = AgentSession(
            sessionId: "created-\(sessions.count + 1)",
            title: title,
            agentKind: agentKind ?? "pi",
            origin: scope.origin,
            caseId: scope.kind == .caseGroup ? scope.refId : nil,
            contractId: scope.kind == .contract ? scope.refId : nil
        )
        sessions.append(session)
        if loseCreateResponse {
            loseCreateResponse = false
            throw FachuanAPIError.network("创建响应丢失")
        }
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
        if let deleteError { throw deleteError }
        let before = sessions.count
        sessions.removeAll { $0.sessionId == sessionId }
        return before - sessions.count
    }

    func fetchHistory(sessionId: String, limit: Int, beforeId: Int?) async throws -> [AgentHistoryMessage] {
        historyCalls.append(sessionId)
        if beforeId != nil, let rows = historyBefore[sessionId] {
            return rows
        }
        let rows = history[sessionId] ?? []
        await gates.removeValue(forKey: .history)?.wait()
        if let historyError { throw historyError }
        return rows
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
        await gates.removeValue(forKey: .queue)?.wait()
        if let queueError { throw queueError }
        return steerResult
    }

    func followUp(sessionId: String, message: String) async throws -> SteerReceipt {
        followUpCalls.append(SteerCall(sessionId: sessionId, message: message))
        await gates.removeValue(forKey: .queue)?.wait()
        if let queueError { throw queueError }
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
        replayCalls.append(lastEventId)
        let events = replayReturn
        await gates.removeValue(forKey: .replay)?.wait()
        return events
    }

    func regenerate(
        sessionId: String,
        fromMessageId: Int,
        mode: RegenerateMode,
        agent: String?
    ) async throws -> AsyncThrowingStream<SSEFrame, Error> {
        regenerated.append((sessionId, fromMessageId, mode, agent))
        let (stream, continuation) = AsyncThrowingStream<SSEFrame, Error>.makeStream()
        self.continuations[sessionId] = continuation
        self.latestStreamSession = sessionId
        return stream
    }

    func sendMessage(
        sessionId: String,
        message: String,
        agents: [AgentSpec],
        idempotencyKey: String
    ) async throws -> AsyncThrowingStream<SSEFrame, Error> {
        if let sendError { throw sendError }
        trace.append("send:\(sessionId)")
        sentCalls.append(SentCall(
            sessionId: sessionId,
            message: message,
            agents: agents,
            idempotencyKey: idempotencyKey
        ))
        let (stream, continuation) = AsyncThrowingStream<SSEFrame, Error>.makeStream()
        self.continuations[sessionId] = continuation
        self.latestStreamSession = sessionId
        return stream
    }

    func abort(sessionId: String) async throws -> AbortReceipt {
        abortCalls.append(sessionId)
        await gates.removeValue(forKey: .abort)?.wait()
        if let abortError { throw abortError }
        return AbortReceipt(success: true, disposition: "aborted")
    }

    func decideApproval(approvalId: String, approved: Bool, reason: String) async throws -> ApprovalDecideResult {
        approvalCalls.append(ApprovalCall(approvalId: approvalId, approved: approved, reason: reason))
        return approvalResult
    }

    func pendingApprovals() async throws -> [PendingApproval] {
        pendingCalls += 1
        return pendingApprovalRows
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
        trace.append("upload:\(sessionId):\(filename)")
        uploadCalls.append(UploadCall(sessionId: sessionId, filename: filename, mime: mime, data: data))
        let number = uploadCalls.count
        await gates.removeValue(forKey: .upload)?.wait()
        if let uploadError { throw uploadError }
        if let uploadFailureNumber {
            if number == uploadFailureNumber { throw FachuanAPIError.network("第 \(number) 个文件失败") }
            return AttachmentReceipt(attachmentId: "receipt-\(number)", filename: filename, size: data.count, mime: mime)
        }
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

    func yield(_ event: AgentStreamEvent, id: Int? = nil, session: String? = nil) {
        let target = session ?? latestStreamSession
        guard let target else { return }
        continuations[target]?.yield(SSEFrame(id: id, event: event))
    }

    func finishStream(throwing error: FachuanAPIError? = nil, session: String? = nil) {
        let target = session ?? latestStreamSession
        guard let target else { return }
        continuations.removeValue(forKey: target)?.finish(throwing: error)
        if latestStreamSession == target {
            latestStreamSession = continuations.keys.sorted().last
        }
    }

    // MARK: - 域补充方法

    func fetchBackground(sessionId: String) async throws -> BackgroundOut {
        backgroundReturn
    }

    func submitTask(message: String, title: String, scope: SessionScope) async throws -> AgentTaskReceipt {
        submitTaskCalls.append(SubmitTaskCall(message: message, title: title, scope: scope))
        await gates.removeValue(forKey: .task)?.wait()
        if let taskError { throw taskError }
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

    func fetchWeChatIntakeRecords(limit: Int, status: String?) async throws -> WeChatIntakeRecordsPage {
        wechatIntakeReturn
    }

    func fetchFolderEntries(scope: SessionScope, subpath: String) async throws -> FolderEntries {
        folderEntriesCalls.append(FolderEntriesCall(origin: scope.origin, refId: scope.refId, subpath: subpath))
        let result = folderEntriesBySubpath[subpath] ?? folderEntriesReturn
        await gates.removeValue(forKey: .folder)?.wait()
        return result
    }

    func globalSearch(query: String, limit: Int) async throws -> GlobalSearchResult {
        let result = searchReturn
        await gates.removeValue(forKey: .search)?.wait()
        return result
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

    private func caseAPI() -> MockCopilotAPI {
        MockCopilotAPI(sessions: [
            AgentSession(sessionId: "A", origin: "case", caseId: 1, contractId: 9, scopeName: "设备采购"),
            AgentSession(sessionId: "A2", origin: "case", caseId: 1, scopeName: "设备采购"),
            AgentSession(sessionId: "B", origin: "case", caseId: 2, scopeName: "仓库租赁"),
            AgentSession(sessionId: "C", origin: "contract", contractId: 1, scopeName: "委托"),
            AgentSession(sessionId: "T", origin: "task", caseId: 1, scopeName: "设备采购", taskState: "succeeded"),
            AgentSession(sessionId: "chat", origin: "chat"),
        ], history: [:], pendingApprovals: [], pendingQuestions: [], backends: [
            BackendOption(kind: "pi", label: "示例", description: "", available: true, reason: "",
                          capabilities: BackendCapabilities(steer: true))
        ])
    }

    private var caseFile: MentionCandidate {
        MentionCandidate(kind: "document", label: "A.pdf", subpath: "目录/A.pdf", ownerKind: "case", ownerId: 1)
    }

    private var caseQuote: SelectionQuote {
        SelectionQuote(kind: "case", ownerId: 1, subpath: "目录/A.pdf", name: "A.pdf", text: "仅签收")
    }

    @MainActor
    func testR01SwitchIsolatesMaterialsAndRestoresOriginalDraft() async throws {
        let mock = caseAPI()
        let store = CopilotStore(api: mock)
        await store.loadSessions()
        await store.selectSession("A")
        store.addMention(caseFile)
        store.setPendingQuote(caseQuote)
        store.setDraftText("甲案初稿", for: store.draftOwner)
        store.setBackgroundMode(true, for: store.draftOwner)
        store.addAttachments([fileA], for: store.draftOwner)
        let original = store.draft
        await store.selectSession("B")
        XCTAssertTrue(store.draft.isEmpty)
        XCTAssertEqual(store.draft.sendMode, .message)
        store.setDraftText("只问乙案", for: store.draftOwner)
        store.submit(store.intent())
        let sent = await eventually { await mock.sentCalls.count == 1 }
        XCTAssertTrue(sent)
        let calls = await mock.sentCalls
        XCTAssertEqual(calls.first?.sessionId, "B")
        XCTAssertEqual(calls.first?.message, "[当前业务：本案“仓库租赁” case_id=2]\n只问乙案")
        let uploads = await mock.uploadCalls
        XCTAssertTrue(uploads.isEmpty)
        await mock.yield(makeEvent("done") { $0.messageId = 42 })
        await mock.finishStream()
        let finished = await eventually { !store.isStreaming }
        XCTAssertTrue(finished)
        await store.selectSession("A2")
        XCTAssertTrue(store.draft.isEmpty)
        XCTAssertEqual(store.draft.sendMode, .message)
        await store.selectSession("A")
        XCTAssertEqual(store.draft, original)
        XCTAssertEqual(store.pendingMentions, [caseFile])
        XCTAssertEqual(store.pendingQuote, caseQuote)
    }

    private var fileA: OutgoingAttachment {
        OutgoingAttachment(filename: "材料.pdf", mime: "application/pdf", data: Data("仅甲案附件正文".utf8))
    }

    @MainActor
    func testR03StaleHistoryAndSearchCannotWinAfterRoundTrip() async {
        let mock = caseAPI()
        let store = CopilotStore(api: mock)
        await store.loadSessions()
        await mock.setHistory([AgentHistoryMessage(messageId: 1, role: "user", content: "旧")], for: "A")
        let history = await mock.pauseNext(.history)
        let first = Task { await store.selectSession("A") }
        let paused = await eventually { await history.suspended }
        XCTAssertTrue(paused)
        await mock.setSearch(GlobalSearchResult(cases: [SearchResultItem(id: 1, title: "旧")]))
        let search = await mock.pauseNext(.search)
        let query = Task { await store.globalSearchCandidates(query: "旧") }
        let queried = await eventually { await search.suspended }
        XCTAssertTrue(queried)
        await store.selectSession("B")
        await mock.setHistory([AgentHistoryMessage(messageId: 2, role: "user", content: "新")], for: "A")
        await store.selectSession("A")
        await mock.setSearch(GlobalSearchResult(cases: [SearchResultItem(id: 1, title: "新")]))
        let fresh = await store.globalSearchCandidates(query: "新")
        XCTAssertEqual(fresh.first?.label, "新")
        await history.release()
        await search.release()
        await first.value
        let stale = await query.value
        XCTAssertTrue(stale.isEmpty)
        XCTAssertEqual(store.messages.map(\.content), ["新"])
    }

    @MainActor
    func testR07BackgroundRefusesMaterialsWithoutCreatingTask() async {
        let mock = caseAPI()
        let store = CopilotStore(api: mock)
        await store.loadSessions()
        await store.selectSession("A")
        store.addMention(caseFile)
        store.setPendingQuote(caseQuote)
        await store.submitTask(text: "审查")
        let calls = await mock.submitTaskCalls
        XCTAssertTrue(calls.isEmpty)
        XCTAssertEqual(store.currentSessionId, "A")
        XCTAssertEqual(store.pendingMentions, [caseFile])
        XCTAssertEqual(store.pendingQuote, caseQuote)
        XCTAssertTrue(store.errorMessage?.contains("普通发送") == true)
    }

    @MainActor
    func testR01PreviewIsTheActualWireMessageAndHistoryUsesTheSameParser() async throws {
        let mock = caseAPI()
        let store = CopilotStore(api: mock)
        await store.selectSession("A")
        store.selectedModel = "示例模型"
        store.selectedThinkingLevel = "high"
        let owner = store.draftOwner, file = fileA
        store.setDraftText("  哪一页？  ", for: owner)
        store.setPendingQuote(caseQuote, for: owner)
        XCTAssertTrue(store.pickMention(caseFile, for: owner))
        XCTAssertTrue(store.pickMention(MentionCandidate(kind: "folder", label: "凭证", subpath: "凭证",
                                                         ownerKind: "case", ownerId: 1), for: owner))
        store.addAttachments([file], for: owner)
        let snapshot = try XCTUnwrap(store.preview(store.intent()))
        let gate = await mock.pauseNext(.upload)
        let streaming = try XCTUnwrap(store.confirm(snapshot))
        XCTAssertNil(store.confirm(snapshot))
        let uploading = await eventually { await gate.suspended }
        XCTAssertTrue(uploading)
        store.setDraftText("下一稿", for: store.draftOwner)
        store.selectedModel = "下一轮模型"
        store.addAttachments([fileA], for: owner)
        await gate.release()
        let submitted = await eventually { await mock.sentCalls.count == 1 }
        XCTAssertTrue(submitted)
        let calls = await mock.sentCalls, uploads = await mock.uploadCalls
        let sent = try XCTUnwrap(calls.first)
        XCTAssertEqual(uploads, [.init(sessionId: "A", filename: file.filename, mime: file.mime, data: file.data)])
        XCTAssertEqual(sent.sessionId, "A")
        XCTAssertEqual(sent.agents, [AgentSpec(kind: "pi", model: "示例模型", thinkingLevel: "high")])
        XCTAssertNotNil(UUID(uuidString: sent.idempotencyKey))
        XCTAssertEqual(sent.idempotencyKey, snapshot.idempotencyKey)
        XCTAssertEqual(sent.message, """
        [已引用选段："仅签收" (case_id=1, subpath="目录/A.pdf")]
        [当前业务：本案“设备采购” case_id=1]
        哪一页？

        [已引用文件：A.pdf (case_id=1, subpath="目录/A.pdf")]
        [已引用目录：凭证 (case_id=1, subpath="凭证")]
        [已上传附件：材料.pdf (attachment_id=att-1)]
        """)
        let history = Transcript.historyToMessages([.init(messageId: 10, role: "user", content: sent.message)])
        for bubble in [try XCTUnwrap(history.first), try XCTUnwrap(store.messages.first)] {
            XCTAssertEqual(bubble.content, "哪一页？")
            XCTAssertEqual(bubble.quote, caseQuote)
            XCTAssertEqual(bubble.refs.map(\.subpath), ["目录/A.pdf", "凭证"])
            XCTAssertEqual(bubble.refs.map(\.isFolder), [false, true])
            XCTAssertEqual(bubble.bizHint, BizHint(kind: "case", title: "设备采购", refId: 1))
            XCTAssertEqual(bubble.attachmentNames, [file.filename])
        }
        await mock.yield(makeEvent("done") { $0.sessionId = "A"; $0.messageId = 11; $0.finishReason = "ok" })
        await mock.finishStream()
        await streaming.value
        XCTAssertEqual(store.draft.text, "下一稿")
        XCTAssertFalse(store.draft.hasMaterials)
        XCTAssertTrue(store.recoverableSends.isEmpty)
    }

    @MainActor
    func testR01ReferenceReceiptAndClippedQuoteMatchPreviewAndHistory() async throws {
        let store = CopilotStore(api: caseAPI())
        await store.selectSession("A")
        let file = fileA
        var quote = caseQuote
        let expected = "甲 ”乙”" + String(repeating: "文", count: 394)
        quote.text = "甲\r\n  \"乙\"" + String(repeating: "文", count: 394) + "🙂不应出现"
        store.setPendingQuote(quote)
        store.setDraftText("核对", for: store.draftOwner)
        store.addAttachments([file], for: store.draftOwner)
        let preview = try XCTUnwrap(store.preview(store.intent()))
        XCTAssertEqual(Transcript.outgoingQuoteText(try XCTUnwrap(preview.draft.quote)), expected + "……")
        let receipt = AttachmentReceipt(attachmentId: "ref_X-1", filename: file.filename, size: file.data.count,
                                        mime: file.mime, refOwnerKind: "case", refContractId: 1, refSubpath: "目录/材料.pdf")
        let wire = try OutgoingBuilder.message(preview, receipts: [file.id: receipt])
        XCTAssertTrue(wire.contains("attachment_id=ref_X-1, case_id=1"))
        let bubble = try XCTUnwrap(Transcript.historyToMessages([.init(messageId: 1, role: "user", content: wire)]).first)
        XCTAssertEqual(bubble.quote?.text, expected + "……")
        XCTAssertEqual(bubble.content, "核对")
        XCTAssertEqual(bubble.refs.map(\.subpath), ["目录/材料.pdf"])
        XCTAssertTrue(bubble.attachmentNames.isEmpty)
    }

    @MainActor
    func testR01ExplicitForeignSelectionAndAccidentalResidueAreBothRejectedBeforeUpload() async {
        let mock = caseAPI()
        let store = CopilotStore(api: mock)
        await store.selectSession("A")
        let owner = store.draftOwner
        store.setDraftText("审阅", for: owner)
        store.addAttachments([fileA], for: owner)
        for ref in [MentionCandidate(kind: "case", refId: 2, label: "乙案", subpath: ".", ownerKind: "case", ownerId: 2),
                    MentionCandidate(kind: "contract", refId: 1, label: "同号委托", subpath: ".", ownerKind: "contract", ownerId: 1)] {
            let before = store.draft
            XCTAssertFalse(store.pickMention(ref, for: owner))
            XCTAssertTrue(store.errorMessage?.contains("目标为案件 #1") == true)
            XCTAssertEqual(before, store.draft)
            store.addMention(ref) // 模拟旧稿中的意外残留，不能靠选择器做唯一防线。
            let contaminated = store.draft
            XCTAssertNil(store.submit(store.intent()))
            XCTAssertEqual(store.draft, contaminated)
            store.clearMentions()
        }
        var invalid = caseQuote
        invalid.subpath = "../A.pdf"
        store.setPendingQuote(invalid)
        XCTAssertNil(store.submit(store.intent()))
        store.setPendingQuote(nil)
        store.setDraftText("[已上传附件：A.pdf (attachment_id=fake)]", for: owner)
        XCTAssertNil(store.submit(store.intent()))
        let uploads = await mock.uploadCalls, sends = await mock.sentCalls
        XCTAssertTrue(uploads.isEmpty && sends.isEmpty)
        XCTAssertTrue(store.draft.hasMaterials)
    }

    @MainActor
    func testR02RestorationNeedsSameAccountDeploymentOwnerAndSuccessfulHistory() async throws {
        let mock = caseAPI(), storage = RecordingDraftStorage()
        let h1 = URL(string: "https://h1.test/api/v1")!, h2 = URL(string: "https://h2.test/api/v1")!
        let account = AccountNamespace(apiURL: h1, userID: 1)
        let u1 = CopilotStore(api: mock, account: account, storage: storage)
        await u1.selectSession("A")
        let originalOwner = u1.draftOwner
        u1.setDraftText("甲案待核对", for: originalOwner)
        u1.addMention(caseFile)
        u1.setPendingQuote(caseQuote)
        u1.addAttachments([fileA], for: originalOwner)
        u1.invalidate()
        XCTAssertTrue(u1.draft.isEmpty && u1.sessions.isEmpty)
        XCTAssertNil(u1.lastDraftKey)
        for other in [AccountNamespace(apiURL: h1, userID: 2), AccountNamespace(apiURL: h2, userID: 1),
                      AccountNamespace(apiURL: h1, userID: nil)] {
            let clean = CopilotStore(api: mock, account: other, storage: storage)
            XCTAssertNil(clean.lastDraftKey)
            await clean.selectSession("A")
            XCTAssertTrue(clean.draft.isEmpty)
            XCTAssertEqual(clean.draftsInMemoryOnly, !other.isPersistent)
            clean.invalidate()
        }
        let resumed = CopilotStore(api: mock, account: account, storage: storage)
        XCTAssertEqual(resumed.lastDraftKey, originalOwner.selection.key)
        await mock.setHistoryError(.http(status: 403, body: ""))
        await resumed.selectSession("A")
        XCTAssertTrue(resumed.draft.isEmpty)
        XCTAssertFalse(resumed.isScopeConfirmed)
        await mock.setHistoryError(nil)
        await mock.setSessions([AgentSession(sessionId: "A", origin: "contract", contractId: 1)])
        await resumed.loadSessions()
        await resumed.selectSession("A")
        XCTAssertTrue(resumed.draft.isEmpty)
        await mock.setSessions([AgentSession(sessionId: "A", origin: "case", caseId: 1, scopeName: "甲案改名")])
        await resumed.loadSessions()
        await resumed.selectSession("A")
        XCTAssertNotEqual(resumed.draftOwner, originalOwner)
        resumed.setDraftText("迟到", for: originalOwner)
        XCTAssertEqual(resumed.draft.text, "甲案待核对")
        XCTAssertEqual(resumed.pendingMentions, [caseFile])
        XCTAssertEqual(resumed.pendingQuote, caseQuote)
        XCTAssertTrue(try XCTUnwrap(resumed.draft.attachments.first).needsReselection)
        XCTAssertNil(resumed.submit(resumed.intent()))
        XCTAssertTrue(resumed.errorMessage?.contains("需重新选择") == true)
        let uploads = await mock.uploadCalls, messages = await mock.sentCalls
        XCTAssertTrue(uploads.isEmpty && messages.isEmpty)
    }

    @MainActor
    func testR02EachNewDraftHasOwnIDAndRevokedScopeIsNotOfferedOnRelaunch() async {
        let storage = RecordingDraftStorage(), mock = caseAPI()
        let account = AccountNamespace(apiURL: URL(string: "https://h1.test/api/v1")!, userID: 1)
        let store = CopilotStore(api: mock, account: account, storage: storage)
        let a = SessionScope(kind: .caseGroup, refId: 1, title: "设备采购")
        let option = ScopeOption(id: "case:1", kind: "case", name: "设备采购")
        store.scopeOptions = [option]
        store.startDraft(scope: a)
        store.setDraftText("第一份", for: store.draftOwner)
        let first = store.draft
        store.startDraft(scope: a)
        XCTAssertNotEqual(store.draft.key, first.key)
        store.setDraftText("第二份", for: store.draftOwner)
        let second = store.draft
        store.selectLocalDraft(first.key)
        XCTAssertEqual(store.draft, first)
        store.invalidate()
        let restored = CopilotStore(api: mock, account: account, storage: storage)
        XCTAssertTrue(restored.otherLocalDrafts.isEmpty)
        restored.selectLocalDraft(first.key)
        XCTAssertTrue(restored.draft.isEmpty)
        restored.scopeOptions = [option]
        XCTAssertEqual(restored.otherLocalDrafts.count, 2)
        restored.selectLocalDraft(second.key)
        XCTAssertEqual(restored.draft, second)
    }

    @MainActor
    func testR03SessionOwnerMustStillMatchWhenHistoryArrivesAndOnRefresh() async throws {
        let mock = caseAPI()
        let store = CopilotStore(api: mock)
        await store.selectSession("A")
        store.setDraftText("仅案件 1 可见", for: store.draftOwner)
        store.addMention(caseFile)
        let original = store.draft
        await store.selectSession("B")
        await mock.setHistory([.init(messageId: 1, role: "user", content: "归属变更前")], for: "A")
        let gate = await mock.pauseNext(.history)
        let pending = try XCTUnwrap(store.beginSelection("A"))
        let suspended = await eventually { await gate.suspended }
        XCTAssertTrue(suspended)
        await mock.setSessions([.init(sessionId: "A", origin: "contract", contractId: 1)])
        await store.loadSessions()
        await gate.release()
        await pending.value
        XCTAssertFalse(store.isScopeConfirmed)
        XCTAssertFalse(store.isLoadingHistory)
        XCTAssertTrue(store.draft.isEmpty && store.messages.isEmpty)
        XCTAssertNil(store.submit(store.intent()))

        await mock.setSessions([.init(sessionId: "A", origin: "case", caseId: 1, scopeName: "改名后")])
        await store.loadSessions()
        await store.selectSession("A")
        XCTAssertEqual(store.draft, original)
        let owner = store.draftOwner
        await mock.setSessions([])
        await store.loadSessions()
        store.setDraftText("过时输入", for: owner)
        XCTAssertFalse(store.isScopeConfirmed)
        XCTAssertTrue(store.draft.isEmpty && store.messages.isEmpty)
        XCTAssertNil(store.currentScope)
        let sends = await mock.sentCalls
        XCTAssertTrue(sends.isEmpty)
    }

    @MainActor
    func testR03DelayedFolderUploadAndPickerCannotReviveRemovedFileAfterRoundTrip() async throws {
        let mock = caseAPI()
        let store = CopilotStore(api: mock)
        await store.selectSession("A")
        let a = store.selectedScope, owner = store.draftOwner, file = fileA
        let stale = FolderFileEntry(name: "同名.pdf", subpath: "旧/同名.pdf")
        let fresh = FolderFileEntry(name: "同名.pdf", subpath: "新/同名.pdf")
        await mock.setFolderEntries(FolderEntries(browsable: true, files: [stale]), bySubpath: [:])
        let folderGate = await mock.pauseNext(.folder)
        let delayed = Task { await store.loadScopeFolderRows(scope: a) }
        let reading = await eventually { await folderGate.suspended }
        XCTAssertTrue(reading)
        store.setDraftText("原稿", for: owner)
        store.addAttachments([file], for: owner)
        let uploadGate = await mock.pauseNext(.upload)
        let uploading = try XCTUnwrap(store.submit(store.intent()))
        let paused = await eventually { await uploadGate.suspended }
        XCTAssertTrue(paused)
        let loading = store.beginSelection("B")
        XCTAssertEqual(store.currentSessionId, "B")
        XCTAssertFalse(store.isScopeConfirmed)
        XCTAssertTrue(store.draft.isEmpty && store.messages.isEmpty)
        await loading?.value
        store.addAttachments([file], for: owner)
        XCTAssertTrue(store.draft.isEmpty)
        await store.selectSession("A")
        XCTAssertEqual(store.draft.text, "原稿")
        XCTAssertEqual(store.draft.attachments.map(\.id), [file.id])
        store.removeAttachment(id: file.id, for: store.draftOwner)
        store.addAttachments([file], for: owner)
        await mock.setFolderEntries(FolderEntries(browsable: true, files: [fresh]), bySubpath: [:])
        let current = await store.loadScopeFolderRows(scope: a)
        XCTAssertEqual(current, [fresh])
        await folderGate.release()
        await uploadGate.release()
        let oldRows = await delayed.value
        await uploading.value
        let cached = await store.loadScopeFolderRows(scope: a)
        XCTAssertTrue(oldRows.isEmpty)
        XCTAssertEqual(cached, [fresh])
        XCTAssertFalse(store.draft.hasMaterials)
        XCTAssertNil(store.errorMessage)
        let calls = await mock.sentCalls, uploads = await mock.uploadCalls, aborts = await mock.abortCalls
        XCTAssertEqual(uploads.map(\.sessionId), ["A"])
        XCTAssertTrue(calls.isEmpty && aborts.isEmpty)
    }

    @MainActor
    func testR03LatestIdenticalQueryWinsAndLogoutInvalidatesSuspendedRequests() async {
        let mock = caseAPI()
        let store = CopilotStore(api: mock)
        await store.selectSession("A")
        await mock.setSearch(GlobalSearchResult(cases: [.init(id: 1, title: "第一次")]))
        let gate = await mock.pauseNext(.search)
        let old = Task { await store.globalSearchCandidates(query: "同名") }
        let suspended = await eventually { await gate.suspended }
        XCTAssertTrue(suspended)
        await mock.setSearch(GlobalSearchResult(cases: [.init(id: 1, title: "第二次")]))
        let fresh = await store.globalSearchCandidates(query: "同名")
        await gate.release()
        let stale = await old.value
        XCTAssertEqual(fresh.map(\.label), ["第二次"])
        XCTAssertTrue(stale.isEmpty)
        let owner = store.draftOwner
        let exitGate = await mock.pauseNext(.search)
        let search = Task { await store.globalSearchCandidates(query: "退出前") }
        let requested = await eventually { await exitGate.suspended }
        XCTAssertTrue(requested)
        let history = await mock.pauseNext(.history)
        await mock.setHistory([.init(messageId: 1, role: "user", content: "历史正文")], for: "B")
        let load = store.beginSelection("B")
        let loading = await eventually { await history.suspended }
        XCTAssertTrue(loading)
        store.invalidate()
        await exitGate.release()
        await history.release()
        await load?.value
        let afterLogout = await search.value
        store.addAttachments([fileA], for: owner)
        XCTAssertTrue(afterLogout.isEmpty && store.draft.isEmpty && store.messages.isEmpty && store.sessions.isEmpty)
        XCTAssertFalse(store.isScopeConfirmed)
        XCTAssertNil(store.currentSessionId)
        XCTAssertNil(store.beginSelection("A"))
    }

    @MainActor
    func testR03OnlyConfirmedDeletionExpiresTheTargetAndNotOtherSessions() async {
        let mock = caseAPI()
        let all = await mock.sessions
        let store = CopilotStore(api: mock)
        await store.selectSession("A2")
        store.setDraftText("同案另一稿", for: store.draftOwner)
        await store.selectSession("A")
        let owner = store.draftOwner
        store.setDraftText("甲案文字", for: owner)
        store.addAttachments([fileA], for: owner)
        let saved = store.draft
        await mock.setDeleteError(.network("离线"))
        await store.deleteSession("A")
        XCTAssertEqual(store.draft, saved)
        await mock.setDeleteError(nil)
        await mock.setSessions(all.filter { $0.sessionId != "A" })
        await store.deleteSession("A") // deleted == 0 仍然不确定
        XCTAssertEqual(store.draft, saved)
        await mock.setSessions(all)
        await store.deleteSession("A")
        XCTAssertNil(store.currentSessionId)
        XCTAssertTrue(store.draft.isEmpty)
        XCTAssertFalse(store.sessions.contains { $0.sessionId == "A" })
        await mock.setSessions(all)
        await store.selectSession("A") // 即便服务端复用了 ID，也不能拿回已删除的稿。
        store.addAttachments([fileA], for: owner)
        XCTAssertTrue(store.draft.isEmpty)
        await store.selectSession("A2")
        XCTAssertEqual(store.draft.text, "同案另一稿")
    }

    @MainActor
    func testR03LateCreationDoesNotTakeOverAnotherSelectionOrItsMaterials() async {
        let mock = caseAPI()
        let store = CopilotStore(api: mock)
        await store.loadSessions()
        store.setDraftText("新稿", for: store.draftOwner)
        let local = store.draft
        let gate = await mock.pauseNext(.create)
        let pending = Task { await store.newSession() }
        let creating = await eventually { await gate.suspended }
        XCTAssertTrue(creating)
        await store.selectSession("B")
        store.addAttachments([fileA], for: store.draftOwner)
        let current = store.draft
        await gate.release()
        await pending.value
        XCTAssertEqual(store.draft, current)
        XCTAssertEqual(store.currentSessionId, "B")
        XCTAssertEqual(store.otherLocalDrafts, [local])
        let sends = await mock.sentCalls, uploads = await mock.uploadCalls
        XCTAssertTrue(sends.isEmpty && uploads.isEmpty)
    }

    @MainActor
    func testR07RefuseEachMaterialTypeAloneOrCombinedForEveryTextOnlyRoute() async throws {
        for mode in [SendMode.background, .steer, .followUp] {
            let mock = caseAPI()
            let store = CopilotStore(api: mock)
            await store.loadBackends()
            await store.selectSession("A")
            if mode != .background {
                store.send(text: "正在运行")
                let running = await eventually { await mock.sentCalls.count == 1 }
                XCTAssertTrue(running && store.canSteer)
            }
            let owner = store.draftOwner, file = fileA
            store.setDraftText("请核对材料", for: owner)
            store.setBackgroundMode(mode == .background, for: owner)
            for material in ["附件", "引用", "选段", "全部"] {
                if material == "附件" || material == "全部" { store.addAttachments([file], for: owner) }
                if material == "引用" || material == "全部" { store.addMention(caseFile) }
                if material == "选段" || material == "全部" { store.setPendingQuote(caseQuote) }
                let original = store.draft
                store.dismissError()
                XCTAssertNil(store.submit(store.intent(mode)), "\(mode) · \(material)")
                XCTAssertEqual(store.draft, original)
                XCTAssertTrue(store.errorMessage?.contains("普通发送") == true)
                store.removeAttachment(id: file.id, for: owner)
                store.clearMentions()
                store.setPendingQuote(nil)
            }
            let tasks = await mock.submitTaskCalls, steers = await mock.steerCalls, follow = await mock.followUpCalls
            let uploads = await mock.uploadCalls, messages = await mock.sentCalls
            XCTAssertTrue(tasks.isEmpty && steers.isEmpty && follow.isEmpty && uploads.isEmpty)
            XCTAssertEqual(messages.count, mode == .background ? 0 : 1)
            await mock.yield(makeEvent("done") { $0.messageId = 8 })
            await mock.finishStream()
        }
    }

    @MainActor
    func testR07OnlyPlainTextCreatesTaskAndTheBusinessOwnerComesFromTheSession() async {
        let mock = caseAPI()
        let store = CopilotStore(api: mock)
        await store.loadBackends()
        for session in ["A", "C", "T", "chat"] {
            await store.selectSession(session)
            store.setBackgroundMode(true, for: store.draftOwner)
            store.setDraftText("  请归纳  ", for: store.draftOwner)
            await store.submit(store.intent())?.value
            XCTAssertTrue(store.draft.isEmpty && store.recoverableSends.isEmpty)
        }
        let tasks = await mock.submitTaskCalls
        XCTAssertEqual(tasks.map(\.message), Array(repeating: "请归纳", count: 4))
        XCTAssertEqual(tasks.map(\.scope.kind), [.caseGroup, .contract, .caseGroup, .chat])
        XCTAssertEqual(tasks.map(\.scope.refId), [1, 1, 1, nil])
        let created = await mock.createdScopes, uploads = await mock.uploadCalls, sends = await mock.sentCalls
        XCTAssertTrue(created.isEmpty && uploads.isEmpty && sends.isEmpty)
        store.selectedModel = "仅前台可用"
        store.setDraftText("仅此模型", for: store.draftOwner)
        XCTAssertNil(store.submit(store.intent(.background)))
        XCTAssertEqual(store.draft.text, "仅此模型")
        await store.selectSession("unverified")
        XCTAssertFalse(store.isScopeConfirmed)
        XCTAssertNil(store.submit(store.intent(.background)))
        let final = await mock.submitTaskCalls
        XCTAssertEqual(tasks, final)
    }

    @MainActor
    func testR07AmbiguousOwnersArchivedSessionsAndUnconfirmedTaskReceiptsKeepDrafts() async {
        let mock = caseAPI()
        let store = CopilotStore(api: mock)
        await store.loadBackends()
        for session in [AgentSession(sessionId: "A"), .init(sessionId: "A", origin: "unknown", caseId: 1),
                        .init(sessionId: "A", origin: "chat", contractId: 1), .init(sessionId: "A", origin: "case")] {
            await mock.setSessions([session])
            await store.loadSessions()
            await store.selectSession("A")
            XCTAssertFalse(store.isScopeConfirmed)
            XCTAssertNil(store.submit(store.intent(.background)))
        }
        await mock.setSessions([.init(sessionId: "A", status: "archived", origin: "case", caseId: 1)])
        await store.loadSessions()
        await store.selectSession("A")
        store.setDraftText("先检查", for: store.draftOwner)
        XCTAssertNil(store.preview(store.intent()))
        XCTAssertNil(store.preview(store.intent(.background)))
        XCTAssertEqual(store.draft.text, "先检查")
        await mock.setSessions([.init(sessionId: "A", status: "active", origin: "case", caseId: 1)])
        await store.loadSessions()
        await mock.setSubmitTaskReturn(.init(sessionId: "T", taskId: "test", taskState: "unknown"))
        await store.submit(store.intent(.background))?.value
        XCTAssertEqual(store.draft.text, "先检查")
        XCTAssertTrue(store.errorMessage?.contains("未确认") == true)
        let messages = await mock.sentCalls, tasks = await mock.submitTaskCalls
        XCTAssertTrue(messages.isEmpty)
        XCTAssertEqual(tasks.count, 1)
    }

    @MainActor
    func testR07LateTaskDoesNotStealFocusAndFailureCanBeRecoveredBesideNewDraft() async throws {
        let mock = caseAPI()
        let store = CopilotStore(api: mock)
        await store.loadBackends()
        await store.selectSession("A")
        await mock.setSubmitTaskReturn(.init(sessionId: "T", taskId: "test", taskState: "queued"))
        let gate = await mock.pauseNext(.task)
        store.setDraftText("异步任务", for: store.draftOwner)
        store.setBackgroundMode(true, for: store.draftOwner)
        let intent = store.intent()
        let task = try XCTUnwrap(store.submit(intent))
        XCTAssertNil(store.submit(intent))
        let pending = await eventually { await gate.suspended }
        XCTAssertTrue(pending)
        await store.selectSession("B")
        store.setDraftText("乙案", for: store.draftOwner)
        let original = store.draft
        await gate.release()
        await task.value
        XCTAssertEqual(store.draft, original)
        XCTAssertEqual(store.currentSessionId, "B")
        await store.selectSession("A")
        await mock.setTaskError(.network("超时"))
        store.setBackgroundMode(true, for: store.draftOwner)
        store.setDraftText("待确认", for: store.draftOwner)
        let failed = try XCTUnwrap(store.submit(store.intent()))
        store.setDraftText("新内容", for: store.draftOwner)
        await failed.value
        XCTAssertEqual(store.draft.text, "新内容")
        let old = try XCTUnwrap(store.recoverableSends.first)
        XCTAssertEqual(old.text, "待确认")
        XCTAssertEqual(old.intent.mode, .background)
        store.restoreSend(old.id, for: store.draftOwner)
        XCTAssertEqual(store.draft.text, "新内容")
        store.setDraftText("", for: store.draftOwner)
        store.restoreSend(old.id, for: store.draftOwner)
        XCTAssertEqual(store.draft.text, "待确认")
        XCTAssertEqual(store.draft.sendMode, .background)
        let count = await mock.submitTaskCalls.count
        XCTAssertEqual(count, 2)
    }

    @MainActor
    func testR07QueueRequiresReceiptAndCannotTurnIntoANewQuestion() async throws {
        let mock = caseAPI()
        let store = CopilotStore(api: mock)
        await store.loadBackends()
        await store.selectSession("A")
        store.setDraftText("问题", for: store.draftOwner)
        let stream = try XCTUnwrap(store.submit(store.intent()))
        let running = await eventually { await mock.sentCalls.count == 1 }
        XCTAssertTrue(running)
        store.setDraftText("补充", for: store.draftOwner)
        for receipt in [SteerReceipt(success: false, disposition: "queued"), .init(success: true, disposition: "unknown")] {
            await mock.setSteerResult(receipt)
            await store.submit(store.intent(.steer))?.value
            XCTAssertEqual(store.draft.text, "补充")
            XCTAssertTrue(store.queuedSteers.isEmpty)
            XCTAssertNotNil(store.errorMessage)
        }
        await mock.setQueueError(.http(status: 409, body: ""))
        await store.submit(store.intent(.followUp))?.value
        XCTAssertTrue(store.errorMessage?.contains("未送达") == true)
        XCTAssertEqual(store.draft.text, "补充")
        await mock.setQueueError(nil)
        await mock.setSteerResult(.init(success: true, disposition: "queued"))
        let gate = await mock.pauseNext(.queue)
        let queue = try XCTUnwrap(store.submit(store.intent(.followUp)))
        let waiting = await eventually { await gate.suspended }
        XCTAssertTrue(waiting)
        XCTAssertTrue(store.isSteering && store.queuedSteers.isEmpty)
        store.setDraftText("下一句", for: store.draftOwner)
        await gate.release()
        await queue.value
        XCTAssertEqual(store.queuedSteers, ["补充"])
        let stale = store.intent(.steer)
        await mock.yield(makeEvent("done") { $0.messageId = 8 })
        await mock.finishStream()
        await stream.value
        XCTAssertNil(store.submit(stale))
        XCTAssertEqual(store.draft.text, "下一句")
        XCTAssertTrue(store.queuedSteers.isEmpty)
        let calls = await mock.sentCalls, steers = await mock.steerCalls, follow = await mock.followUpCalls
        XCTAssertEqual(calls.count, 1)
        XCTAssertEqual(steers.map(\.message), ["补充", "补充"])
        XCTAssertEqual(follow.map(\.message), ["补充", "补充"])
    }

    @MainActor
    func testR07QuickCardAndOldPreviewCannotSubmitUnreviewedMaterials() async throws {
        let mock = caseAPI()
        let store = CopilotStore(api: mock)
        // 空稿快捷首发见 R04；已有本地稿时卡片仍只能预填，不会创建或提交会话。
        store.setDraftText("已有内容", for: store.draftOwner)
        store.quickPrompt("新会话问题", for: store.draftOwner)
        XCTAssertEqual(store.draft.text, "已有内容\n新会话问题")
        XCTAssertNil(store.errorMessage)
        await store.selectSession("A")
        let owner = store.draftOwner
        store.addAttachments([fileA], for: owner)
        store.quickPrompt("卡片问题", for: owner)
        XCTAssertEqual(store.draft.text, "卡片问题")
        XCTAssertTrue(store.draft.hasMaterials)
        let beforeEdit = try XCTUnwrap(store.preview(store.intent()))
        store.setDraftText("确认后才能发", for: owner)
        XCTAssertNil(store.confirm(beforeEdit))
        let beforeModelChange = try XCTUnwrap(store.preview(store.intent()))
        store.selectedModel = "另一个模型"
        XCTAssertNil(store.confirm(beforeModelChange))
        await store.selectSession("B")
        store.quickPrompt("旧卡片", for: owner)
        XCTAssertTrue(store.draft.isEmpty)
        let sends = await mock.sentCalls, uploads = await mock.uploadCalls, created = await mock.createdScopes
        XCTAssertTrue(sends.isEmpty && uploads.isEmpty && created.isEmpty)
        store.quickPrompt("只问乙案", for: store.draftOwner)
        let sent = await eventually { await mock.sentCalls.count == 1 }
        XCTAssertTrue(sent)
        let calls = await mock.sentCalls
        XCTAssertEqual(calls.first?.message, "[当前业务：本案“仓库租赁” case_id=2]\n只问乙案")
        await mock.yield(makeEvent("done") { $0.messageId = 9 })
        await mock.finishStream()
    }

    @MainActor
    func testR07UploadFailureAndUnconfirmedStreamNeverDiscardTheDraft() async throws {
        let mock = caseAPI()
        let store = CopilotStore(api: mock)
        await store.selectSession("A")
        store.setDraftText("甲案", for: store.draftOwner)
        store.setPendingQuote(caseQuote)
        store.addMention(caseFile)
        let file = fileA
        store.addAttachments([file], for: store.draftOwner)
        await mock.setUploadError(.network("附件不可达"))
        await store.submit(store.intent())?.value
        XCTAssertEqual(store.draft.text, "甲案")
        XCTAssertEqual(store.draft.attachments, [DraftAttachment(file)])
        XCTAssertEqual(store.draft.quote, caseQuote)
        XCTAssertEqual(store.draft.mentions, [caseFile])
        XCTAssertTrue(store.messages.isEmpty)
        await mock.setUploadError(nil)
        await mock.setUploadReceipt(.init(attachmentId: "wrong", filename: file.filename, size: file.data.count,
                                         mime: file.mime, refOwnerKind: "case", refContractId: 2, refSubpath: "材料.pdf"))
        await store.submit(store.intent())?.value
        let before = await mock.sentCalls
        XCTAssertTrue(before.isEmpty)
        XCTAssertEqual(store.draft.attachments.first?.id, file.id)
        store.removeAttachment(id: file.id, for: store.draftOwner)
        let pending = try XCTUnwrap(store.submit(store.intent()))
        let sent = await eventually { await mock.sentCalls.count == 1 }
        XCTAssertTrue(sent)
        store.setDraftText("不应被覆盖", for: store.draftOwner)
        await mock.yield(makeEvent("done") { $0.messageId = 42; $0.sessionId = "B" })
        await mock.finishStream()
        await pending.value
        XCTAssertEqual(store.draft.text, "不应被覆盖")
        XCTAssertEqual(store.recoverableSends.map(\.text), ["甲案"])
        XCTAssertEqual(store.recoverableSends.first?.draft.quote, caseQuote)
        XCTAssertEqual(store.recoverableSends.first?.draft.mentions, [caseFile])
        XCTAssertNotNil(store.errorMessage)
    }

    @MainActor
    func testSendAppendsMessagesAndStreamsToDone() async {
        let mock = MockCopilotAPI(
            sessions: [AgentSession(sessionId: "s1", title: "示例会话", origin: "chat")],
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
            sessions: [AgentSession(sessionId: "s1", origin: "chat")],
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
        XCTAssertEqual(store.messages[0].content, "请分析")
        XCTAssertEqual(store.messages[0].attachmentNames, ["材料.pdf", "材料.pdf"])
        let replay = Transcript.historyToMessages([AgentHistoryMessage(messageId: 8, role: "user", content: sent.message)])
        XCTAssertEqual(replay.first?.content, store.messages[0].content)
        XCTAssertEqual(replay.first?.attachmentNames, store.messages[0].attachmentNames)

        await mock.finishStream()
        let finished = await eventually { !store.isStreaming }
        XCTAssertTrue(finished)
        let abortCalls = await mock.abortCalls
        XCTAssertTrue(abortCalls.isEmpty)
    }

    @MainActor
    func testStopCancelsStreamAndCallsAbort() async {
        let mock = MockCopilotAPI(
            sessions: [AgentSession(sessionId: "s1", origin: "chat")],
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
            sessions: [AgentSession(sessionId: "s1", origin: "chat"), AgentSession(sessionId: "s2", origin: "chat")],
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
            sessions: [AgentSession(sessionId: "s1", origin: "chat")],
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
            sessions: [AgentSession(sessionId: "s1", origin: "chat")],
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
            sessions: [AgentSession(sessionId: "s1", origin: "chat")],
            history: [:],
            pendingApprovals: [],
            pendingQuestions: []
        )
        let store = CopilotStore(api: mock)

        await store.selectSession("s1")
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
            sessions: [AgentSession(sessionId: "old", title: "旧会话", origin: "chat")],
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
            sessions: [AgentSession(sessionId: "s1", origin: "chat")],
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
            sessions: [AgentSession(sessionId: "s1", origin: "chat")],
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
            sessions: [AgentSession(sessionId: "s1", origin: "chat"), AgentSession(sessionId: "s2", origin: "chat")],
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
    func testLoadWeChatIntakeKeepsServerTotalAndInvalidateClearsIt() async {
        let mock = MockCopilotAPI(
            sessions: [],
            history: [:],
            pendingApprovals: [],
            pendingQuestions: []
        )
        await mock.setWeChatIntake(
            WeChatIntakeRecordsPage(
                total: 300,
                items: [WeChatIntakeRecord(id: 1, fileTitle: "示例来件.docx", contractId: 18, contractName: "示例委托")]
            )
        )
        let store = CopilotStore(api: mock)
        await store.loadWeChatIntake(limit: 20)
        XCTAssertEqual(store.wechatIntakeRecords.count, 1)
        XCTAssertEqual(store.wechatIntakeTotal, 300)

        store.invalidate()
        XCTAssertTrue(store.wechatIntakeRecords.isEmpty)
        XCTAssertNil(store.wechatIntakeTotal)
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
        store.startDraft(scope: scope)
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
        let hiddenScope = SessionScope(kind: .contract, refId: 10, title: "示例合同")
        hiddenStore.startDraft(scope: hiddenScope)
        let hiddenRows = await hiddenStore.loadScopeFolderRows(scope: hiddenScope)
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
            sessions: [AgentSession(sessionId: "s1", origin: "chat")],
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
    func testR08SwitchKeepsSubscriptionAndOnlyExplicitStopAbortsOnce() async {
        let mock = MockCopilotAPI(
            sessions: [AgentSession(sessionId: "s1", origin: "chat"), AgentSession(sessionId: "s2", origin: "chat")],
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
        await mock.yield(makeEvent("delta") { $0.content = "选别的会话时收到" })
        XCTAssertTrue(store.messages.isEmpty)
        let beforeStop = await mock.abortCalls
        XCTAssertTrue(beforeStop.isEmpty)
        await store.selectSession("s1")
        matched = await eventually(timeout: 0.5) { store.messages.last?.content == "选别的会话时收到" }
        XCTAssertTrue(matched && store.isStreaming)
        store.stop()
        store.stop()
        await store.selectSession("s2")
        matched = await eventually { await mock.abortCalls == ["s1"] }
        XCTAssertTrue(matched)
        XCTAssertTrue(store.messages.isEmpty)
        await mock.finishStream()
    }

    @MainActor
    func testPollingRequestedResumesAfterSelectSessionAndStopsOnNewSession() async {
        // A5：轮询已迁到应用级 TaskMonitor；Store 不再随选择/新建启停全局轮询。
        // 新建会话不会偷偷停止同步：任务与待办由 TaskMonitor 的独立循环负责。
        let mock = MockCopilotAPI(
            sessions: [AgentSession(sessionId: "s1", origin: "chat"), AgentSession(sessionId: "s2", origin: "chat")],
            history: [:],
            pendingApprovals: [],
            pendingQuestions: []
        )
        let store = CopilotStore(api: mock)
        await store.loadSessions()
        await store.selectSession("s1")
        await store.newSession(agentKind: "pi")
        XCTAssertNotNil(store.currentSessionId)
        // 新建/切换会话后 current selection 改变，但既有列表和草稿上下文仍完整。
        XCTAssertEqual(store.sessions.count, 3)
    }

    // MARK: - 多栏 / 锚点 / 引用 / UI 动作

    @MainActor
    func testSendMultiLaneRoutesEventsByAgent() async {
        let mock = MockCopilotAPI(
            sessions: [AgentSession(sessionId: "s1", origin: "chat")],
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

    private func contractAPI() -> MockCopilotAPI {
        MockCopilotAPI(sessions: [AgentSession(sessionId: "s1", origin: "contract", contractId: 8, scopeName: "示例")],
                       history: [:], pendingApprovals: [], pendingQuestions: [])
    }

    @MainActor
    func testSendInjectsBizHintAnchorAndKeepsBubbleClean() async {
        let mock = contractAPI()
        let store = CopilotStore(api: mock)
        await store.selectSession("s1")
        store.send(text: "问")

        XCTAssertEqual(store.messages[0].content, "问")
        XCTAssertEqual(store.messages[0].bizHint, BizHint(kind: "contract", title: "示例", refId: 8))

        let matched = await eventually { await mock.sentCalls.count == 1 }
        XCTAssertTrue(matched)
        let sent = await mock.sentCalls[0]
        XCTAssertEqual(sent.message, "[当前业务：本委托“示例” contract_id=8]\n问")
        XCTAssertEqual(store.messages[0].content, "问")
    }

    @MainActor
    func testSendInjectsPendingQuoteBlockAndRestoresBubbleQuote() async {
        let mock = contractAPI()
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
        let mock = contractAPI()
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
            sessions: [AgentSession(sessionId: "s1", origin: "chat")],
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
            sessions: [AgentSession(sessionId: "s1", origin: "chat")],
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
