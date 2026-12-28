import AppKit
import Foundation
import XCTest
import FachuanKit

/// 无锁隔离的可变测试盒（仅在本 `@MainActor` 测试内读写）。
private final class Box<Value>: @unchecked Sendable {
    var value: Value
    init(_ value: Value) { self.value = value }
}

/// 可控假传输：记录建会话 / 发送 / abort，按测试预设产出 SSE 帧并可挂起流。
private final class FakeQuickAskTransport: @unchecked Sendable {
    private let lock = NSLock()
    private var createdTitles: [String] = []
    private var createdScopes: [SessionScope] = []
    private var sent: [(sessionId: String, message: String, agents: [AgentSpec], key: String)] = []
    private var abortedSessions: [String] = []
    private var createFailures: [Error] = []
    private var sendFailures: [Error] = []
    private var sessionID = "qs-session-1"
    private var frames: [SSEFrame] = []
    private var hangAfterFrames = false
    private var continuation: AsyncThrowingStream<SSEFrame, Error>.Continuation?
    private var terminated = false

    var transport: QuickAskTransport {
        QuickAskTransport(
            createSession: { [self] title, scope in try self.recordCreate(title: title, scope: scope) },
            sendMessage: { [self] id, message, agents, key in
                try self.recordSend(sessionId: id, message: message, agents: agents, key: key)
            },
            abort: { [self] id in self.lock.withLock { self.abortedSessions.append(id) } }
        )
    }

    func setFrames(_ frames: [SSEFrame]) { lock.withLock { self.frames = frames } }
    func setHangAfterFrames(_ hang: Bool) { lock.withLock { hangAfterFrames = hang } }
    func failNextCreate(_ error: Error) { lock.withLock { createFailures.append(error) } }
    func failNextSend(_ error: Error) { lock.withLock { sendFailures.append(error) } }

    var createdCount: Int { lock.withLock { createdTitles.count } }
    var createdTitle: String? { lock.withLock { createdTitles.last } }
    var createdScope: SessionScope? { lock.withLock { createdScopes.last } }
    var sentCount: Int { lock.withLock { sent.count } }
    var lastMessage: String? { lock.withLock { sent.last?.message } }
    var lastAgents: [AgentSpec] { lock.withLock { sent.last?.agents ?? [] } }
    var allKeys: [String] { lock.withLock { sent.map(\.key) } }
    var aborted: [String] { lock.withLock { abortedSessions } }
    var wasTerminated: Bool { lock.withLock { terminated } }

    private func recordCreate(title: String, scope: SessionScope) throws -> AgentSession {
        let outcome: (Error?, String) = lock.withLock {
            createdTitles.append(title)
            createdScopes.append(scope)
            let failure: Error? = createFailures.isEmpty ? nil : createFailures.removeFirst()
            return (failure, sessionID)
        }
        if let error = outcome.0 { throw error }
        return AgentSession(sessionId: outcome.1, title: title)
    }

    private func recordSend(
        sessionId: String, message: String, agents: [AgentSpec], key: String
    ) throws -> AsyncThrowingStream<SSEFrame, Error> {
        let outcome: (Error?, [SSEFrame], Bool) = lock.withLock {
            sent.append((sessionId, message, agents, key))
            let failure: Error? = sendFailures.isEmpty ? nil : sendFailures.removeFirst()
            return (failure, frames, hangAfterFrames)
        }
        if let error = outcome.0 { throw error }
        let snapshot = outcome.1
        let hang = outcome.2
        return AsyncThrowingStream { [weak self] continuation in
            for frame in snapshot { continuation.yield(frame) }
            guard hang, let self else {
                continuation.finish()
                return
            }
            self.lock.withLock { self.continuation = continuation }
            continuation.onTermination = { [weak self] _ in
                guard let self else { return }
                self.lock.withLock { self.terminated = true }
            }
        }
    }
}

