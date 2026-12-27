import XCTest
@testable import FachuanKit
@testable import FachuanKitUI

/// 审计 R1 P2-6 回归：专业 Bot 收件人槽 `CopilotStore.selectedBotId` 的流转。
///
/// 目标契约（对齐 Web `store/bot.ts` + `hooks/use-active-session.ts`）：
/// - `selectedBotId` 是「下一个**新会话**交给哪条 Bot 服务」：首轮建会话时作为
///   `createSession(..., botId:)` 发给后端（后端据此落 agent/model、注入技能/instructions、定审批档位）；
/// - 新对话（`startDraft` / `selectLocalDraft`）清回 nil——不跨对话继承上一个 bot；
/// - 切到已绑 Bot 的会话时按 `AgentSession.botId` 回填，裸会话（空串）归一为 nil；
/// - 提交那一刻冻结本轮建会话的 bot：建会话在途期间换 Bot/切新稿不污染本轮；
/// - 旧三参 mock（不实现 `BotScopedSessionCreating`）经协议扩展自动回落，行为不变。
final class CopilotStoreBotContractTests: XCTestCase {
    // MARK: - 测试用 API 替身

    /// 同时充当 `CopilotAPI` 与 `BotScopedSessionCreating`（记录收到的 botId）。
    private actor BotRecordingAPI: CopilotAPI, BotScopedSessionCreating {
        var sessions: [AgentSession]
        var createdBotIds: [String?] = []
        var createdAgentKinds: [String?] = []
        var createResponseBotId: String?
        var createGate: RequestGate?
        private var continuations: [String: AsyncThrowingStream<SSEFrame, Error>.Continuation] = [:]
        private var latestSession: String?

        init(sessions: [AgentSession] = []) {
            self.sessions = sessions
        }

        func setCreateResponseBotId(_ botId: String?) { createResponseBotId = botId }
        func setCreateGate(_ gate: RequestGate?) { createGate = gate }
        func recordedBotIds() -> [String?] { createdBotIds }
        func recordedAgentKinds() -> [String?] { createdAgentKinds }
        /// `sendMessage` 是否已注册流（`finishStream` 必须等它，否则 continuation 尚未存在就
        /// 提前结束 → 测试里 `task.value` 永久等待，之前挂死 15 分钟的根因）。
        func hasOpenStream() -> Bool { latestSession != nil }

        func yield(_ event: AgentStreamEvent) {
            guard let target = latestSession else { return }
            continuations[target]?.yield(SSEFrame(id: nil, event: event))
        }

        /// 结束当前流：先推 `done`（让 store 正常收尾，不留在「未完成/可重试」），再 finish。
        func finishStreamWithDone() {
            guard let target = latestSession else { return }
            var done = AgentStreamEvent(type: "done")
            done.messageId = 8
            done.finishReason = "ok"
            continuations[target]?.yield(SSEFrame(id: nil, event: done))
            continuations.removeValue(forKey: target)?.finish()
            latestSession = nil
        }

        // MARK: CopilotAPI

        func listSessions(limit: Int, origin: String?, caseId: Int?, contractId: Int?) async throws -> [AgentSession] {
            sessions
        }

        /// 三参：仅用于满足协议；四参调用经 `BotScopedSessionCreating` 走到下面那个重载。
        func createSession(title: String, agentKind: String?, scope: SessionScope) async throws -> AgentSession {
            try await createSession(title: title, agentKind: agentKind, scope: scope, botId: nil)
        }

        func createSession(
            title: String, agentKind: String?, scope: SessionScope, botId: String?
        ) async throws -> AgentSession {
            createdBotIds.append(botId)
            createdAgentKinds.append(agentKind)
            await createGate?.wait()
            let resolvedBot = createResponseBotId ?? botId
            let session = AgentSession(
                sessionId: "created-\(sessions.count + 1)",
                title: title,
                agentKind: agentKind ?? "pi",
                botId: resolvedBot,
                origin: scope.origin,
                caseId: scope.kind == .caseGroup ? scope.refId : nil,
                contractId: scope.kind == .contract ? scope.refId : nil
            )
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

        func compact(sessionId: String) async throws -> CompactReceipt { CompactReceipt(compacted: false) }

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
    }

    /// 只实现旧三参协议（不实现可选 `BotScopedSessionCreating`）——证明旧 mock 零改动继续工作。
    private actor LegacyThreeArgAPI: CopilotAPI {
        var createdCalls = 0
        func listSessions(limit: Int, origin: String?, caseId: Int?, contractId: Int?) async throws -> [AgentSession] { [] }
        func createSession(title: String, agentKind: String?, scope: SessionScope) async throws -> AgentSession {
            createdCalls += 1
            return AgentSession(sessionId: "legacy-1", origin: scope.origin)
        }
        func renameSession(sessionId: String, title: String) async throws -> AgentSession { AgentSession(sessionId: sessionId) }
        func deleteSession(sessionId: String) async throws -> Int { 1 }
        func fetchHistory(sessionId: String, limit: Int, beforeId: Int?) async throws -> [AgentHistoryMessage] { [] }
        func fetchBackends() async throws -> [BackendOption] { [] }
        func sessionStats(sessionId: String) async throws -> SessionStats {
            SessionStats(outputTokens: 0, inputTokens: 0, cacheReadTokens: 0, cacheWriteTokens: 0,
                         contextUsedTokens: nil, contextTotalTokens: nil, contextPercent: nil)
        }
        func compact(sessionId: String) async throws -> CompactReceipt { CompactReceipt(compacted: false) }
        func fetchScopeOptions() async throws -> [ScopeOption] { [] }
        func steer(sessionId: String, message: String) async throws -> SteerReceipt { SteerReceipt(success: false, disposition: "none") }
        func followUp(sessionId: String, message: String) async throws -> SteerReceipt { SteerReceipt(success: false, disposition: "none") }
        func clearQueue(sessionId: String) async throws -> ClearQueueReceipt { ClearQueueReceipt(success: true, messages: []) }
        func cancelTool(sessionId: String, toolCallId: String) async throws -> ToolCancelReceipt { ToolCancelReceipt(ok: false) }
        func replayEvents(sessionId: String, lastEventId: Int) async throws -> [AgentStreamEvent] { [] }
        func sendMessage(sessionId: String, message: String, agents: [AgentSpec], idempotencyKey: String) async throws -> AsyncThrowingStream<SSEFrame, Error> {
            AsyncThrowingStream { $0.finish() }
        }
        func regenerate(sessionId: String, fromMessageId: Int, mode: RegenerateMode, agent: String?) async throws -> AsyncThrowingStream<SSEFrame, Error> {
            AsyncThrowingStream { $0.finish() }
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
        func rateMessage(messageId: Int, rating: String) async throws -> RatingReceipt { RatingReceipt(messageId: messageId, rating: rating) }
        func uploadAttachment(sessionId: String, filename: String, mime: String, data: Data) async throws -> AttachmentReceipt {
            AttachmentReceipt(attachmentId: "att-1", filename: filename, size: data.count, mime: mime)
        }
    }

    // MARK: - Helpers

    @MainActor
    private func until(_ label: String, _ condition: @MainActor () async -> Bool) async throws {
        let end = ContinuousClock.now + .seconds(3)
        while !(await condition()) {
            if ContinuousClock.now >= end { throw SendIssue("等待超时：\(label)") }
            try await Task.sleep(for: .milliseconds(2))
        }
    }

    // MARK: - 收件人槽基础语义

    @MainActor
    func testSelectedBotIdDefaultsNilAndNormalizesBlank() {
        let store = CopilotStore(api: BotRecordingAPI())
        XCTAssertNil(store.selectedBotId)
        store.selectedBotId = "bot-1"
        XCTAssertEqual(store.selectedBotId, "bot-1")
        store.selectedBotId = "  "
        XCTAssertNil(store.selectedBotId, "空白 bot_id 归一为 nil（后端用空串表示未绑定）")
        store.selectedBotId = ""
        XCTAssertNil(store.selectedBotId)
        // 两个 store 各有自己的盒（关联对象按实例隔离，退登换号不串）
        let other = CopilotStore(api: BotRecordingAPI())
        XCTAssertNil(other.selectedBotId)
        store.selectedBotId = "bot-only-first"
        XCTAssertNil(other.selectedBotId)
    }

    @MainActor
    func testStartDraftAndSelectLocalDraftClearSelectedBot() {
        let store = CopilotStore(api: BotRecordingAPI())
        store.selectedBotId = "bot-1"
        store.startDraft(scope: .chat)
        XCTAssertNil(store.selectedBotId, "新对话从「不指定」起步，不继承上次选的 Bot")

        store.selectedBotId = "bot-2"
        store.setDraftText("本地草稿", for: store.draftOwner)
        let localKey = store.selection.key
        store.startDraft(scope: .chat)
        XCTAssertNil(store.selectedBotId)
        store.selectedBotId = "bot-3"
        store.selectLocalDraft(localKey)
        XCTAssertNil(store.selectedBotId, "切回本地草稿（尚未建会话的新对话）同样不继承收件人")
    }

    @MainActor
    func testFirstTurnCreationSendsSelectedBotIdAndSyncsServerReceipt() async throws {
        let api = BotRecordingAPI()
        // 服务端回执返回权威 bot_id（可能被服务端规范化）：建会话后槽位回填服务端值
        await api.setCreateResponseBotId("bot-server-canonical")
        let store = CopilotStore(api: api)
        store.selectedBotId = "bot-contract-expert"
        store.setDraftText("审查这份合同", for: store.draftOwner)
        let task = try XCTUnwrap(store.submit(store.intent()))
        try await until("建会话") { await !(await api.recordedBotIds().isEmpty) }
        let sent = await api.recordedBotIds()
        XCTAssertEqual(sent, ["bot-contract-expert"], "首轮建会话必须带 selectedBotId")
        // 等 sendMessage 真正注册流之后再收尾（否则 finish 打在注册之前，task.value 永不返回）
        try await until("流已打开") { await api.hasOpenStream() }
        await api.finishStreamWithDone()
        await task.value
        XCTAssertEqual(store.currentSessionId, "created-1")
        XCTAssertEqual(store.selectedBotId, "bot-server-canonical")
    }

    @MainActor
    func testBareSessionCreationSendsNilBotId() async throws {
        let api = BotRecordingAPI()
        let store = CopilotStore(api: api)
        store.setDraftText("裸会话首问", for: store.draftOwner)
        let task = try XCTUnwrap(store.submit(store.intent()))
        try await until("发出") { await !(await api.recordedBotIds().isEmpty) }
        let sent = await api.recordedBotIds()
        XCTAssertEqual(sent, [nil], "未选 Bot 时不带 bot_id（历史行为不变）")
        try await until("流已打开") { await api.hasOpenStream() }
        await api.finishStreamWithDone()
        await task.value
        XCTAssertNil(store.selectedBotId)
    }

    @MainActor
    func testExplicitNewSessionCarriesSelectedBotId() async throws {
        let api = BotRecordingAPI()
        let store = CopilotStore(api: api)
        store.selectedBotId = "bot-1"
        await store.newSession(agentKind: "pi", scope: .chat)
        let sent = await api.recordedBotIds()
        XCTAssertEqual(sent, ["bot-1"], "newSession 显式建会话同样带收件人槽")
        XCTAssertEqual(store.currentSessionId, "created-1")
        // 服务端回执未改 bot_id → 槽位保持
        XCTAssertEqual(store.selectedBotId, "bot-1")
    }

    // MARK: - 切会话回填（会话自己的绑定）

    @MainActor
    func testSelectingSessionFillsSelectedBotFromSessionAndBareSessionClearsIt() async throws {
        let api = BotRecordingAPI(sessions: [
            AgentSession(sessionId: "S-bot", title: "带 Bot", botId: "bot-A", origin: "chat"),
            AgentSession(sessionId: "S-bare", title: "裸会话", botId: "", origin: "chat"),
            AgentSession(sessionId: "S-nil", title: "旧服务端", botId: nil, origin: "chat"),
        ])
        let store = CopilotStore(api: api)
        await store.loadSessions()

        await store.selectSession("S-bot")
        XCTAssertEqual(store.selectedBotId, "bot-A", "切到已绑 Bot 的会话：由会话自己的 bot_id 回填")

        await store.selectSession("S-bare")
        XCTAssertNil(store.selectedBotId, "裸会话 bot_id 为空串 → 槽位 nil")

        await store.selectSession("S-bot")
        XCTAssertEqual(store.selectedBotId, "bot-A")

        await store.selectSession("S-nil")
        XCTAssertNil(store.selectedBotId)
    }

    @MainActor
    func testBeginSelectionFillsBotBeforeHistoryCompletes() async throws {
        let api = BotRecordingAPI(sessions: [
            AgentSession(sessionId: "A", title: "A", botId: "bot-pre", origin: "chat"),
        ])
        let store = CopilotStore(api: api)
        await store.loadSessions()
        // 不发 await：beginSelection 同步阶段就应从列表缓存回填收件人（避免切会话瞬间胶囊闪空）
        let loading = store.beginSelection("A")
        XCTAssertEqual(store.selectedBotId, "bot-pre")
        await loading?.value
        XCTAssertEqual(store.selectedBotId, "bot-pre")
    }

    @MainActor
    func testSelectingExistingSessionDoesNotSendNewSessionRequest() async throws {
        let api = BotRecordingAPI(sessions: [
            AgentSession(sessionId: "A", title: "A", botId: "bot-A", origin: "chat"),
        ])
        let store = CopilotStore(api: api)
        await store.loadSessions()
        await store.selectSession("A")
        store.setDraftText("继续问", for: store.draftOwner)
        let task = try XCTUnwrap(store.submit(store.intent()))
        try await until("流已打开") { await api.hasOpenStream() }
        await api.finishStreamWithDone()
        await task.value
        let sent = await api.recordedBotIds()
        XCTAssertTrue(sent.isEmpty, "已建会话不再调 createSession（后端 bot_id 只在建会话时生效）")
        XCTAssertEqual(store.currentSessionId, "A")
        XCTAssertEqual(store.selectedBotId, "bot-A")
    }

    // MARK: - 提交时冻结：建会话在途改槽不污染本轮

    @MainActor
    func testCreationBotIsFrozenAtSubmitTimeDespiteLaterSlotChange() async throws {
        let api = BotRecordingAPI()
        let store = CopilotStore(api: api)
        store.selectedBotId = "bot-first"
        let gate = RequestGate()
        await api.setCreateGate(gate)
        let owner = store.draftOwner
        store.setDraftText("首问", for: owner)
        let task = try XCTUnwrap(store.submit(store.intent()))
        try await until("建会话在途") { await gate.suspended }

        // 在途期间用户换收件人 / 开新稿——在途这一轮仍必须按 bot-first 建会话
        store.selectedBotId = "bot-second"
        store.startDraft(scope: .chat)
        await gate.release()
        try await until("流已打开") { await api.hasOpenStream() }
        let sent = await api.recordedBotIds()
        XCTAssertEqual(sent, ["bot-first"], "冻结于提交那一刻：在途改槽/切新稿不能让本轮换个人建会话")
        await api.finishStreamWithDone()
        await task.value
    }

    // MARK: - 旧三参 mock 兼容

    @MainActor
    func testLegacyThreeArgAPIReceivesCreationViaFallbackWithoutBot() async throws {
        let api = LegacyThreeArgAPI()
        let store = CopilotStore(api: api)
        store.selectedBotId = "bot-ignored-by-legacy-mock"
        await store.newSession(agentKind: "pi", scope: .chat)
        // 协议扩展的运行时降级：旧 mock 不实现四参也能建会话（不炸、不丢调用）
        let calls = await api.createdCalls
        XCTAssertEqual(calls, 1)
        XCTAssertEqual(store.currentSessionId, "legacy-1")
    }

    // MARK: - 删除当前会话清槽

    @MainActor
    func testDeletingCurrentBoundSessionClearsSelectedBot() async throws {
        let api = BotRecordingAPI(sessions: [
            AgentSession(sessionId: "S-bot", title: "带 Bot", botId: "bot-A", origin: "chat"),
        ])
        let store = CopilotStore(api: api)
        await store.loadSessions()
        await store.selectSession("S-bot")
        XCTAssertEqual(store.selectedBotId, "bot-A")
        await store.deleteSession("S-bot")
        XCTAssertNil(store.currentSessionId)
        XCTAssertNil(store.selectedBotId, "删除当前会话后回到新的本地稿：收件人槽清回 nil")
    }

    // MARK: - 会话头 Bot 名（ChatHeaderBar 纯函数）

    func testHeaderBotNameLookup() {
        let bots = [
            AgentBotSummary(botId: "b-1", name: "合同审查专家", agentKind: "pi"),
            AgentBotSummary(botId: "b-2", name: "  ", agentKind: "pi"),
        ]
        XCTAssertEqual(ChatHeaderBar.boundBotName(botId: "b-1", bots: bots), "合同审查专家")
        // 清单未到 / Bot 已删 / 空名：不编名字、不显示 chip
        XCTAssertNil(ChatHeaderBar.boundBotName(botId: "b-missing", bots: bots))
        XCTAssertNil(ChatHeaderBar.boundBotName(botId: "", bots: bots))
        XCTAssertNil(ChatHeaderBar.boundBotName(botId: "   ", bots: bots))
        XCTAssertNil(ChatHeaderBar.boundBotName(botId: nil, bots: bots))
        XCTAssertNil(ChatHeaderBar.boundBotName(botId: "b-2", bots: bots), "空白名字不显示")
    }
}
