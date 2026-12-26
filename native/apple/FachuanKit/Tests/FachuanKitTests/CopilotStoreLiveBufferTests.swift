import XCTest
@testable import FachuanKit

/// 回归：流式中通过 `messages[index]` 写回会清空 `liveBuffers`，导致流式气泡冻结。
/// 修复后 `rate` / `cancelTool` 走定向 mutation，活跃 buffer 实例保持不变且继续接收 delta。
final class CopilotStoreLiveBufferTests: XCTestCase {
    private actor LiveBufferMock: CopilotAPI {
        var history: [String: [AgentHistoryMessage]]
        var continuations: [String: AsyncThrowingStream<SSEFrame, Error>.Continuation] = [:]
        var latestStreamSession: String?
        var sentSessions: [String] = []
        var cancelCalls: [(String, String)] = []

        init(history: [String: [AgentHistoryMessage]] = [:]) {
            self.history = history
        }

        func listSessions(limit: Int, origin: String?, caseId: Int?, contractId: Int?) async throws -> [AgentSession] {
            [AgentSession(sessionId: "s1", title: "示例", origin: "chat")]
        }
        func createSession(title: String, agentKind: String?, scope: SessionScope) async throws -> AgentSession {
            AgentSession(sessionId: "s-new")
        }
        func renameSession(sessionId: String, title: String) async throws -> AgentSession {
            AgentSession(sessionId: sessionId, title: title)
        }
        func deleteSession(sessionId: String) async throws -> Int { 1 }
        func fetchHistory(sessionId: String, limit: Int, beforeId: Int?) async throws -> [AgentHistoryMessage] {
            history[sessionId] ?? []
        }
        func fetchBackends() async throws -> [BackendOption] {
            [BackendOption(kind: "pi", label: "示例", description: "", available: true, reason: "")]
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
            SteerReceipt(success: true, disposition: "queued")
        }
        func followUp(sessionId: String, message: String) async throws -> SteerReceipt {
            SteerReceipt(success: true, disposition: "queued")
        }
        func clearQueue(sessionId: String) async throws -> ClearQueueReceipt {
            ClearQueueReceipt(success: true, messages: [])
        }
        func cancelTool(sessionId: String, toolCallId: String) async throws -> ToolCancelReceipt {
            cancelCalls.append((sessionId, toolCallId))
            return ToolCancelReceipt(ok: true, reason: "已请求取消", toolCallId: toolCallId)
        }
        func replayEvents(sessionId: String, lastEventId: Int) async throws -> [AgentStreamEvent] { [] }
        func sendMessage(
            sessionId: String,
            message: String,
            agents: [AgentSpec],
            idempotencyKey: String
        ) async throws -> AsyncThrowingStream<SSEFrame, Error> {
            sentSessions.append(sessionId)
            let (stream, cont) = AsyncThrowingStream<SSEFrame, Error>.makeStream()
            continuations[sessionId] = cont
            latestStreamSession = sessionId
            return stream
        }
        func regenerate(
            sessionId: String,
            fromMessageId: Int,
            mode: RegenerateMode,
            agent: String?
        ) async throws -> AsyncThrowingStream<SSEFrame, Error> {
            let (stream, cont) = AsyncThrowingStream<SSEFrame, Error>.makeStream()
            continuations[sessionId] = cont
            latestStreamSession = sessionId
            return stream
        }
        func abort(sessionId: String) async throws -> AbortReceipt {
            AbortReceipt(success: true, disposition: "aborted")
        }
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

        func hasContinuation() -> Bool { latestStreamSession != nil && continuations[latestStreamSession!] != nil }
        func sentCount() -> Int { sentSessions.count }
        func getCancelCalls() -> [(String, String)] { cancelCalls }
        func yield(_ event: AgentStreamEvent, session: String? = nil) {
            let target = session ?? latestStreamSession
            guard let target else { return }
            continuations[target]?.yield(SSEFrame(id: nil, event: event))
        }
        func finish(session: String? = nil) {
            let target = session ?? latestStreamSession
            guard let target else { return }
            continuations.removeValue(forKey: target)?.finish()
            if latestStreamSession == target { latestStreamSession = nil }
        }
    }

    private func event(_ type: String, _ configure: (inout AgentStreamEvent) -> Void = { _ in }) -> AgentStreamEvent {
        var e = AgentStreamEvent(type: type)
        configure(&e)
        return e
    }