/// MAC-05：`⌥Space` 原地流式审阅悬浮舱（独立 `QuickAskSessionController` 会话投影）+
/// 4 条语义化 `NSServices` 右键动作。
///
/// 不启动真实 NSPanel / 不走网络：流式状态机用注入的 `QuickAskTransport` 假实现驱动，
/// 服务入口用纯门禁/分发断言，另加源码守卫钉住两段式尺寸、快捷键、门禁与 4 条 NSServices。
@MainActor
final class QuickAskStreamingTests: XCTestCase {
    private func frame(_ type: String, content: String? = nil, message: String? = nil) -> SSEFrame {
        var event = AgentStreamEvent(type: type)
        event.content = content
        event.message = message
        return SSEFrame(event: event)
    }

    private func waitFor(timeout: Duration = .seconds(3), _ condition: @MainActor () async -> Bool) async throws {
        let end = ContinuousClock.now + timeout
        while !(await condition()) {
            if ContinuousClock.now >= end { throw URLError(.timedOut) }
            try await Task.sleep(for: .milliseconds(5))
        }
    }

    private func isFailed(_ session: QuickAskSessionController) -> Bool {
        if case .failed = session.phase { return true }
        return false
    }

    // MARK: - 1. 原地流式状态机（独立会话投影）

    func testSubmitStreamsDeltasInPlaceAndProducesResultWithLabels() async throws {
        let fake = FakeQuickAskTransport()
        fake.setFrames([frame("delta", content: "风险一："), frame("delta", content: "付款条件不明。"), frame("done")])
        let session = QuickAskSessionController(transport: fake.transport)
        XCTAssertFalse(session.isExpanded)
        XCTAssertFalse(session.canCopy)
        let scope = SessionScope(kind: .caseGroup, refId: 42, title: "示例买卖合同纠纷")
        let agents = [AgentSpec(kind: "pi", model: "demo-model", thinkingLevel: "high")]
        let accepted = session.submit(text: "  请审查第 8 条  ", scope: scope, model: "demo-model", thinking: "high", agents: agents)
        XCTAssertTrue(accepted)
        XCTAssertTrue(session.isExpanded, "提交后立即进入展开态（580×440）")
        try await waitFor { session.phase == .result }

        XCTAssertEqual(session.streamedText, "风险一：付款条件不明。")
        XCTAssertEqual(session.sessionId, "qs-session-1")
        XCTAssertEqual(session.attachedScopeLabel, "示例买卖合同纠纷", "顶栏归属胶囊取吸附案件标题")
        XCTAssertEqual(session.modelLabel, "demo-model")
        XCTAssertEqual(session.thinkingLabel, "深度思考")
        XCTAssertEqual(session.submittedText, "请审查第 8 条")
        XCTAssertTrue(session.canCopy)
        XCTAssertTrue(session.canOpenInMain)
        XCTAssertEqual(fake.createdCount, 1)
        XCTAssertEqual(fake.createdTitle, "速问：请审查第 8 条", "会话标题截断首行，不写整段条款")
        XCTAssertEqual(fake.createdScope?.kind, .caseGroup)
        XCTAssertEqual(fake.createdScope?.refId, 42)
        XCTAssertEqual(fake.lastMessage, "请审查第 8 条")
        XCTAssertEqual(fake.lastAgents, agents)
        XCTAssertFalse(fake.allKeys.first?.isEmpty ?? true)
    }

    func testSubmitRejectedByPrivacyGateNeverTouchesTransportOrKeepsBuffer() {
        let fake = FakeQuickAskTransport()
        let allowed = Box(false)
        let session = QuickAskSessionController(transport: fake.transport, canUseQuickAskProvider: { allowed.value })
        XCTAssertFalse(session.submit(text: "机密条款问题", agents: []))
        XCTAssertEqual(session.phase, .idle)
        XCTAssertEqual(session.streamedText, "")
        XCTAssertNil(session.sessionId)
        XCTAssertFalse(session.isExpanded)
        XCTAssertEqual(fake.createdCount, 0, "C-12：门禁为假绝不发起建会话")
        XCTAssertEqual(fake.sentCount, 0, "C-12：门禁为假绝不发起发送请求")
    }

