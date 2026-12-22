import XCTest
@testable import FachuanKit

/// 流式控制（steer / follow-up / 撤回 / 单点取消工具 / 重生成与续写）与工具六态、导出。
final class StateControlsTests: XCTestCase {
    private actor ControlMock: CopilotAPI {
        var steerCalls: [(String, String)] = []
        var followUpCalls: [(String, String)] = []
        var clearQueueCalls: [String] = []
        var cancelCalls: [(String, String)] = []
        var regenerateCalls: [(String, Int, RegenerateMode, String?)] = []
        var streamContinuation: AsyncThrowingStream<SSEFrame, Error>.Continuation?
        var historyAfterRegenerate: [AgentHistoryMessage] = []
        var steerError: FachuanAPIError?

        func setSteerError(_ error: FachuanAPIError?) { steerError = error }
        func setRegenerateHistory(_ rows: [AgentHistoryMessage]) { historyAfterRegenerate = rows }

        func listSessions(limit: Int, origin: String?, caseId: Int?, contractId: Int?) async throws -> [AgentSession] {
            [AgentSession(sessionId: "s1", title: "示例", origin: "chat")]
        }
        func createSession(title: String, agentKind: String?, scope: SessionScope) async throws -> AgentSession {
            AgentSession(sessionId: "s-new")
        }
        func renameSession(sessionId: String, title: String) async throws -> AgentSession { AgentSession(sessionId: sessionId, title: title) }
        func deleteSession(sessionId: String) async throws -> Int { 1 }
        func fetchHistory(sessionId: String, limit: Int, beforeId: Int?) async throws -> [AgentHistoryMessage] { historyAfterRegenerate }
        func fetchBackends() async throws -> [BackendOption] {
            [BackendOption(kind: "pi", label: "示例", description: "", available: true, reason: "",
                           capabilities: BackendCapabilities(steer: true))]
        }
        func sessionStats(sessionId: String) async throws -> SessionStats {
            SessionStats(outputTokens: 0, inputTokens: 0, cacheReadTokens: 0, cacheWriteTokens: 0,
                         contextUsedTokens: nil, contextTotalTokens: nil, contextPercent: nil)
        }
        func compact(sessionId: String) async throws -> CompactReceipt {
            CompactReceipt(compacted: true, contextUsedTokens: 1, contextTotalTokens: 10)
        }
        func fetchScopeOptions() async throws -> [ScopeOption] { [] }

        func steer(sessionId: String, message: String) async throws -> SteerReceipt {
            if let steerError { throw steerError }
            steerCalls.append((sessionId, message))
            return SteerReceipt(success: true, disposition: "queued")
        }
        func followUp(sessionId: String, message: String) async throws -> SteerReceipt {
            followUpCalls.append((sessionId, message))
            return SteerReceipt(success: true, disposition: "queued")
        }
        func clearQueue(sessionId: String) async throws -> ClearQueueReceipt {
            clearQueueCalls.append(sessionId)
            return ClearQueueReceipt(success: true, messages: [])
        }
        func cancelTool(sessionId: String, toolCallId: String) async throws -> ToolCancelReceipt {
            cancelCalls.append((sessionId, toolCallId))
            return ToolCancelReceipt(ok: true, reason: "已请求取消", toolCallId: toolCallId)
        }
        func replayEvents(sessionId: String, lastEventId: Int) async throws -> [AgentStreamEvent] { [] }

        func sendMessage(sessionId: String, message: String, agents: [AgentSpec], idempotencyKey: String) async throws -> AsyncThrowingStream<SSEFrame, Error> {
            let (stream, cont) = AsyncThrowingStream<SSEFrame, Error>.makeStream()
            streamContinuation = cont
            return stream
        }
        func regenerate(sessionId: String, fromMessageId: Int, mode: RegenerateMode, agent: String?) async throws -> AsyncThrowingStream<SSEFrame, Error> {
            regenerateCalls.append((sessionId, fromMessageId, mode, agent))
            let (stream, cont) = AsyncThrowingStream<SSEFrame, Error>.makeStream()
            streamContinuation = cont
            return stream
        }
        func abort(sessionId: String) async throws -> AbortReceipt { AbortReceipt(success: true, disposition: "aborted") }
        func decideApproval(approvalId: String, approved: Bool, reason: String) async throws -> ApprovalDecideResult {
            ApprovalDecideResult(success: true, approved: approved, error: nil)
        }
        func pendingApprovals() async throws -> [PendingApproval] { [] }
        func answerQuestion(questionId: String, answers: [QuestionAnswerItem], skipped: Bool) async throws -> QuestionAnswerReceipt {
            QuestionAnswerReceipt(success: true, accepted: true, note: nil, error: nil)
        }
        func pendingQuestions() async throws -> [PendingQuestion] { [] }
        func rateMessage(messageId: Int, rating: String) async throws -> RatingReceipt {
            RatingReceipt(messageId: messageId, rating: rating)
        }
        func uploadAttachment(sessionId: String, filename: String, mime: String, data: Data) async throws -> AttachmentReceipt {
            AttachmentReceipt(attachmentId: "att-1", filename: filename, size: data.count, mime: mime)
        }

        func hasContinuation() -> Bool { streamContinuation != nil }
        func yield(_ event: AgentStreamEvent) { streamContinuation?.yield(SSEFrame(id: nil, event: event)) }
        func finish() { streamContinuation?.finish(); streamContinuation = nil }
        func getSteerCalls() -> [(String, String)] { steerCalls }
        func getFollowUpCalls() -> [(String, String)] { followUpCalls }
        func getClearQueueCalls() -> [String] { clearQueueCalls }
        func getCancelCalls() -> [(String, String)] { cancelCalls }
        func getRegenerateCalls() -> [(String, Int, RegenerateMode, String?)] { regenerateCalls }
    }

