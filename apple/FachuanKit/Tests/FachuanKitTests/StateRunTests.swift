import XCTest
@testable import FachuanKit

@MainActor
final class StateRunTests: XCTestCase {
    private let scope = SessionScope(kind: .caseGroup, refId: 1, title: "设备采购")
    private let quote = SelectionQuote(kind: "case", ownerId: 1, subpath: "甲.pdf", name: "甲.pdf", text: "仅签收")
    private let files = [
        OutgoingAttachment(filename: "甲.pdf", mime: "application/pdf", data: Data([1])),
        OutgoingAttachment(filename: "乙.pdf", mime: "application/pdf", data: Data([2])),
    ]
    private let prefix = AgentHistoryMessage(messageId: 1, role: "user", content: "旧历史")

    private func api(empty: Bool = false) -> MockCopilotAPI {
        MockCopilotAPI(sessions: empty ? [] : [
            AgentSession(sessionId: "A", origin: "case", caseId: 1, scopeName: scope.title),
            AgentSession(sessionId: "B", origin: "chat"),
        ], history: [:], pendingApprovals: [], pendingQuestions: [])
    }

    private func event(_ type: String, _ configure: (inout AgentStreamEvent) -> Void = { _ in }) -> AgentStreamEvent {
        var result = AgentStreamEvent(type: type)
        configure(&result)
        return result
    }

    private func until(_ label: String, _ condition: @MainActor () async -> Bool) async throws {
        let end = ContinuousClock.now + .seconds(2)
        while !(await condition()) {
            if ContinuousClock.now >= end { throw SendIssue("等待超时：\(label)") }
            try await Task.sleep(for: .milliseconds(2))
        }
    }

    private func finish(_ mock: MockCopilotAPI, id: Int = 8) async {
        await mock.yield(event("delta") { $0.content = "完成" })
        await mock.yield(event("done") { $0.messageId = id })
        await mock.finishStream()
    }

    private func begin(_ mock: MockCopilotAPI, _ store: CopilotStore, text: String = "核对") async throws -> Task<Void, Never> {
        let count = await mock.sentCalls.count
        store.setDraftText(text, for: store.draftOwner)
        let original = try XCTUnwrap(store.submit(store.intent()))
        try await until("发出：\(text)") { await mock.sentCalls.count == count + 1 }
        return original
    }

    func testR04LateCreationOnlyBindsItsOwnLocalDraft() async throws {
        let mock = api(), store = CopilotStore(api: mock)
        await store.selectSession("A")
        store.startDraft(scope: scope)
        store.setDraftText("属于新会话", for: store.draftOwner)
        let gate = await mock.pauseNext(.create)
        let task = try XCTUnwrap(store.submit(store.intent()))
        try await until("等待创建") { await gate.suspended }
        store.setDraftText("新会话的下一稿", for: store.draftOwner)
        await store.selectSession("B")
        let owner = store.draftOwner
        store.setDraftText("B 的草稿", for: owner)
        await gate.release()
        try await until("隐身的首发") { await mock.sentCalls.count == 1 }
        // A4 后续：不同会话可以并发回答，未到并发上限时不阻断 B；迟到回执仍不得改写 B 的选择与草稿。
        XCTAssertNil(store.runStatus, "并发槽未满时，别的会话在跑不应阻断当前会话")
        XCTAssertNotNil(store.preview(store.intent()), "B 可以并发发送")
        await finish(mock)
        await task.value
        XCTAssertEqual(store.draftOwner, owner)
        XCTAssertEqual(store.draft.text, "B 的草稿")
        XCTAssertTrue(store.messages.isEmpty)
        let trace = await mock.trace
        XCTAssertEqual(trace, ["create", "send:created-3"])
        await store.selectSession("created-3")
        XCTAssertEqual(store.draft.text, "新会话的下一稿")
        XCTAssertEqual(store.messages.map(\.content), ["属于新会话", "完成"])
    }

    func testR04CreationRequiresFreshActiveReceiptWithExactBusinessScope() async {
        let receipts = [
            AgentSession(sessionId: "A", origin: "case", caseId: 1),
            AgentSession(sessionId: "new", origin: "case", caseId: 2),
            AgentSession(sessionId: "new", origin: "task", caseId: 1),
            AgentSession(sessionId: "new", status: "archived", origin: "case", caseId: 1),
            AgentSession(sessionId: " ", origin: "case", caseId: 1),
        ]
        for receipt in receipts {
            let mock = api(), store = CopilotStore(api: mock)
            await store.selectSession("A")
            store.startDraft(scope: scope)
            let key = store.selection.key
            await mock.setCreateResponse(receipt)
            store.setDraftText("不能发错", for: store.draftOwner)
            store.addAttachments(files, for: store.draftOwner)
            await store.submit(store.intent())?.value
            let trace = await mock.trace
            XCTAssertEqual(trace, ["create"])
            XCTAssertEqual(store.selection.key, key)
            XCTAssertEqual(store.draft.text, "不能发错")
            XCTAssertEqual(store.draft.attachments.count, 2)
            XCTAssertTrue(store.runStatus?.needsCreationDecision == true)
        }
    }