    func testConcurrentSlotLimitBlocksAndRetryRecoversAfterSlotFrees() async throws {
        let fake = FakeQuickAskTransport()
        fake.setFrames([frame("delta", content: "结论"), frame("done")])
        let active = Box(QuickAskSessionController.maxConcurrent)
        let session = QuickAskSessionController(transport: fake.transport, activeRunCountProvider: { active.value })
        XCTAssertFalse(session.submit(text: "请审查第 3 条", agents: []))
        guard case .failed(let message) = session.phase else {
            XCTFail("槽位满应进入 failed 态")
            return
        }
        XCTAssertTrue(message.contains("上限"), "槽位满必须明确阻断而不是静默取消旧流")
        XCTAssertTrue(session.isExpanded)
        XCTAssertTrue(session.canRetry)
        XCTAssertEqual(fake.createdCount, 0)
        active.value = QuickAskSessionController.maxConcurrent - 1
        XCTAssertTrue(session.retry())
        try await waitFor { session.phase == .result }
        XCTAssertEqual(session.streamedText, "结论")
        XCTAssertEqual(fake.createdCount, 1)
    }

    func testRetryAfterCreateFailureCreatesNewSessionAndRecovers() async throws {
        let fake = FakeQuickAskTransport()
        fake.setFrames([frame("delta", content: "已恢复"), frame("done")])
        fake.failNextCreate(FachuanAPIError.network("模拟断网"))
        let session = QuickAskSessionController(transport: fake.transport)
        XCTAssertTrue(session.submit(text: "请审查第 9 条", agents: [AgentSpec(kind: "pi")]))
        try await waitFor { isFailed(session) }
        XCTAssertEqual(fake.createdCount, 1)
        XCTAssertEqual(fake.sentCount, 0)
        XCTAssertTrue(session.canRetry)
        XCTAssertFalse(session.canOpenInMain)
        XCTAssertTrue(session.retry())
        try await waitFor { session.phase == .result }
        XCTAssertEqual(session.streamedText, "已恢复")
        XCTAssertEqual(session.sessionId, "qs-session-1")
        XCTAssertEqual(fake.createdCount, 2, "建会话失败后重试会重新建会话")
        XCTAssertEqual(fake.sentCount, 1)
    }

    func testRetryAfterSendFailureReusesSessionAndIdempotencyKey() async throws {
        let fake = FakeQuickAskTransport()
        fake.setFrames([frame("delta", content: "改写完成"), frame("done")])
        fake.failNextSend(FachuanAPIError.http(status: 500, body: ""))
        let session = QuickAskSessionController(transport: fake.transport)
        XCTAssertTrue(session.submit(text: "请改写第 4 条", agents: [AgentSpec(kind: "pi")]))
        try await waitFor { isFailed(session) }
        XCTAssertEqual(session.sessionId, "qs-session-1", "建会话成功后即使发送失败也保留 sessionId")
        XCTAssertTrue(session.retry())
        try await waitFor { session.phase == .result }
        XCTAssertEqual(session.streamedText, "改写完成")
        XCTAssertEqual(fake.createdCount, 1, "已建会话复用同一 sessionId")
        XCTAssertEqual(fake.allKeys.count, 2)
        XCTAssertEqual(fake.allKeys[0], fake.allKeys[1], "SSE 尚未打开前的失败复用同一幂等键，防重复落库")
    }

    func testStreamErrorEventFailsAndRetryOpensFreshTurnKey() async throws {
        let fake = FakeQuickAskTransport()
        fake.setFrames([frame("delta", content: "半截"), frame("error", message: "模型服务暂不可用")])
        let session = QuickAskSessionController(transport: fake.transport)
        XCTAssertTrue(session.submit(text: "请改写第 4 条", agents: [AgentSpec(kind: "pi")]))
        try await waitFor { isFailed(session) }
        XCTAssertEqual(session.lastError, "模型服务暂不可用")
        XCTAssertTrue(session.isExpanded)
        fake.setFrames([frame("delta", content: "改写完成"), frame("done")])
        XCTAssertTrue(session.retry())
        try await waitFor { session.phase == .result }
        XCTAssertEqual(session.streamedText, "改写完成")
        XCTAssertEqual(fake.allKeys.count, 2)
        XCTAssertNotEqual(fake.allKeys[0], fake.allKeys[1], "已打开过 SSE 的回答重试开新一轮，不复用旧幂等键")
    }