    private func event(_ type: String, _ configure: (inout AgentStreamEvent) -> Void = { _ in }) -> AgentStreamEvent {
        var e = AgentStreamEvent(type: type)
        configure(&e)
        return e
    }

    @MainActor
    private func eventually(_ condition: @escaping @MainActor () async -> Bool, timeout: TimeInterval = 3) async -> Bool {
        let deadline = Date().addingTimeInterval(timeout)
        while Date() < deadline {
            if await condition() { return true }
            try? await Task.sleep(nanoseconds: 1_000_000)
        }
        return await condition()
    }

    @MainActor
    func testSteerAppendsQueuedAndClearsOnStop() async {
        let mock = ControlMock()
        let store = CopilotStore(api: mock)
        await store.loadSessions()
        await store.selectSession("s1")
        await store.loadBackends()
        store.send(text: "问")
        _ = await eventually { await mock.hasContinuation() }
        await store.steer(text: "  插话内容  ")
        XCTAssertEqual(store.queuedSteers, ["插话内容"])
        let calls = await mock.getSteerCalls()
        XCTAssertEqual(calls.first?.0, "s1")
        XCTAssertEqual(calls.first?.1, "插话内容")
        store.stop()
        XCTAssertTrue(store.queuedSteers.isEmpty)
    }

    @MainActor
    func testSteer409ReportsTurnEnded() async {
        let mock = ControlMock()
        await mock.setSteerError(.http(status: 409, body: ""))
        let store = CopilotStore(api: mock)
        await store.selectSession("s1")
        await store.loadBackends()
        store.send(text: "问")
        _ = await eventually { await mock.hasContinuation() }
        await store.steer(text: "插话")
        XCTAssertTrue(store.queuedSteers.isEmpty)
        XCTAssertEqual(store.errorMessage, "本轮对话已结束，插话未送达")
    }

    @MainActor
    func testFollowUpAndRevokeQueue() async {
        let mock = ControlMock()
        let store = CopilotStore(api: mock)
        await store.selectSession("s1")
        await store.loadBackends()
        store.send(text: "问")
        _ = await eventually { await mock.hasContinuation() }
        await store.followUp(text: "追问")
        XCTAssertEqual(store.queuedSteers, ["追问"])
        let fu = await mock.getFollowUpCalls()
        XCTAssertEqual(fu.first?.1, "追问")
        await store.revokeQueuedSteers()
        XCTAssertTrue(store.queuedSteers.isEmpty)
        let qc = await mock.getClearQueueCalls()
        XCTAssertEqual(qc, ["s1"])
    }