    func testR04FirstSendBindsExactlyOnceBeforeUploadAndPreservesNextEditor() async throws {
        let mock = api(empty: true), store = CopilotStore(api: mock)
        store.startDraft(scope: scope)
        store.setDraftText("首问", for: store.draftOwner)
        store.addAttachments([files[0]], for: store.draftOwner)
        let gate = await mock.pauseNext(.create)
        let preview = try XCTUnwrap(store.preview(store.intent()))
        let task = try XCTUnwrap(store.confirm(preview))
        XCTAssertNil(store.confirm(preview))
        try await until("建会话") { await gate.suspended }
        store.setDraftText("下一稿", for: store.draftOwner)
        XCTAssertNil(store.submit(store.intent()))
        await gate.release()
        try await until("真正发送") { await mock.sentCalls.count == 1 }
        let trace = await mock.trace, scopes = await mock.createdScopes, sent = await mock.sentCalls
        XCTAssertEqual(trace, ["create", "upload:created-1:甲.pdf", "send:created-1"])
        XCTAssertEqual(scopes, [scope])
        XCTAssertEqual(sent.first?.idempotencyKey, preview.idempotencyKey)
        XCTAssertTrue(sent.first?.message.contains("case_id=1") == true)
        XCTAssertEqual(store.currentSessionId, "created-1")
        XCTAssertEqual(store.draft.key, store.selection.key)
        await finish(mock)
        await task.value
        XCTAssertEqual(store.draft.text, "下一稿")
        XCTAssertTrue(store.recoverableSends.isEmpty && store.otherLocalDrafts.isEmpty)
    }

    func testR04EmptyAccountQuickPromptGoesToANewChatOnce() async throws {
        let mock = api(empty: true), store = CopilotStore(api: mock)
        let owner = store.draftOwner
        store.quickPrompt("开始", for: owner)
        store.quickPrompt("开始", for: owner)
        try await until("快捷卡首发") { await mock.sentCalls.count == 1 }
        let trace = await mock.trace, scopes = await mock.createdScopes
        XCTAssertEqual(trace, ["create", "send:created-1"])
        XCTAssertEqual(scopes, [.chat])
        await finish(mock)
        try await until("结束") { !store.isStreaming }
        XCTAssertEqual(store.messages.first?.content, "开始")
    }

    func testR04LostCreateResponseRefreshesListButNeverClaimsByTitle() async {
        let mock = api(), store = CopilotStore(api: mock)
        await store.selectSession("A")
        store.startDraft(scope: scope)
        let key = store.selection.key
        await mock.loseNextCreation()
        store.setDraftText("首发", for: store.draftOwner)
        await store.submit(store.intent())?.value
        XCTAssertEqual(store.draft.text, "首发")
        XCTAssertEqual(store.selection.key, key)
        XCTAssertTrue(store.sessions.contains { $0.sessionId == "created-3" })
        XCTAssertTrue(store.errorMessage?.contains("核对") == true)
        XCTAssertNil(store.submit(store.intent()))
        let calls = await mock.trace
        XCTAssertEqual(calls, ["create"])
    }

    func testR05SecondFileFailsAndRetryOnlyUploadsTheMissingItem() async throws {
        let mock = api(), store = CopilotStore(api: mock)
        await store.selectSession("A")
        store.setDraftText("对比", for: store.draftOwner)
        store.addAttachments(files, for: store.draftOwner)
        store.setPendingQuote(quote)
        await mock.failUpload(number: 2)
        let preview = try XCTUnwrap(store.preview(store.intent()))
        await store.confirm(preview)?.value
        XCTAssertEqual(store.draft.quote, quote)
        XCTAssertEqual(store.draft.text, "对比")
        XCTAssertEqual(store.draft.attachments.map(\.id), files.map(\.id))
        XCTAssertTrue(store.messages.isEmpty)
        let retry = try XCTUnwrap(store.submit(store.intent()))
        try await until("补传") { await mock.sentCalls.count == 1 }
        let trace = await mock.trace, calls = await mock.sentCalls
        XCTAssertEqual(trace, ["upload:A:甲.pdf", "upload:A:乙.pdf", "upload:A:乙.pdf", "send:A"])
        XCTAssertEqual(calls.first?.idempotencyKey, preview.idempotencyKey)
        XCTAssertTrue(calls.first?.message.contains("attachment_id=receipt-1") == true)
        XCTAssertTrue(calls.first?.message.contains("attachment_id=receipt-3") == true)
        await finish(mock)
        await retry.value
    }

    func testR05FirstUploadFailureWithNewEditorRetriesOnlyMissingFilesInCreatedSession() async throws {
        let mock = api(empty: true), store = CopilotStore(api: mock)
        store.startDraft(scope: scope)
        store.setDraftText("第一稿", for: store.draftOwner)
        store.addAttachments(files, for: store.draftOwner)
        store.setPendingQuote(quote)
        await mock.failUpload(number: 2)
        let gate = await mock.pauseNext(.upload)
        let original = try XCTUnwrap(store.submit(store.intent()))
        try await until("创建后上传") { await gate.suspended }
        let next = store.draftOwner
        store.setDraftText("用户的新稿", for: next)
        await gate.release()
        await original.value
        let status = try XCTUnwrap(store.runStatus)
        XCTAssertEqual(status.files.map(\.state), [.uploaded, .failed])
        XCTAssertTrue(status.canRetry)
        XCTAssertEqual(store.recoverableSends.first?.draft.quote, quote)
        let retry = try XCTUnwrap(store.retrySend(status.id, for: next))
        XCTAssertNil(store.retrySend(status.id, for: next))
        try await until("补传后发出") { await mock.sentCalls.count == 1 }
        let trace = await mock.trace
        XCTAssertEqual(trace, ["create", "upload:created-1:甲.pdf", "upload:created-1:乙.pdf", "upload:created-1:乙.pdf", "send:created-1"])
        await finish(mock)
        await retry.value
        XCTAssertEqual(store.draftOwner, next)
        XCTAssertEqual(store.draft.text, "用户的新稿")
        XCTAssertTrue(store.recoverableSends.isEmpty)
    }