    func testCancelMidStreamKeepsPartialTextAndAbortsRemote() async throws {
        let fake = FakeQuickAskTransport()
        fake.setFrames([frame("delta", content: "部分结论")])
        fake.setHangAfterFrames(true)
        let session = QuickAskSessionController(transport: fake.transport)
        XCTAssertTrue(session.submit(text: "请审查第 5 条", agents: []))
        try await waitFor { session.streamedText == "部分结论" }
        session.cancel()
        XCTAssertEqual(session.phase, .result, "已有部分正文时取消保留为可复制结果")
        XCTAssertEqual(session.streamedText, "部分结论")
        try await waitFor { fake.aborted == ["qs-session-1"] }
        try await waitFor { fake.wasTerminated }
    }

    func testCancelWithoutTextReturnsToIdleAndCollapses() async throws {
        let fake = FakeQuickAskTransport()
        fake.setHangAfterFrames(true)
        let session = QuickAskSessionController(transport: fake.transport)
        XCTAssertTrue(session.submit(text: "请审查第 6 条", agents: []))
        session.cancel()
        XCTAssertEqual(session.phase, .idle)
        XCTAssertFalse(session.isExpanded)
        try await Task.sleep(for: .milliseconds(20))
        XCTAssertEqual(session.phase, .idle)
        XCTAssertEqual(session.streamedText, "")
        XCTAssertEqual(fake.createdCount, 0, "取消后任务不得再发起建会话/请求")
    }

    func testResetForPrivacyLockDestroysStreamBufferAndSensitiveState() async throws {
        let fake = FakeQuickAskTransport()
        fake.setFrames([frame("delta", content: "机密条款分析结果")])
        fake.setHangAfterFrames(true)
        let session = QuickAskSessionController(transport: fake.transport)
        let scope = SessionScope(kind: .caseGroup, refId: 7, title: "示例案件")
        XCTAssertTrue(session.submit(text: "请审查第 10 条", scope: scope, model: "demo-model", thinking: "high", agents: []))
        try await waitFor { session.streamedText == "机密条款分析结果" }
        session.togglePinned()
        XCTAssertTrue(session.isPinned)
        session.resetForPrivacyLock()
        XCTAssertEqual(session.phase, .idle)
        XCTAssertEqual(session.streamedText, "")
        XCTAssertEqual(session.submittedText, "")
        XCTAssertNil(session.sessionId)
        XCTAssertNil(session.lastError)
        XCTAssertEqual(session.attachedScopeLabel, "通用对话", "案名等归属标签一并清除")
        XCTAssertEqual(session.modelLabel, "")
        XCTAssertEqual(session.thinkingLabel, "")
        XCTAssertFalse(session.isPinned)
        XCTAssertFalse(session.isExpanded)
        XCTAssertFalse(session.canRetry)
        XCTAssertFalse(session.retry(), "隐私清零后不保留可重试的提问原文")
        try await waitFor { fake.wasTerminated }
        try await Task.sleep(for: .milliseconds(30))
        XCTAssertEqual(session.streamedText, "", "被取消的流不得再写回内存缓冲")
        XCTAssertTrue(fake.aborted.isEmpty, "隐私锁路径只清内存与取消任务，不额外发 abort 请求")
    }

    func testOpenInMainRequiresResultAndPrivacyGate() async throws {
        let fake = FakeQuickAskTransport()
        fake.setFrames([frame("delta", content: "结论"), frame("done")])
        let gate = Box(true)
        let session = QuickAskSessionController(transport: fake.transport, canUseQuickAskProvider: { gate.value })
        let handed = Box<[String]>([])
        session.onOpenInMain = { handed.value.append($0) }
        XCTAssertFalse(session.openInMain(), "尚无 sessionId 不可交回主窗")
        XCTAssertTrue(session.submit(text: "请审查第 2 条", agents: []))
        try await waitFor { session.phase == .result }
        XCTAssertTrue(session.openInMain())
        XCTAssertEqual(handed.value, ["qs-session-1"], "⌘⇧O 把 sessionId 交回主窗")
        gate.value = false
        XCTAssertFalse(session.openInMain(), "隐私门禁失效时禁止交回主窗")
        XCTAssertEqual(handed.value, ["qs-session-1"])
    }