    @MainActor
    private func eventually(
        timeout: TimeInterval = 3,
        _ condition: @escaping @MainActor () async -> Bool
    ) async -> Bool {
        let deadline = Date().addingTimeInterval(timeout)
        while Date() < deadline {
            if await condition() { return true }
            try? await Task.sleep(nanoseconds: 1_000_000)
        }
        return await condition()
    }

    /// 流式中给历史消息点赞：liveBuffers 不得被清空，同一 buffer 实例继续接收后续 delta。
    @MainActor
    func testRateDuringStreamingKeepsLiveBufferInstance() async throws {
        let mock = LiveBufferMock(history: [
            "s1": [AgentHistoryMessage(messageId: 5, role: "assistant", content: "旧答", agentKind: "pi")]
        ])
        let store = CopilotStore(api: mock)
        await store.selectSession("s1")
        XCTAssertEqual(store.messages.map(\.serverId), [5])

        store.selectedBackend = "pi"
        store.send(text: "问")
        let sent = await eventually { await mock.sentCount() == 1 }
        XCTAssertTrue(sent)

        await mock.yield(event("delta") { $0.content = "答" })
        var arrived = await eventually { store.messages.last?.content == "答" }
        XCTAssertTrue(arrived)
        let bubbleID = try XCTUnwrap(store.messages.last?.id)
        let buffer = try XCTUnwrap(store.liveStreamBuffer(for: bubbleID))
        XCTAssertEqual(buffer.rawContent, "答")

        await store.rate(messageId: 5, rating: "up")
        XCTAssertTrue(store.liveStreamBuffer(for: bubbleID) === buffer, "点赞不得清空活跃流式 buffer")
        XCTAssertEqual(store.messages.first(where: { $0.serverId == 5 })?.rating, "up")

        // 跨过 33ms 微批窗口后追加 delta，仍应落到同一 buffer 实例。
        await mock.yield(event("delta") { $0.content = "案" })
        arrived = await eventually { buffer.rawContent == "答案" }
        XCTAssertTrue(arrived)
        XCTAssertTrue(store.liveStreamBuffer(for: bubbleID) === buffer)
        XCTAssertEqual(buffer.content, "答案")
        XCTAssertEqual(store.messages.last?.content, "答案")

        await mock.yield(event("done") { $0.messageId = 9 })
        await mock.finish()
        let done = await eventually { !store.isStreaming }
        XCTAssertTrue(done)
    }

    /// 流式中取消工具：工具行变 stopped、liveBuffers 不得被清空，后续 delta 仍进同一 buffer。
    @MainActor
    func testCancelToolDuringStreamingKeepsLiveBufferInstance() async throws {
        let mock = LiveBufferMock()
        let store = CopilotStore(api: mock)
        await store.selectSession("s1")
        store.selectedBackend = "pi"
        store.send(text: "查")
        let sent = await eventually { await mock.sentCount() == 1 }
        XCTAssertTrue(sent)

        await mock.yield(event("delta") { $0.content = "先看" })
        var arrived = await eventually { store.messages.last?.content == "先看" }
        XCTAssertTrue(arrived)

        await mock.yield(event("tool_call") {
            $0.toolCallId = "tc-1"
            $0.name = "read_contract"
        })
        let hasTool = await eventually { store.messages.contains { $0.role == .tool } }
        XCTAssertTrue(hasTool)
        let bubbleID = try XCTUnwrap(store.messages.first { $0.role == .assistant }?.id)
        let buffer = try XCTUnwrap(store.liveStreamBuffer(for: bubbleID))
        XCTAssertEqual(buffer.rawContent, "先看")
        let toolBefore = try XCTUnwrap(store.messages.first { $0.role == .tool })
        XCTAssertEqual(toolBefore.toolState, .running)

        await store.cancelTool("tc-1")
        let calls = await mock.getCancelCalls()
        XCTAssertEqual(calls.map(\.1), ["tc-1"])
        XCTAssertTrue(store.liveStreamBuffer(for: bubbleID) === buffer, "取消工具不得清空活跃流式 buffer")

        let runtimeTool = try XCTUnwrap(store.runtime.messages.first { $0.role == .tool && $0.toolCallId == "tc-1" })
        XCTAssertEqual(runtimeTool.toolState, .stopped)
        XCTAssertNotNil(runtimeTool.toolEndedAt)
        let resolvedTool = try XCTUnwrap(store.messages.first { $0.role == .tool })
        XCTAssertEqual(resolvedTool.toolState, .stopped)
        XCTAssertNotNil(resolvedTool.toolEndedAt)

        await mock.yield(event("delta") { $0.content = "续写" })
        arrived = await eventually { buffer.rawContent == "先看续写" }
        XCTAssertTrue(arrived)
        XCTAssertTrue(store.liveStreamBuffer(for: bubbleID) === buffer)
        XCTAssertEqual(buffer.content, "先看续写")
        XCTAssertEqual(store.messages.first { $0.role == .assistant }?.content, "先看续写")

        await mock.yield(event("done") { $0.messageId = 12 })
        await mock.finish()
        let done = await eventually { !store.isStreaming }
        XCTAssertTrue(done)
    }