    func testR05AmbiguousDeliveryRetryIsIdenticalDespiteNewDraftAndModel() async throws {
        let mock = api(), store = CopilotStore(api: mock)
        await store.selectSession("A")
        store.selectedModel = "test-model"
        store.selectedThinkingLevel = "high"
        store.addAttachments([files[0]], for: store.draftOwner)
        store.setPendingQuote(quote)
        let send = try await begin(mock, store)
        let next = store.draftOwner
        store.setDraftText("下一段", for: next)
        store.selectedModel = "other-model"
        await mock.finishStream(throwing: .network("未收到首帧"))
        await send.value
        let status = try XCTUnwrap(store.runStatus)
        let retry = try XCTUnwrap(store.retrySend(status.id, for: next))
        XCTAssertNil(store.retrySend(status.id, for: next))
        try await until("同次请求") { await mock.sentCalls.count == 2 }
        let calls = await mock.sentCalls, uploads = await mock.uploadCalls
        XCTAssertEqual(calls[0], calls[1])
        XCTAssertEqual(calls[0].agents, [AgentSpec(kind: "pi", model: "test-model", thinkingLevel: "high")])
        XCTAssertNotNil(UUID(uuidString: calls[1].idempotencyKey))
        XCTAssertFalse(calls[1].message.contains("下一段"))
        XCTAssertEqual(uploads.count, 1)
        await finish(mock)
        await retry.value
        XCTAssertEqual(store.draftOwner, next)
        XCTAssertEqual(store.draft.text, "下一段")
        XCTAssertEqual(store.messages.filter { $0.role == .user }.count, 1)
        XCTAssertTrue(store.recoverableSends.isEmpty)
    }

    func testR05EditingRecoveredDraftUsesNewKeyAndNeverReusesSameNamedFile() async throws {
        let mock = api(), store = CopilotStore(api: mock)
        await store.selectSession("A")
        store.addAttachments([files[0]], for: store.draftOwner)
        let send = try await begin(mock, store)
        await mock.finishStream()
        await send.value
        let original = try XCTUnwrap(store.recoverableSends.first)
        let oldStatus = try XCTUnwrap(store.runStatus)
        store.restoreSend(original.id, for: store.draftOwner)
        var replacement = files[0]
        replacement.data = Data([77])
        store.removeAttachment(id: replacement.id, for: store.draftOwner)
        store.addAttachments([replacement], for: store.draftOwner)
        XCTAssertNil(store.retrySend(oldStatus.id, for: store.draftOwner))
        let another = try await begin(mock, store, text: "已编辑")
        let calls = await mock.sentCalls, uploads = await mock.uploadCalls
        XCTAssertNotEqual(calls[0].idempotencyKey, calls[1].idempotencyKey)
        XCTAssertEqual(uploads.map(\.data), [files[0].data, replacement.data])
        await finish(mock)
        await another.value
    }

    func testR06DuplicateAndToolFailureAllowChecksButNoSecondExecution() async throws {
        for code in ["duplicate_message", "tool_error"] {
            let mock = api(), store = CopilotStore(api: mock)
            await store.selectSession("A")
            let send = try await begin(mock, store)
            if code == "tool_error" { await mock.yield(event("tool_call") { $0.toolCallId = "tool" }) }
            await mock.yield(event("error") { $0.code = code }, id: 4)
            if code == "tool_error" { await mock.yield(event("done") { $0.messageId = 8; $0.finishReason = "error" }) }
            await mock.finishStream()
            await send.value
            let status = try XCTUnwrap(store.runStatus)
            XCTAssertFalse(status.canRetry)
            XCTAssertNil(store.retrySend(status.id, for: store.draftOwner))
            let historyGate = await mock.pauseNext(.history)
            let request = try XCTUnwrap(store.synchronize(status.id, for: store.draftOwner))
            try await until("手动检查") { await historyGate.suspended }
            XCTAssertNil(store.synchronize(status.id, for: store.draftOwner))
            await historyGate.release()
            await request.value
            let calls = await mock.sentCalls, history = await mock.historyCalls
            XCTAssertEqual(calls.count, 1)
            XCTAssertEqual(history, ["A", "A", "A"])
            XCTAssertEqual(store.recoverableSends.count, 1)
            XCTAssertTrue(store.messages.last?.streaming == false)
            if code == "duplicate_message" { XCTAssertTrue(store.errorMessage?.contains("已提交") == true) }
        }
    }

    func testR06RateLimitHonorsBothWireKeysAndAllowsOnlyExplicitSameKeyRetry() async throws {
        for key in ["retry_after_seconds", "retry_after"] {
            let mock = api(), store = CopilotStore(api: mock)
            await store.selectSession("A")
            let send = try await begin(mock, store)
            await mock.yield(event("error") { $0.code = "rate_limited"; $0.detail = [key: .int(30)] })
            await mock.finishStream()
            await send.value
            let status = try XCTUnwrap(store.runStatus)
            XCTAssertTrue(status.canRetry)
            XCTAssertGreaterThan(try XCTUnwrap(status.retryAfter).timeIntervalSinceNow, 25)
            XCTAssertNil(store.retrySend(status.id, for: store.draftOwner))
            let before = await mock.sentCalls
            XCTAssertEqual(before.count, 1)
            store.runtime.turn?.retryAfter = .distantPast
            let retried = try XCTUnwrap(store.retrySend(status.id, for: store.draftOwner))
            try await until("冷却后才重试") { await mock.sentCalls.count == 2 }
            let after = await mock.sentCalls
            XCTAssertEqual(after.first, after.last)
            await finish(mock)
            await retried.value
        }
    }

    func testR06FirstFrameFailureOrEmptyEOFChecksHistoryAndPendingWithoutPostingAgain() async throws {
        for failure: FachuanAPIError? in [nil, .network("首帧未到")] {
            let mock = api(), store = CopilotStore(api: mock)
            await store.selectSession("A")
            store.setDraftText("请检查", for: store.draftOwner)
            let send = try XCTUnwrap(store.submit(store.intent()))
            try await until("发出") { await mock.sentCalls.count == 1 }
            await mock.finishStream(throwing: failure)
            await send.value
            let history = await mock.historyCalls, replay = await mock.replayCalls
            let calls = await mock.sentCalls, pending = await mock.pendingCalls
            XCTAssertGreaterThanOrEqual(history.count, 2)
            XCTAssertGreaterThanOrEqual(pending, 2)
            XCTAssertTrue(replay.isEmpty)
            XCTAssertEqual(calls.count, 1)
            XCTAssertEqual(store.recoverableSends.map(\.text), ["请检查"])
            XCTAssertNotNil(store.errorMessage)
        }
    }