    @MainActor
    func testToolStatesLifecycleAndCancel() async {
        let mock = ControlMock()
        let store = CopilotStore(api: mock)
        await store.selectSession("s1")
        store.selectedBackend = "pi"
        store.send(text: "查案")
        _ = await eventually { await mock.hasContinuation() }
        await mock.yield(event("tool_call") {
            $0.toolCallId = "tc-1"; $0.name = "mcp__fachuan__read_contract"; $0.arguments = .object(["id": .int(5)])
        })
        _ = await eventually { store.messages.contains { $0.role == .tool } }
        var tool = store.messages.last { $0.role == .tool }
        XCTAssertEqual(tool?.toolState, .running)
        XCTAssertNotNil(tool?.toolStartedAt)
        XCTAssertEqual(tool?.toolArgs?.objectValue?["id"]?.intValue, 5)
        XCTAssertEqual(ToolView.kind(of: tool?.toolName), .read)
        XCTAssertEqual(ToolView.shortName(tool?.toolName), "read_contract")
        XCTAssertEqual(ToolView.argsSummary(tool?.toolArgs), "5")

        await store.cancelTool("tc-1")
        tool = store.messages.last { $0.role == .tool }
        XCTAssertEqual(tool?.toolState, .stopped)
        let cancelCalls = await mock.getCancelCalls()
        XCTAssertEqual(cancelCalls.first?.1, "tc-1")

        // 后到的 tool_result 不覆盖 stopped（先到终态胜）
        await mock.yield(event("tool_result") {
            $0.toolCallId = "tc-1"; $0.result = "结果"; $0.isError = false
        })
        let received = await eventually { store.messages.last { $0.role == .tool }?.content == "结果" }
        XCTAssertTrue(received)
        XCTAssertEqual(store.messages.last { $0.role == .tool }?.toolState, .stopped)

        await mock.yield(event("tool_call") { $0.toolCallId = "tc-2"; $0.name = "write_file" })
        _ = await eventually { store.messages.filter { $0.role == .tool }.count == 2 }
        await mock.yield(event("tool_result") { $0.toolCallId = "tc-2"; $0.result = "boom"; $0.isError = true })
        _ = await eventually { store.messages.last { $0.role == .tool }?.toolState == .error }
        XCTAssertNotNil(store.messages.last { $0.role == .tool }?.toolEndedAt)
        await mock.finish()
        _ = await eventually { !store.isStreaming }
    }

    @MainActor
    func testRegenerateStreamsAndRefreshesHistory() async {
        let mock = ControlMock()
        await mock.setRegenerateHistory([
            AgentHistoryMessage(messageId: 11, role: "user", content: "原问题"),
            AgentHistoryMessage(messageId: 12, role: "assistant", content: "新回答", metadata: ["model": .string("kimi-2.6")]),
        ])
        let store = CopilotStore(api: mock)
        await store.selectSession("s1")
        store.messages = [
            CopilotMessage(id: "db-10", serverId: 10, role: .assistant, content: "旧回答", agentKind: "pi", model: "kimi-2.6", finishReason: "ok"),
        ]
        store.regenerate(fromMessageId: 10, mode: .regenerate)
        XCTAssertTrue(store.isStreaming)
        _ = await eventually { await mock.getRegenerateCalls().count == 1 }
        let calls = await mock.getRegenerateCalls()
        XCTAssertEqual(calls.first?.1, 10)
        XCTAssertEqual(calls.first?.2, .regenerate)
        XCTAssertEqual(calls.first?.3, "pi")
        await mock.yield(event("delta") { $0.content = "新" })
        await mock.yield(event("done") { $0.messageId = 12; $0.finishReason = "ok" })
        await mock.finish()
        let reloaded = await eventually { store.messages.contains(where: { $0.content == "新回答" }) }
        XCTAssertTrue(reloaded)
        XCTAssertFalse(store.isStreaming)
    }