    // MARK: - 2. 纯策略（对齐 CopilotStore 同源口径）

    func testCopyPolicyCleansFencedAnswerAndTrimsWhitespace() {
        XCTAssertEqual(QuickAskCopyPolicy.cleaned("  结论正文 \n"), "结论正文")
        XCTAssertEqual(QuickAskCopyPolicy.cleaned("```\n改写后的条款\n```"), "改写后的条款")
        XCTAssertEqual(QuickAskCopyPolicy.cleaned("```markdown\n改写后的条款\n```"), "改写后的条款")
        XCTAssertEqual(QuickAskCopyPolicy.cleaned("前言\n```\n代码\n```\n后记"), "前言\n```\n代码\n```\n后记")
        XCTAssertEqual(QuickAskCopyPolicy.cleaned("```\n未闭合"), "```\n未闭合")
        XCTAssertEqual(QuickAskCopyPolicy.cleaned("  \n"), "")
    }

    func testScopeAgentLabelPoliciesMirrorCopilotStore() {
        XCTAssertEqual(QuickAskSessionController.maxConcurrent, 3, "与 RunRegistry.maxConcurrent 同口径")
        XCTAssertEqual(QuickAskSessionController.resolvedScope(.chat), .chat)
        let filled = QuickAskSessionController.resolvedScope(SessionScope(kind: .caseGroup, refId: 12))
        XCTAssertEqual(filled.title, "案件 #12", "空标题按业务类型补「案件 #id」")
        let contract = QuickAskSessionController.resolvedScope(SessionScope(kind: .contract, refId: 5, title: " 示例合同 "))
        XCTAssertEqual(contract.title, " 示例合同 ", "已有标题不覆盖")
        XCTAssertEqual(QuickAskSessionController.scopeLabel(for: .chat), "通用对话")
        XCTAssertEqual(QuickAskSessionController.scopeLabel(for: contract), "示例合同")
        XCTAssertEqual(QuickAskSessionController.scopeLabel(for: SessionScope(kind: .contract, refId: 5)), "合同 #5")
        XCTAssertEqual(QuickAskSessionController.scopeLabel(for: SessionScope(kind: .caseGroup, refId: 9)), "案件 #9")
        XCTAssertEqual(QuickAskSessionController.modelLabel(for: "   "), "默认模型")
        XCTAssertEqual(QuickAskSessionController.modelLabel(for: " demo-model "), "demo-model")
        XCTAssertEqual(QuickAskSessionController.thinkingLabel(for: "HIGH"), "深度思考")
        XCTAssertEqual(QuickAskSessionController.thinkingLabel(for: "off"), "关闭思考")
        XCTAssertEqual(QuickAskSessionController.thinkingLabel(for: ""), "默认思考")
        XCTAssertEqual(QuickAskSessionController.thinkingLabel(for: "unknown"), "默认思考")

        let lanes = [AgentSpec(kind: "a"), AgentSpec(kind: "b")]
        XCTAssertEqual(QuickAskSessionController.agentSpecs(selectedAgents: lanes, backend: "pi", model: "m", thinking: "high"), lanes, "多栏选择优先")
        XCTAssertEqual(QuickAskSessionController.agentSpecs(selectedAgents: [], backend: "pi", model: nil, thinking: ""), [AgentSpec(kind: "pi", model: nil, thinkingLevel: nil)])
        XCTAssertEqual(QuickAskSessionController.agentSpecs(selectedAgents: [], backend: "pi", model: " m ", thinking: "high"), [AgentSpec(kind: "pi", model: "m", thinkingLevel: "high")])
        XCTAssertEqual(QuickAskSessionController.agentSpecs(selectedAgents: [], backend: nil, model: "m", thinking: "high"), [])
        XCTAssertEqual(QuickAskSessionController.sessionTitle(for: "第一行\n第二行"), "速问：第一行")
        XCTAssertEqual(QuickAskSessionController.sessionTitle(for: "  \n第二行"), "速问")
        let long = String(repeating: "长", count: 30)
        XCTAssertEqual(QuickAskSessionController.sessionTitle(for: long), "速问：" + String(repeating: "长", count: 20))
    }