    func testR08StopInFlightBlocksNextMessageAndDeduplicatesAbort() async throws {
        let mock = api(), store = CopilotStore(api: mock)
        await store.selectSession("A")
        let gate = await mock.pauseNext(.abort)
        store.send(text: "第一轮")
        try await until("首轮发出") { await mock.sentCalls.count == 1 }
        store.stop()
        store.stop()
        try await until("停止请求") { await gate.suspended }
        store.setDraftText("下一轮", for: store.draftOwner)
        XCTAssertNil(store.submit(store.intent()))
        await gate.release()
        try await until("核对历史") { await mock.historyCalls.count > 1 }
        let stopCalls = await mock.abortCalls, calls = await mock.sentCalls
        XCTAssertEqual(stopCalls, ["A"])
        XCTAssertEqual(calls.count, 1)
        XCTAssertEqual(store.draft.text, "下一轮")
        await mock.finishStream()
    }

    func testR08StopDuringUploadOnlyCancelsLocalWork() async throws {
        let mock = api(), store = CopilotStore(api: mock)
        await store.selectSession("A")
        let gate = await mock.pauseNext(.upload)
        store.setDraftText("还没发", for: store.draftOwner)
        store.addAttachments(files, for: store.draftOwner)
        let task = try XCTUnwrap(store.submit(store.intent()))
        try await until("上传中") { await gate.suspended }
        XCTAssertEqual(store.runStatus?.files.map(\.state), [.uploading, .waiting])
        store.stop()
        store.stop()
        await gate.release()
        await task.value
        let trace = await mock.trace, aborts = await mock.abortCalls
        XCTAssertEqual(trace, ["upload:A:甲.pdf"])
        XCTAssertTrue(aborts.isEmpty)
        XCTAssertEqual(store.draft.text, "还没发")
        XCTAssertEqual(store.draft.attachments.map(\.id), files.map(\.id))
        XCTAssertTrue(store.messages.isEmpty)
    }

    func testR08NotRunningAndUnknownAbortBothCheckHistoryButOnlyUnknownKeepsLock() async throws {
        for unknown in [true, false] {
            let mock = api(), store = CopilotStore(api: mock)
            await store.selectSession("A")
            await mock.setAbortError(unknown ? .network("超时") : .http(status: 409, body: ""))
            _ = try await begin(mock, store)
            await mock.yield(event("meta") { $0.runId = "original" }, id: 1)
            try await until("首帧") { store.lastEventId == 1 }
            store.stop()
            store.stop()
            try await until("停止后对账") { store.runs.active == nil }
            let status = try XCTUnwrap(store.runStatus)
            XCTAssertEqual(status.blocksSend, unknown)
            store.setDraftText("下一轮", for: store.draftOwner)
            if unknown {
                XCTAssertNil(store.preview(store.intent()))
                let gate = await mock.pauseNext(.history)
                let sync = try XCTUnwrap(store.synchronize(status.id, for: store.draftOwner))
                try await until("核对停止结果") { await gate.suspended }
                XCTAssertNil(store.preview(store.intent()))
                await gate.release()
                await sync.value
                XCTAssertNil(store.preview(store.intent()))
                await mock.setReplay([event("done") { $0.runId = "original"; $0.finishReason = "cancelled" }])
                await store.synchronize(status.id, for: store.draftOwner)?.value
            }
            XCTAssertNotNil(store.preview(store.intent()))
            let aborts = await mock.abortCalls, history = await mock.historyCalls
            XCTAssertEqual(aborts, ["A"])
            XCTAssertEqual(history.count, unknown ? 4 : 2)
            XCTAssertEqual(store.draft.text, "下一轮")
        }
    }

    func testR09ReplayDoesNotRebillReplayUIOrReviveAnsweredCardsAndKeepsStableID() async throws {
        let mock = api(), store = CopilotStore(api: mock)
        await store.selectSession("A")
        let send = try await begin(mock, store)
        let anchor = store.messages.last?.id
        let frames = [
            event("meta") { $0.runId = "this-run" },
            event("approval_request") { $0.approvalId = "p" },
            event("question_request") { $0.questionId = "q"; $0.questions = [QuestionSpec(id: "choice", question: "选哪项？")] },
            event("ui_action") { $0.callId = "open"; $0.action = "ui_copilot_open" },
            event("ui_snapshot_request") { $0.requestId = "snapshot" },
            event("usage") { $0.inputTokens = 7 },
            event("delta") { $0.content = "部分" },
        ]
        for (i, frame) in frames.enumerated() { await mock.yield(frame, id: i + 1) }
        try await until("待办和正文") { store.lastEventId == 7 }
        await store.approve(try XCTUnwrap(store.approvals.first), approved: false)
        await store.answer(question: try XCTUnwrap(store.questions.first), answers: [], skipped: true)
        let done = event("done") { $0.runId = "this-run"; $0.messageId = 12 }
        await mock.setReplay(frames + [done, done])
        await mock.setHistory([
            AgentHistoryMessage(messageId: 11, role: "user", content: "核对"),
            AgentHistoryMessage(messageId: 12, role: "assistant", content: "部分及其余说明"),
        ], for: "A")
        await mock.finishStream(throwing: .network("断开"))
        await send.value
        let approvals = await mock.approvalCalls, answers = await mock.answerCalls
        let actions = await mock.uiActionResultCalls, snapshots = await mock.uiSnapshotCalls
        XCTAssertEqual(approvals.map(\.approvalId), ["p"])
        XCTAssertEqual(answers.map(\.questionId), ["q"])
        XCTAssertEqual(actions.map(\.callId), ["open"])
        XCTAssertEqual(snapshots, ["snapshot"])
        XCTAssertTrue(store.approvals.isEmpty && store.questions.isEmpty)
        XCTAssertEqual(store.turnInputTokens, 7)
        XCTAssertEqual(store.lastEventId, 7)
        let rows = store.messages.filter { $0.role == .assistant }
        XCTAssertEqual(rows.map(\.content), ["部分及其余说明"])
        XCTAssertEqual(rows.first?.id, anchor)
        XCTAssertTrue(rows.first?.truncated == false && rows.first?.failed == false)
        XCTAssertTrue(store.recoverableSends.isEmpty)
        XCTAssertNil(store.runStatus)
    }