    @MainActor
    func testRegenerateRequiresServerId() async {
        let mock = ControlMock()
        let store = CopilotStore(api: mock)
        await store.selectSession("s1")
        store.messages = [CopilotMessage(id: "local-1", role: .assistant, content: "未落库")]
        store.regenerate(fromMessageId: 999, mode: .regenerate)
        XCTAssertEqual(store.errorMessage, "这条回答还没落库，暂时不能重生成")
    }

    // MARK: - Export & ToolView

    func testExportMarkdownAndPlainText() {
        let messages = [
            CopilotMessage(role: .user, content: "帮我看看合同", bizHint: BizHint(kind: "contract", title: "示例委托", refId: 7)),
            CopilotMessage(role: .assistant, content: "结论是**有效**。", truncated: true, thinking: "先查条款", thinkingDone: true,
                           agentKind: "pi", model: "kimi-2.6"),
            CopilotMessage(role: .tool, content: "读取结果", toolName: "read_contract"),
        ]
        let md = SessionExporter.toMarkdown(messages)
        XCTAssertTrue(md.contains("# 法穿问答"))
        XCTAssertTrue(md.contains("## 我："))
        XCTAssertTrue(md.contains("> 引用：本委托“示例委托” #7"))
        XCTAssertTrue(md.contains("### pi · kimi-2.6"))
        XCTAssertTrue(md.contains("结论是**有效**。"))
        XCTAssertTrue(md.contains("（本条被中断"))
        XCTAssertFalse(md.contains("先查条款"))
        XCTAssertFalse(md.contains("读取结果"))

        let withAll = SessionExporter.toMarkdown(messages, options: .init(includeThinking: true, includeTools: true))
        XCTAssertTrue(withAll.contains("思考："))
        XCTAssertTrue(withAll.contains("读取结果"))

        let plain = SessionExporter.toPlainText(messages)
        XCTAssertFalse(plain.contains("### "))
        XCTAssertTrue(plain.contains("pi · kimi-2.6"))
    }

    func testToolViewLabelsAndDuration() {
        XCTAssertEqual(ToolView.label(for: .running).text, "运行中")
        XCTAssertEqual(ToolView.label(for: .error).tone, .error)
        XCTAssertEqual(ToolView.label(for: .stopped).text, "已中止")
        XCTAssertEqual(ToolView.kind(of: "web_search"), .search)
        XCTAssertEqual(ToolView.kind(of: "bash"), .execute)

        let now = Date()
        let message = CopilotMessage(role: .tool, content: "", toolState: .ok,
                                     toolStartedAt: now.addingTimeInterval(-1.5), toolEndedAt: now)
        XCTAssertEqual(ToolView.durationText(message), "1.5s")
        XCTAssertNil(ToolView.durationText(CopilotMessage(role: .tool)))
        // 旧数据：无 toolState 按结果有无回落
        XCTAssertEqual(ToolView.state(of: CopilotMessage(role: .tool, content: "x")), .ok)
        XCTAssertEqual(ToolView.state(of: CopilotMessage(role: .tool, content: "")), .running)
    }
}

// MARK: - Disconnect recovery / scroll / search / plain text