    // MARK: - 3. NSServices 四动作（门禁 / 分发 / 载荷）

    func testServiceKindsGateAndDelivery() {
        XCTAssertEqual(QuickAskServiceKind.allCases.count, 4)
        let titles = ["发送到法穿SI Copilot 审阅", "法穿：审查选中条款风险", "法穿：改写为我方有利条款", "法穿：解析法院送达短信"]
        XCTAssertEqual(QuickAskServiceKind.allCases.map(\.menuTitle), titles)
        let messages = ["handleFachuanService", "handleFachuanClauseRiskService", "handleFachuanRewriteClauseService", "handleFachuanCourtSmsService"]
        XCTAssertEqual(QuickAskServiceKind.allCases.map(\.messageName), messages)
        XCTAssertEqual(QuickAskServiceKind.review.prompt(for: "  条款原文 "), "条款原文")
        XCTAssertTrue(QuickAskServiceKind.clauseRisk.prompt(for: "条款原文").hasPrefix("请审查以下条款的法律风险"))
        XCTAssertTrue(QuickAskServiceKind.clauseRisk.prompt(for: "条款原文").contains("条款原文"))
        XCTAssertTrue(QuickAskServiceKind.rewriteClause.prompt(for: "条款原文").hasPrefix("请将以下条款改写为对我方有利的表述"))
        XCTAssertTrue(QuickAskServiceKind.courtSms.prompt(for: "条款原文").hasPrefix("请解析以下法院送达短信的关键信息"))

        XCTAssertTrue(QuickAskServiceGate.allows(canUseQuickAsk: true, isPrivacyShielded: false))
        XCTAssertFalse(QuickAskServiceGate.allows(canUseQuickAsk: false, isPrivacyShielded: false))
        XCTAssertFalse(QuickAskServiceGate.allows(canUseQuickAsk: true, isPrivacyShielded: true), "遮罩时服务入口必须拒绝")

        let originalCan = FachuanServiceAccess.canUseQuickAsk
        let originalShield = FachuanServiceAccess.isPrivacyShielded
        let originalDeliver = FachuanServiceAccess.deliver
        defer {
            FachuanServiceAccess.canUseQuickAsk = originalCan
            FachuanServiceAccess.isPrivacyShielded = originalShield
            FachuanServiceAccess.deliver = originalDeliver
        }
        let delivered = Box<[(QuickAskServiceKind, String)]>([])
        FachuanServiceAccess.deliver = { delivered.value.append(($0, $1)) }
        FachuanServiceAccess.canUseQuickAsk = { false }
        FachuanServiceAccess.isPrivacyShielded = { false }
        XCTAssertFalse(FachuanServiceAccess.submit(kind: .clauseRisk, text: "条款"), "未登录/不可用门禁拒绝")
        XCTAssertTrue(delivered.value.isEmpty)

        FachuanServiceAccess.canUseQuickAsk = { true }
        FachuanServiceAccess.isPrivacyShielded = { true }
        XCTAssertFalse(FachuanServiceAccess.submit(kind: .clauseRisk, text: "条款"), "隐私遮罩门禁拒绝")
        XCTAssertTrue(delivered.value.isEmpty)

        FachuanServiceAccess.isPrivacyShielded = { false }
        XCTAssertFalse(FachuanServiceAccess.submit(kind: .clauseRisk, text: "  "), "空白文本不投递")
        XCTAssertTrue(FachuanServiceAccess.submit(kind: .rewriteClause, text: "  原条款  "))
        XCTAssertEqual(delivered.value.first?.0, .rewriteClause)
        XCTAssertEqual(delivered.value.first?.1, "原条款", "投递前裁掉首尾空白")
    }

    func testPasteboardPayloadReadsTextAndRejectsBlank() {
        let pasteboard = NSPasteboard.withUniqueName()
        _ = pasteboard.clearContents()
        XCTAssertNil(FachuanServicePayload.read(from: pasteboard).text)
        XCTAssertNil(QuickAskClipboard.text(from: pasteboard))

        _ = pasteboard.clearContents()
        _ = pasteboard.setString("  法穿：审查第 8 条  ", forType: .string)
        XCTAssertEqual(FachuanServicePayload.read(from: pasteboard).text, "法穿：审查第 8 条")
        XCTAssertEqual(QuickAskClipboard.text(from: pasteboard), "法穿：审查第 8 条")

        _ = pasteboard.clearContents()
        _ = pasteboard.setString("   \n", forType: .string)
        XCTAssertNil(FachuanServicePayload.read(from: pasteboard).text, "空白载荷按无文本处理")
    }