    func testR09MissingBodyHasFiniteBackoffThenManualReadOnlySync() async throws {
        let mock = api(), store = CopilotStore(api: mock)
        await store.selectSession("A")
        let send = try await begin(mock, store)
        let anchor = store.messages.last?.id
        await mock.yield(event("delta") { $0.content = "半截" }, id: 7)
        await mock.setReplay([event("done") { $0.messageId = 9 }])
        await mock.finishStream()
        await send.value
        let status = try XCTUnwrap(store.runStatus)
        let reads = await mock.historyCalls
        XCTAssertEqual(reads.count, 4)
        XCTAssertTrue(status.canSync && !status.canRetry && status.title.contains("结果同步中"))
        XCTAssertTrue(store.messages.last?.truncated == true)
        await mock.setHistory([AgentHistoryMessage(messageId: 9, role: "assistant", content: "完整回答")], for: "A")
        await store.synchronize(status.id, for: store.draftOwner)?.value
        XCTAssertNil(store.runStatus)
        XCTAssertEqual(store.messages.last?.id, anchor)
        XCTAssertEqual(store.messages.last?.content, "完整回答")
        XCTAssertTrue(store.recoverableSends.isEmpty)
        let calls = await mock.sentCalls, cursors = await mock.replayCalls
        XCTAssertEqual(calls.count, 1)
        XCTAssertEqual(cursors, [7])
    }

    func testR09StaleReplayCannotFinishOrBillAnotherSession() async throws {
        let mock = api(), store = CopilotStore(api: mock)
        await store.selectSession("A")
        let gate = await mock.pauseNext(.replay)
        let original = try await begin(mock, store)
        await mock.yield(event("delta") { $0.content = "半截" }, id: 9)
        await mock.setReplay([event("usage") { $0.inputTokens = 88 }, event("done") { $0.messageId = 10 }])
        await mock.setHistory([AgentHistoryMessage(messageId: 10, role: "assistant", content: "完整")], for: "A")
        await mock.finishStream()
        try await until("旧对账") { await gate.suspended }
        await store.selectSession("B")
        let next = try await begin(mock, store, text: "只在 B")
        await mock.yield(event("usage") { $0.inputTokens = 2 }, id: 1)
        try await until("新用量") { store.turnInputTokens == 2 }
        await gate.release()
        await original.value
        XCTAssertTrue(store.isStreaming)
        XCTAssertEqual(store.lastEventId, 1)
        XCTAssertEqual(store.turnInputTokens, 2)
        XCTAssertEqual(store.messages.map(\.content), ["只在 B", ""])
        await finish(mock)
        await next.value
        await store.selectSession("A")
        XCTAssertEqual(store.messages.last?.content, "完整")
    }

    func testR09OldPrefixCannotEraseNewRoundOrItsPartialAnswer() async throws {
        let mock = api(), store = CopilotStore(api: mock)
        await mock.setHistory([prefix], for: "A")
        await store.selectSession("A")
        store.setDraftText("新提问", for: store.draftOwner)
        let send = try XCTUnwrap(store.submit(store.intent()))
        let ids = store.messages.map(\.id)
        try await until("发送") { await mock.sentCalls.count == 1 }
        await mock.yield(event("delta") { $0.content = "半截" }, id: 6)
        await mock.finishStream(throwing: .network("断线"))
        await send.value
        XCTAssertEqual(store.messages.map(\.id), ids)
        XCTAssertEqual(store.messages.map(\.content), ["旧历史", "新提问", "半截"])
        XCTAssertTrue(store.messages.last?.truncated == true)
        let cursors = await mock.replayCalls
        XCTAssertEqual(cursors, [6])
        await store.selectSession("B")
        XCTAssertTrue(store.messages.isEmpty)
        await store.selectSession("A")
        XCTAssertEqual(store.messages.map(\.id), ids)
    }

    // MARK: - A4 后续：不同会话有上限并发