    /// 多栏并行流式：取消左栏工具后，左/右两栏的活跃 buffer 实例都保持不变。
    @MainActor
    func testCancelToolInMultiLaneStreamingKeepsBothLaneBuffers() async throws {
        let mock = LiveBufferMock()
        let store = CopilotStore(api: mock)
        await store.selectSession("s1")
        store.selectedAgents = [AgentSpec(kind: "left"), AgentSpec(kind: "right")]
        store.send(text: "多栏")
        let sent = await eventually { await mock.sentCount() == 1 }
        XCTAssertTrue(sent)

        let placeholders = await eventually { store.messages.filter { $0.role == .assistant }.count == 2 }
        XCTAssertTrue(placeholders)
        let assistants = store.messages.filter { $0.role == .assistant }
        let leftID = try XCTUnwrap(assistants.first { $0.agentKind == "left" }?.id)
        let rightID = try XCTUnwrap(assistants.first { $0.agentKind == "right" }?.id)
        let leftBuffer = try XCTUnwrap(store.liveStreamBuffer(for: leftID))
        let rightBuffer = try XCTUnwrap(store.liveStreamBuffer(for: rightID))

        await mock.yield(event("delta") { $0.agent = "left"; $0.content = "左" })
        await mock.yield(event("delta") { $0.agent = "right"; $0.content = "右" })
        var arrived = await eventually { leftBuffer.rawContent == "左" && rightBuffer.rawContent == "右" }
        XCTAssertTrue(arrived)

        await mock.yield(event("tool_call") {
            $0.agent = "left"
            $0.toolCallId = "tc-left"
            $0.name = "read_contract"
        })
        let hasTool = await eventually { store.messages.contains { $0.role == .tool } }
        XCTAssertTrue(hasTool)

        await store.cancelTool("tc-left")
        XCTAssertTrue(store.liveStreamBuffer(for: leftID) === leftBuffer)
        XCTAssertTrue(store.liveStreamBuffer(for: rightID) === rightBuffer)
        XCTAssertEqual(store.messages.first { $0.role == .tool }?.toolState, .stopped)

        await mock.yield(event("delta") { $0.agent = "right"; $0.content = "栏" })
        arrived = await eventually { rightBuffer.rawContent == "右栏" }
        XCTAssertTrue(arrived)
        XCTAssertTrue(store.liveStreamBuffer(for: rightID) === rightBuffer)
        XCTAssertEqual(store.messages.first { $0.role == .assistant && $0.agentKind == "right" }?.content, "右栏")

        await mock.yield(event("done") { $0.agent = "left"; $0.messageId = 21 })
        await mock.yield(event("done") { $0.agent = "right"; $0.messageId = 22 })
        await mock.finish()
        let done = await eventually { !store.isStreaming }
        XCTAssertTrue(done)
    }

    /// 显式整表替换（`messages = ...`）仍保留「清空 liveBuffers」语义，避免误用为单条写回。
    @MainActor
    func testExplicitMessagesAssignmentStillResetsLiveBuffers() async throws {
        let mock = LiveBufferMock()
        let store = CopilotStore(api: mock)
        await store.selectSession("s1")
        store.selectedBackend = "pi"
        store.send(text: "问")
        let sent = await eventually { await mock.sentCount() == 1 }
        XCTAssertTrue(sent)
        let bubbleID = try XCTUnwrap(store.messages.last?.id)
        XCTAssertNotNil(store.liveStreamBuffer(for: bubbleID))

        store.messages = [CopilotMessage(id: "manual", role: .assistant, content: "整表替换")]
        XCTAssertNil(store.liveStreamBuffer(for: bubbleID))
        XCTAssertEqual(store.messages.map(\.id), ["manual"])

        await mock.finish()
        _ = await eventually { !store.isStreaming }
    }
}