    // MARK: - 4. 源码守卫（两段式尺寸 / 快捷键 / 隐私清零 / 4 条 NSServices）

    private var appleRoot: URL {
        URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
    }

    private func source(_ relativePath: String) throws -> String {
        try String(contentsOf: appleRoot.appendingPathComponent(relativePath), encoding: .utf8)
    }

    func testPanelControllerImplementsTwoStageAnimatedResize() throws {
        XCTAssertEqual(QuickAskPanelMetrics.width, 580)
        XCTAssertEqual(QuickAskPanelMetrics.collapsedHeight, 176)
        XCTAssertEqual(QuickAskPanelMetrics.expandedHeight, 440)
        let sessionSource = try source("Apps/macOS/QuickAskSessionController.swift")
        XCTAssertTrue(sessionSource.contains("static let collapsedHeight: CGFloat = 176"))
        XCTAssertTrue(sessionSource.contains("static let expandedHeight: CGFloat = 440"))

        let panel = try source("Apps/macOS/QuickAskPanelController.swift")
        XCTAssertTrue(panel.contains("QuickAskPanelMetrics.collapsedSize"))
        XCTAssertTrue(panel.contains("QuickAskPanelMetrics.expandedSize"))
        XCTAssertTrue(panel.contains("func resizePanel(expanded: Bool)"), "两段式高度切换入口")
        XCTAssertTrue(panel.contains("NSAnimationContext.runAnimationGroup"), "NSPanel 平滑动画增高")
        XCTAssertTrue(panel.contains("accessibilityDisplayShouldReduceMotion"), "遵循减少动态效果")
        XCTAssertTrue(panel.contains("hosting.sizingOptions = []"), "面板高度由两段式真源控制")
        XCTAssertTrue(panel.contains("QuickAskResultView(session: session, onCopy: { copyAnswer() })"), "⌘↩ 后不关闭面板")

        XCTAssertTrue(panel.contains("session.resetForPrivacyLock()"), "锁屏瞬间销毁流缓冲")
        XCTAssertTrue(panel.contains("session?.resetForPrivacyLock()"), "收起面板清空流缓冲")
    }

    func testResultViewDeclaresCopyRetryOpenShortcutsAndPinToggle() throws {
        let session = try source("Apps/macOS/QuickAskSessionController.swift")
        XCTAssertTrue(session.contains(".keyboardShortcut(\"c\", modifiers: .command)"), "⌘C 复制并收起")
        XCTAssertTrue(session.contains(".keyboardShortcut(\"r\", modifiers: .command)"), "⌘R 重试")
        XCTAssertTrue(session.contains(".keyboardShortcut(\"o\", modifiers: [.command, .shift])"), "⌘⇧O 主窗打开")
        XCTAssertTrue(session.contains("QuickAskCopyPolicy.cleaned("), "复制纯净结论 / 改写结论")
        XCTAssertTrue(session.contains("func resetForPrivacyLock()"))
        XCTAssertTrue(session.contains("func adoptContext("))

        let panel = try source("Apps/macOS/QuickAskPanelController.swift")
        XCTAssertTrue(panel.contains("keyboardShortcut(.return, modifiers: .command)"))
        XCTAssertTrue(panel.contains("session.togglePinned()"), "顶栏图钉按钮")
        XCTAssertTrue(panel.contains("onPinChange"))
        XCTAssertTrue(panel.contains("hidesOnDeactivate"), "图钉切换 hidesOnDeactivate")
        XCTAssertTrue(panel.contains("guard !QuickAskPanelController.shared.isPinned else { return }"), "钉住时 resignKey 不收起")
        XCTAssertTrue(panel.contains("func presentService(_ kind: QuickAskServiceKind, text: String, model: AppModel)"))
        XCTAssertTrue(panel.contains("guard model.canUseQuickAsk else"), "NSServices 与热键同源门禁")
        XCTAssertTrue(panel.contains("openQuickAskRecentSession(sessionId)"), "⌘⇧O 把 sessionId 交回主窗")
    }