    func testConcurrentDifferentSessionsStreamInParallelAndIsolateEvents() async throws {
        let mock = MockCopilotAPI(sessions: [
            AgentSession(sessionId: "A", origin: "case", caseId: 1, scopeName: "设备采购"),
            AgentSession(sessionId: "B", origin: "case", caseId: 2, scopeName: "仓库租赁"),
            AgentSession(sessionId: "C", origin: "contract", contractId: 3, scopeName: "委托"),
            AgentSession(sessionId: "D", origin: "case", caseId: 4, scopeName: "第四个案件"),
        ], history: [:], pendingApprovals: [], pendingQuestions: [])
        let store = CopilotStore(api: mock)
        await store.selectSession("A")
        store.send(text: "甲案问题")
        try await until("A 发出") { await mock.sentCalls.count == 1 }

        // 切到 B：A 仍流动，B 可以并发发送
        await store.selectSession("B")
        XCTAssertFalse(store.isStreaming, "切会话只换投影，不把 A 的流算到 B")
        store.send(text: "乙案问题")
        try await until("B 发出") { await mock.sentCalls.count == 2 }

        // 切到 C：同一会话内仍单活；不同会话可再开一槽
        await store.selectSession("C")
        store.send(text: "丙案问题")
        try await until("C 发出") { await mock.sentCalls.count == 3 }
        XCTAssertEqual(store.runs.activeCount, 3)

        // 第四会话超出上限：明确阻断且不发请求
        await store.selectSession("D")
        store.setDraftText("丁案问题", for: store.draftOwner)
        XCTAssertNil(store.submit(store.intent()))
        XCTAssertNil(store.preview(store.intent()))
        XCTAssertTrue(store.errorMessage?.contains("最多同时 3 个会话") == true)
        let sentWhileFull = await mock.sentCalls.count
        XCTAssertEqual(sentWhileFull, 3)
        store.dismissError()

        // 事件按会话隔离：给 A 的 delta 只写进 A，不污染当前 D
        await mock.yield(event("delta") { $0.content = "甲案回答" }, session: "A")
        await mock.yield(event("done") { $0.messageId = 101 }, session: "A")
        await mock.finishStream(session: "A")
        try await until("A 结束") { store.runs.activeCount == 2 }
        XCTAssertTrue(store.messages.isEmpty, "当前在 D，不应看到 A 的任何消息")

        // 释放一槽后 D 可发送
        XCTAssertNotNil(store.preview(store.intent()))
        let dTask = try XCTUnwrap(store.submit(store.intent()))
        try await until("D 发出") { await mock.sentCalls.count == 4 }

        // 切回 A：已完成的回答原样保留
        await store.selectSession("A")
        XCTAssertEqual(store.messages.map(\.content), ["甲案问题", "甲案回答"])
        XCTAssertEqual(store.messages.last?.serverId, 101)

        // 结束剩余流
        await mock.yield(event("done") { $0.messageId = 102 }, session: "B")
        await mock.finishStream(session: "B")
        await mock.yield(event("done") { $0.messageId = 103 }, session: "C")
        await mock.finishStream(session: "C")
        await mock.yield(event("done") { $0.messageId = 104 }, session: "D")
        await mock.finishStream(session: "D")
        await dTask.value
        try await until("全部结束") { store.runs.activeCount == 0 }
        await store.selectSession("B")
        XCTAssertEqual(store.messages.last?.serverId, 102)
    }

    func testConcurrentStopAbortsOnlyTargetSessionAndFreesSlot() async throws {
        let mock = MockCopilotAPI(sessions: [
            AgentSession(sessionId: "A", origin: "case", caseId: 1, scopeName: "设备采购"),
            AgentSession(sessionId: "B", origin: "case", caseId: 2, scopeName: "仓库租赁"),
        ], history: [:], pendingApprovals: [], pendingQuestions: [])
        let store = CopilotStore(api: mock)
        await store.selectSession("A")
        store.send(text: "甲案")
        try await until("A 发出") { await mock.sentCalls.count == 1 }
        await store.selectSession("B")
        store.send(text: "乙案")
        try await until("B 发出") { await mock.sentCalls.count == 2 }
        XCTAssertEqual(store.runs.activeCount, 2)

        // 停止 B 只向 B 发 abort，A 不受影响
        store.stop()
        try await until("B abort") { await mock.abortCalls.count == 1 }
        let abortCalls = await mock.abortCalls
        XCTAssertEqual(abortCalls, ["B"])
        try await until("B 释放") { store.runs.activeCount == 1 }
        await store.selectSession("A")
        XCTAssertTrue(store.isStreaming, "停止 B 不应取消 A 的流")
        XCTAssertEqual(store.runs.activeCount, 1)
        await mock.finishStream(session: "A")
    }

    func testR10RejectsForeignOrPreviouslyDisplayedDoneBeforeBinding() async throws {
        let mock = api(), store = CopilotStore(api: mock)
        await mock.setHistory([AgentHistoryMessage(messageId: 3, role: "assistant", content: "上一轮")], for: "A")
        await store.selectSession("A")
        let send = try await begin(mock, store)
        await mock.yield(event("meta") { $0.runId = "this-run" }, id: 2)
        await mock.yield(event("done") { $0.sessionId = "B"; $0.messageId = 8 }, id: 20)
        await mock.yield(event("done") { $0.runId = "other-run"; $0.messageId = 7 }, id: 21)
        await mock.yield(event("done") { $0.messageId = 3 }, id: 22)
        await mock.yield(event("delta") { $0.content = "本轮" })
        await mock.yield(event("done") { $0.runId = "this-run"; $0.messageId = 6 }, id: 6)
        await mock.finishStream()
        await send.value
        XCTAssertEqual(store.messages.compactMap(\.serverId), [3, 6])
        XCTAssertEqual(store.messages.first?.content, "上一轮")
        XCTAssertEqual(store.messages.last?.content, "本轮")
        XCTAssertEqual(store.lastEventId, 6)
    }

    func testR10PartialLaneFailureReplayOnlySettlesMatchingLane() async throws {
        let mock = api(), store = CopilotStore(api: mock)
        await store.selectSession("A")
        store.selectedAgents = [AgentSpec(kind: "left"), AgentSpec(kind: "right")]
        let send = try await begin(mock, store)
        await mock.yield(event("delta") { $0.agent = "left"; $0.runId = "L"; $0.content = "左" }, id: 5)
        await mock.yield(event("error") { $0.agent = "right"; $0.runId = "R"; $0.message = "本栏不可用" }, id: 6)
        await mock.setReplay([
            event("done") { $0.agent = "left"; $0.runId = "R"; $0.messageId = 11 },
            event("done") { $0.agent = "right"; $0.runId = "R"; $0.finishReason = "degraded" },
            event("done") { $0.agent = "left"; $0.runId = "L"; $0.messageId = 12; $0.finishReason = "degraded" },
        ])
        await mock.setHistory([AgentHistoryMessage(messageId: 12, role: "assistant", content: "左已完成", agentKind: "left")], for: "A")
        await mock.finishStream()
        await send.value
        let lanes = store.messages.filter { $0.role == .assistant }
        XCTAssertEqual(lanes.map(\.content), ["左已完成", ""])
        XCTAssertEqual(lanes.map(\.failed), [false, true])
        XCTAssertEqual(lanes.compactMap(\.serverId), [12])
        XCTAssertEqual(store.lastEventId, 6)
        XCTAssertTrue(store.runStatus?.canSync == true && store.runStatus?.canRetry == false)
        XCTAssertFalse(store.runStatus?.title.contains("后台") == true)
        XCTAssertEqual(store.recoverableSends.count, 1)
    }