final class StateRecoveryTests: XCTestCase {
    private actor RecoverMock: CopilotAPI {
        var replayEventsToReturn: [AgentStreamEvent] = []
        var historyToReturn: [AgentHistoryMessage] = []
        var statsToReturn = SessionStats(outputTokens: 0, inputTokens: 0, cacheReadTokens: 0, cacheWriteTokens: 0,
                                          contextUsedTokens: 5, contextTotalTokens: 100, contextPercent: 5)
        var failSend = false
        var continuation: AsyncThrowingStream<SSEFrame, Error>.Continuation?

        func setReplay(_ events: [AgentStreamEvent]) { replayEventsToReturn = events }
        func setHistory(_ rows: [AgentHistoryMessage]) { historyToReturn = rows }
        func setFailSend(_ fail: Bool) { failSend = fail }
        func hasContinuation() -> Bool { continuation != nil }
        func failNow() { continuation?.finish(throwing: FachuanAPIError.network("连接中断")); continuation = nil }
        func finish() { continuation?.finish(); continuation = nil }

        func listSessions(limit: Int, origin: String?, caseId: Int?, contractId: Int?) async throws -> [AgentSession] {
            [AgentSession(sessionId: "s1", origin: "chat")]
        }
        func createSession(title: String, agentKind: String?, scope: SessionScope) async throws -> AgentSession { AgentSession(sessionId: "s1") }
        func renameSession(sessionId: String, title: String) async throws -> AgentSession { AgentSession(sessionId: sessionId, title: title) }
        func deleteSession(sessionId: String) async throws -> Int { 1 }
        func fetchHistory(sessionId: String, limit: Int, beforeId: Int?) async throws -> [AgentHistoryMessage] { historyToReturn }
        func fetchBackends() async throws -> [BackendOption] { [] }
        func sessionStats(sessionId: String) async throws -> SessionStats { statsToReturn }
        func compact(sessionId: String) async throws -> CompactReceipt { CompactReceipt(compacted: true, contextUsedTokens: 5, contextTotalTokens: 100) }
        func fetchScopeOptions() async throws -> [ScopeOption] { [] }
        func steer(sessionId: String, message: String) async throws -> SteerReceipt { SteerReceipt(success: true, disposition: "queued") }
        func followUp(sessionId: String, message: String) async throws -> SteerReceipt { SteerReceipt(success: true, disposition: "queued") }
        func clearQueue(sessionId: String) async throws -> ClearQueueReceipt { ClearQueueReceipt(success: true, messages: []) }
        func cancelTool(sessionId: String, toolCallId: String) async throws -> ToolCancelReceipt { ToolCancelReceipt(ok: true, reason: "", toolCallId: toolCallId) }
        func replayEvents(sessionId: String, lastEventId: Int) async throws -> [AgentStreamEvent] { replayEventsToReturn }
        func regenerate(sessionId: String, fromMessageId: Int, mode: RegenerateMode, agent: String?) async throws -> AsyncThrowingStream<SSEFrame, Error> {
            AsyncThrowingStream { $0.finish() }
        }
        func sendMessage(sessionId: String, message: String, agents: [AgentSpec], idempotencyKey: String) async throws -> AsyncThrowingStream<SSEFrame, Error> {
            if failSend { throw FachuanAPIError.network("连接中断") }
            let (stream, cont) = AsyncThrowingStream<SSEFrame, Error>.makeStream()
            continuation = cont
            return stream
        }
        func abort(sessionId: String) async throws -> AbortReceipt { AbortReceipt(success: true, disposition: "aborted") }
        func decideApproval(approvalId: String, approved: Bool, reason: String) async throws -> ApprovalDecideResult { ApprovalDecideResult(success: true, approved: approved, error: nil) }
        func pendingApprovals() async throws -> [PendingApproval] { [] }
        func answerQuestion(questionId: String, answers: [QuestionAnswerItem], skipped: Bool) async throws -> QuestionAnswerReceipt { QuestionAnswerReceipt(success: true, accepted: true, note: nil, error: nil) }
        func pendingQuestions() async throws -> [PendingQuestion] { [] }
        func rateMessage(messageId: Int, rating: String) async throws -> RatingReceipt { RatingReceipt(messageId: messageId, rating: rating) }
        func uploadAttachment(sessionId: String, filename: String, mime: String, data: Data) async throws -> AttachmentReceipt { AttachmentReceipt(attachmentId: "a", filename: filename, size: data.count, mime: mime) }
    }

    private func ev(_ type: String, _ configure: (inout AgentStreamEvent) -> Void = { _ in }) -> AgentStreamEvent {
        var e = AgentStreamEvent(type: type); configure(&e); return e
    }

    @MainActor
    private func eventually(_ condition: @escaping @MainActor () async -> Bool, timeout: TimeInterval = 3) async -> Bool {
        let deadline = Date().addingTimeInterval(timeout)
        while Date() < deadline {
            if await condition() { return true }
            try? await Task.sleep(nanoseconds: 1_000_000)
        }
        return await condition()
    }