    func testInfoPlistAndServicesProviderDeclareFourLegalServices() throws {
        let plist = try source("Apps/macOS/Info.plist")
        let provider = try source("Apps/macOS/ServicesProvider.swift")
        for kind in QuickAskServiceKind.allCases {
            XCTAssertTrue(plist.contains("<string>\(kind.messageName)</string>"), "Info.plist 缺 \(kind.messageName)")
            XCTAssertTrue(plist.contains("<string>\(kind.menuTitle)</string>"), "Info.plist 菜单标题不一致：\(kind.menuTitle)")
            XCTAssertTrue(provider.contains("@objc func \(kind.messageName)("), "ServicesProvider 缺 \(kind.messageName) 实现")
            XCTAssertTrue(provider.contains("case .\(kind.rawValue)"), "menuTitle 分支缺 \(kind.rawValue)")
        }
        let lower = try XCTUnwrap(plist.range(of: "<key>NSServices</key>"))
        let upper = try XCTUnwrap(plist.range(of: "<key>SUFeedURL</key>"))
        let block = String(plist[lower.lowerBound..<upper.lowerBound])
        XCTAssertEqual(block.components(separatedBy: "<string>$(EXECUTABLE_NAME)</string>").count - 1, 4, "4 条 NSServices 均指向 $(EXECUTABLE_NAME) 端口")
        XCTAssertTrue(provider.contains("guard FachuanServiceAccess.allowsServiceRequests else { return }"))
        XCTAssertTrue(provider.contains("FachuanServiceAccess.submit(kind: kind, text: text)"))
        XCTAssertTrue(provider.contains("QuickAskServiceGate.allows(canUseQuickAsk: canUseQuickAsk(), isPrivacyShielded: isPrivacyShielded())"))
    }

    func testFirstShowAppliesStealthShieldBeforeOrderFrontAndPinPolarity() throws {
        let panel = try source("Apps/macOS/QuickAskPanelController.swift")
        XCTAssertTrue(panel.contains("targetPanel.hidesOnDeactivate = !newSession.isPinned"), "未钉住失焦收起、钉住保持显示")
        XCTAssertFalse(panel.contains("hidesOnDeactivate = newSession.isPinned"), "禁止置顶布尔取反")
        let applyIdx = try XCTUnwrap(panel.range(of: "ScreenShareStealthController.shared.applyToAllWindows()"))
        let orderIdx = try XCTUnwrap(panel.range(of: "targetPanel.orderFrontRegardless()"))
        XCTAssertLessThan(applyIdx.lowerBound, orderIdx.lowerBound, "隐身护盾须先于 orderFrontRegardless 施加")
    }

    func testPanelControllerWiresStreamingSessionWithoutInlineIngest() throws {
        let panel = try source("Apps/macOS/QuickAskPanelController.swift")
        XCTAssertTrue(panel.contains("QuickAskSessionController("))
        XCTAssertTrue(panel.contains("QuickAskTransport(api: api)"))
        XCTAssertTrue(panel.contains("LiveCopilotAPI("), "复用与主窗同一登录凭据构建 LiveCopilotAPI")
        XCTAssertTrue(panel.contains("canUseQuickAskProvider: { [weak model] in model?.canUseQuickAsk == true }"))
        XCTAssertTrue(panel.contains("activeRunCountProvider: { [weak model] in model?.store?.activeRunCount ?? 0 }"))
        XCTAssertTrue(panel.contains("func submit(model: AppModel, text: String, serviceKind: QuickAskServiceKind? = nil)"))
        XCTAssertTrue(panel.contains("onSubmit: { [weak self] text in self?.submit(model: model, text: text) }"))
        XCTAssertTrue(panel.contains("guard accepted || current.isExpanded else"), "提交瞬间门禁失效立刻收起")
        XCTAssertFalse(panel.contains("model.ingestEcosystemPrompt"), "⌘↩ 不得再走旧主窗内联入口")
    }
}