    func testR10ExplicitlyReducedLaneListIsDegradedNotAnInfiniteWait() async throws {
        let mock = api(), store = CopilotStore(api: mock)
        await store.selectSession("A")
        store.selectedAgents = [AgentSpec(kind: "left"), AgentSpec(kind: "right")]
        let send = try await begin(mock, store)
        await mock.yield(event("activity") { $0.agent = "left"; $0.status = "degraded" })
        await mock.yield(event("delta") { $0.agent = "left"; $0.content = "主答" })
        await mock.yield(event("done") { $0.agent = "left"; $0.agents = ["left"]; $0.finishReason = "ok"; $0.messageId = 15 })
        await mock.finishStream()
        await send.value
        XCTAssertEqual(store.messages.filter { $0.role == .assistant }.map(\.content), ["主答"])
        XCTAssertTrue(store.runStatus?.title.contains("降级") == true)
        XCTAssertTrue(store.recoverableSends.isEmpty)
    }

    func testR10RegenerationFailurePreservesOldAnswerThenOnlyConfirmedTargetChanges() async throws {
        let mock = api(), store = CopilotStore(api: mock)
        let old = AgentHistoryMessage(messageId: 10, role: "assistant", content: "原答", agentKind: "pi")
        let sibling = AgentHistoryMessage(messageId: 11, role: "assistant", content: "另一栏", agentKind: "other")
        await mock.setHistory([old, sibling], for: "A")
        await store.selectSession("A")
        let ids = store.messages.map(\.id)
        store.setDraftText("下一问", for: store.draftOwner)
        store.regenerate(fromMessageId: 10, mode: .regenerate)
        let first = try XCTUnwrap(store.runtime.turn?.task)
        try await until("第一次重生成") { await mock.regenerated.count == 1 }
        await mock.yield(event("usage") { $0.inputTokens = 7 })
        await mock.yield(event("error") { $0.message = "失败" }, id: 40)
        await mock.finishStream()
        await first.value
        XCTAssertEqual(store.messages.map(\.content), ["原答", "另一栏"])
        XCTAssertEqual(store.messages.map(\.id), ids)
        XCTAssertEqual(store.turnInputTokens, 7)
        store.regenerate(fromMessageId: 10, mode: .regenerate)
        let second = try XCTUnwrap(store.runtime.turn?.task)
        XCTAssertEqual(store.lastEventId, 0)
        XCTAssertEqual(store.turnInputTokens, 0)
        try await until("第二次重生成") { await mock.regenerated.count == 2 }
        await mock.yield(event("meta") { $0.runId = "regenerated" }, id: 1)
        await mock.setReplay([event("done") { $0.runId = "regenerated"; $0.messageId = 12 }])
        await mock.setHistory([sibling, AgentHistoryMessage(messageId: 12, role: "assistant", content: "新答", agentKind: "pi")], for: "A")
        await mock.finishStream(throwing: .network("落库后断开"))
        await second.value
        XCTAssertEqual(store.messages.map(\.content), ["新答", "另一栏"])
        XCTAssertEqual(store.messages.map(\.id), ids)
        XCTAssertEqual(store.messages.compactMap(\.serverId), [12, 11])
        XCTAssertEqual(store.draft.text, "下一问")
        await mock.setHistory([old, sibling], for: "A")
        await store.selectSession("A")
        XCTAssertEqual(store.messages.map(\.content), ["新答", "另一栏"])
    }

    // MARK: - D1 多答绝不在发前静默截断

    func testD1SixAgentsAreBlockedBeforeSendInsteadOfSilentlyPrefixingFive() async {
        let mock = api(), store = CopilotStore(api: mock)
        await store.selectSession("A")
        store.selectedAgents = [
            AgentSpec(kind: "a"), AgentSpec(kind: "b"), AgentSpec(kind: "c"),
            AgentSpec(kind: "d"), AgentSpec(kind: "e"), AgentSpec(kind: "f"),
        ]
        store.setDraftText("六栏", for: store.draftOwner)

        XCTAssertEqual(store.agentSpecs.count, 6, "agentSpecs 不得静默 prefix(5)")
        XCTAssertNil(store.preview(store.intent()))
        XCTAssertNil(store.submit(store.intent()))
        XCTAssertEqual(store.draft.text, "六栏", "被拦后草稿必须保留")
        XCTAssertTrue(store.errorMessage?.contains("最多同时选择 5 栏") == true)
        let trace = await mock.trace, sent = await mock.sentCalls
        XCTAssertTrue(trace.isEmpty && sent.isEmpty)
    }