    @MainActor
    func testDisconnectTriggersReplayAndHistoryRefresh() async {
        let mock = RecoverMock()
        let store = CopilotStore(api: mock)
        await store.selectSession("s1")   // 此时历史为空
        store.selectedBackend = "pi"
        store.send(text: "问题")
        _ = await eventually { await mock.hasContinuation() }
        // 收到一帧后才算「真断线」（receivedFrame=true）
        let cont = await mock.continuation
        cont?.yield(SSEFrame(id: 7, event: ev("delta") { $0.content = "部分" }))
        _ = await eventually { store.messages.last?.content == "部分" }
        await mock.setHistory([
            AgentHistoryMessage(messageId: 1, role: "user", content: "问题"),
            AgentHistoryMessage(messageId: 2, role: "assistant", content: "服务端落库的完整回答"),
        ])
        await mock.setReplay([ev("done") { $0.messageId = 2; $0.finishReason = "ok"; $0.contextUsedTokens = 9; $0.contextTotalTokens = 100 }])
        await mock.failNow()
        let recovered = await eventually {
            store.messages.contains(where: { $0.content == "服务端落库的完整回答" }) && store.contextUsage.used == 5
        }
        XCTAssertTrue(recovered)
        XCTAssertFalse(store.isStreaming)
        XCTAssertEqual(store.contextUsage.used, 5) // 来自 /stats 回填
    }

    @MainActor
    func testStopMarksAssistantTruncatedAndSettlesTools() async {
        let mock = RecoverMock()
        let store = CopilotStore(api: mock)
        await store.selectSession("s1")
        store.selectedBackend = "pi"
        store.send(text: "问题")
        _ = await eventually { await mock.hasContinuation() }
        // 喂一段 delta + 一个 running 工具
        let cont = await mock.continuation
        cont?.yield(SSEFrame(id: 1, event: ev("delta") { $0.content = "部分" }))
        _ = await eventually { store.messages.last?.content == "部分" }
        cont?.yield(SSEFrame(id: 2, event: ev("tool_call") { $0.toolCallId = "t1"; $0.name = "read_file" }))
        _ = await eventually { store.messages.contains { $0.role == .tool } }
        XCTAssertEqual(store.lastEventId, 2)
        store.stop()
        XCTAssertTrue(store.messages.last { $0.role == .assistant }?.truncated == true)
        XCTAssertEqual(store.messages.last { $0.role == .tool }?.toolState, .stopped)
    }

    func testMarkdownPlainText() {
        let md = "## 标题\n\n**加粗** 和 [链接](https://x.test) 与 `code`\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n- 项\n"
        let plain = MarkdownPlainText.render(md)
        XCTAssertFalse(plain.contains("##"))
        XCTAssertFalse(plain.contains("**"))
        XCTAssertFalse(plain.contains("]("))
        XCTAssertFalse(plain.contains("`"))
        XCTAssertFalse(plain.contains("|---"))
        XCTAssertTrue(plain.contains("加粗 和 链接 与 code"))
        XCTAssertTrue(plain.contains("• 项"))
    }

    func testSessionTreeFilterKeepsAncestors() {
        let tree = SessionTreeBuilder.build(
            sessions: [
                AgentSession(sessionId: "k1", title: "采购合同审查", origin: "case", caseId: 10, contractId: 5, scopeName: "张三案"),
                AgentSession(sessionId: "c1", title: "无关会话", origin: "chat"),
            ],
            scopeOptions: [
                ScopeOption(id: "contract:5", kind: "contract", name: "示例委托", contractId: 5),
                ScopeOption(id: "case:10", kind: "case", name: "张三案", contractId: 5),
            ]
        )
        let filtered = SessionTreeBuilder.filter(tree, query: "采购")
        let contract = filtered.first { $0.kind == .contract }
        XCTAssertNotNil(contract, "祖先分组必须保留")
        let caseGroup = contract?.children.first { $0.kind == .caseGroup }
        XCTAssertEqual(caseGroup?.sessions.map(\.sessionId), ["k1"])
        XCTAssertNil(filtered.first { $0.kind == .chat })
        let none = SessionTreeBuilder.filter(tree, query: "不存在")
        XCTAssertTrue(none.isEmpty)
    }
}