    func testD1FiveAgentsStillAllowedAndDuplicateKindsStillBlocked() async throws {
        let mock = api(), store = CopilotStore(api: mock)
        await store.selectSession("A")
        let five = [
            AgentSpec(kind: "a"), AgentSpec(kind: "b"), AgentSpec(kind: "c"),
            AgentSpec(kind: "d"), AgentSpec(kind: "e"),
        ]
        store.selectedAgents = five
        store.setDraftText("五栏", for: store.draftOwner)
        let send = try XCTUnwrap(store.submit(store.intent()))
        try await until("五栏发出") { await mock.sentCalls.count == 1 }
        let sentCalls = await mock.sentCalls
        let call = try XCTUnwrap(sentCalls.first)
        XCTAssertEqual(call.agents.map(\.kind), ["a", "b", "c", "d", "e"])
        XCTAssertEqual(store.messages.filter { $0.role == .assistant }.count, 5)
        await mock.yield(event("done") { $0.agent = "a" })
        await mock.yield(event("done") { $0.agent = "b" })
        await mock.yield(event("done") { $0.agent = "c" })
        await mock.yield(event("done") { $0.agent = "d" })
        await mock.yield(event("done") { $0.agent = "e" })
        await mock.finishStream()
        await send.value

        store.selectedAgents = [AgentSpec(kind: "pi"), AgentSpec(kind: "pi")]
        store.setDraftText("重复", for: store.draftOwner)
        XCTAssertNil(store.submit(store.intent()))
        XCTAssertTrue(store.errorMessage?.contains("不同") == true)
        // 重复 kind 绝不能走到 RunRegistry 的 bubbles 字典构造而触发崩溃。
        XCTAssertEqual(store.messages.filter { $0.role == .assistant }.count, 5)
    }

    func testD1SessionTreeToleratesDuplicateScopeOptions() {
        let options = [
            ScopeOption(id: "contract:5", kind: "contract", name: "先到合同", contractId: 5),
            ScopeOption(id: "contract:5", kind: "contract", name: "重复合同", contractId: 5),
            ScopeOption(id: "case:10", kind: "case", name: "先到案件", contractId: 5),
            ScopeOption(id: "case:10", kind: "case", name: "重复案件", contractId: 5),
        ]
        let tree = SessionTreeBuilder.build(sessions: [
            AgentSession(sessionId: "m1", title: "", origin: "contract", contractId: 5),
            AgentSession(sessionId: "k1", title: "", origin: "case", caseId: 10, contractId: 5),
        ], scopeOptions: options)
        XCTAssertEqual(tree.first { $0.kind == .contract }?.label, "先到合同")
        XCTAssertEqual(tree.first { $0.kind == .contract }?.children.first?.label, "先到案件")
    }

    // MARK: - C2 选段替换必须显式确认，不能静默覆盖

    func testC2RequestQuoteInsertionDoesNotSilentlyReplaceTrustedQuote() async {
        let mock = api(), store = CopilotStore(api: mock)
        await store.selectSession("A")
        let first = SelectionQuote(kind: "case", ownerId: 1, subpath: "甲.pdf", name: "甲.pdf", text: "甲段")
        let second = SelectionQuote(kind: "case", ownerId: 1, subpath: "乙.pdf", name: "乙.pdf", text: "乙段")
        let owner = store.draftOwner

        store.requestQuoteInsertion(first, for: owner)
        XCTAssertEqual(store.pendingQuote, first)
        XCTAssertNil(store.pendingQuoteReplacement)

        store.requestQuoteInsertion(second, for: owner)
        XCTAssertEqual(store.pendingQuote, first, "已有可信选段时不能静默覆盖")
        XCTAssertEqual(store.pendingQuoteReplacement?.existing, first)
        XCTAssertEqual(store.pendingQuoteReplacement?.incoming, second)

        // 重复点同一条不应重置确认状态
        store.requestQuoteInsertion(second, for: owner)
        XCTAssertEqual(store.pendingQuoteReplacement?.incoming, second)

        // 取消：保留原选段
        store.cancelQuoteReplacement(for: owner)
        XCTAssertNil(store.pendingQuoteReplacement)
        XCTAssertEqual(store.pendingQuote, first)

        // 确认：替换为新选段并清掉待确认状态
        store.requestQuoteInsertion(second, for: owner)
        store.confirmQuoteReplacement(for: owner)
        XCTAssertNil(store.pendingQuoteReplacement)
        XCTAssertEqual(store.pendingQuote, second)

        // 切会话/偏离 owner 的旧回调不得改当前稿或待确认状态
        store.requestQuoteInsertion(first, for: owner)
        await store.selectSession("B")
        XCTAssertNil(store.pendingQuoteReplacement, "切会话清掉旧代次的替换确认")
        XCTAssertNil(store.pendingQuote)
        store.confirmQuoteReplacement(for: owner)
        XCTAssertNil(store.pendingQuote, "旧 owner 确认不能作用到 B 会话")
    }

    func testR10WrongLaneAndLateEventsCannotMutateContentOrUsage() async throws {
        let mock = api(), store = CopilotStore(api: mock)
        await store.selectSession("A")
        store.selectedAgents = [AgentSpec(kind: "left"), AgentSpec(kind: "right")]
        store.setDraftText("双栏", for: store.draftOwner)
        let send = try XCTUnwrap(store.submit(store.intent()))
        try await until("双栏发出") { await mock.sentCalls.count == 1 }
        await mock.yield(event("delta") { $0.agent = "left"; $0.runId = "L"; $0.content = "左" })
        await mock.yield(event("delta") { $0.agent = "left"; $0.runId = "other"; $0.content = "串" })
        await mock.yield(event("done") { $0.agent = "left"; $0.messageId = 5 }, id: 5)
        await mock.yield(event("delta") { $0.content = "无栏" })
        await mock.yield(event("delta") { $0.agent = "left"; $0.content = "迟到" })
        await mock.yield(event("done") { $0.agent = "left"; $0.messageId = 7 }, id: 90)
        await mock.yield(event("usage") { $0.agent = "other"; $0.inputTokens = 90 })
        await mock.yield(event("delta") { $0.agent = "right"; $0.content = "右" })
        await mock.yield(event("done") { $0.agent = "right"; $0.messageId = 8 }, id: 8)
        await mock.finishStream()
        await send.value
        XCTAssertEqual(store.messages.filter { $0.role == .assistant }.map(\.content), ["左", "右"])
        XCTAssertEqual(store.messages.compactMap(\.serverId), [5, 8])
        XCTAssertEqual(store.turnInputTokens, 0)
        XCTAssertEqual(store.lastEventId, 8)
        XCTAssertTrue(store.recoverableSends.isEmpty)
    }
}
