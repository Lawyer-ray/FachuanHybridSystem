import Foundation
import XCTest
@testable import FachuanKit

final class MacOSBotUpgradeTests: XCTestCase {
    private actor FakeCreds: RequestCredentials {
        func accessToken() async throws -> String? { "fake-access-token" } // pragma: allowlist secret
        func refreshTokens() async throws -> TokenPair {
            TokenPair(access: "fake-access-2", refresh: "fake-refresh-2") // pragma: allowlist secret
        }
    }

    override func tearDown() {
        NetMockURLProtocol.reset()
        super.tearDown()
    }

    func testFetchFolderFileRejectsUntrustedSubpath() async {
        NetMockURLProtocol.install { req in
            XCTFail("不应发出非法路径请求：\(req.url?.absoluteString ?? "")")
            return NetMockURLProtocol.Stub(statusCode: 200)
        }
        let api = LiveCopilotAPI(
            baseURL: URL(string: "http://127.0.0.1:8002/api/v1")!,
            tokenStore: FakeCreds(),
            session: NetMockURLProtocol.makeSession()
        )
        do {
            _ = try await api.fetchFolderFile(ownerKind: "case", ownerId: 1, subpath: "../secret.pdf")
            XCTFail("应当拒绝路径穿越")
        } catch {
            // 预期拦截
        }
    }

    func testFetchFolderFileFlagsDangerousHTMLAndDecodesPDF() async throws {
        NetMockURLProtocol.install { req in
            let url = req.url!.absoluteString
            if url.contains("evil.html") {
                return NetMockURLProtocol.Stub(
                    statusCode: 200,
                    headers: ["Content-Type": "text/html; charset=utf-8"],
                    chunks: [Data("<script>alert(1)</script>".utf8)]
                )
            }
            return NetMockURLProtocol.Stub(
                statusCode: 200,
                headers: ["Content-Type": "application/pdf", "Last-Modified": "Mon, 21 Dec 2026 01:00:00 GMT"],
                chunks: [Data("%PDF-1.4".utf8)]
            )
        }
        let api = LiveCopilotAPI(
            baseURL: URL(string: "http://127.0.0.1:8002/api/v1")!,
            tokenStore: FakeCreds(),
            session: NetMockURLProtocol.makeSession()
        )
        let html = try await api.fetchFolderFile(ownerKind: "contract", ownerId: 12, subpath: "evil.html")
        XCTAssertTrue(html.isDangerousInline)
        XCTAssertEqual(html.mimeType, "application/octet-stream")

        let pdf = try await api.fetchFolderFile(ownerKind: "case", ownerId: 9, subpath: "材料/起诉状.pdf")
        XCTAssertFalse(pdf.isDangerousInline)
        XCTAssertEqual(pdf.mimeType, "application/pdf")
        XCTAssertEqual(pdf.filename, "起诉状.pdf")
        XCTAssertNotNil(pdf.lastModified)
    }

    func testDecodeWeChatIntakeRecordsAndBots() throws {
        let intakeJSON = """
        {
          "total": 1,
          "items": [{
            "id": 7,
            "message_key": "k-1",
            "username": "wx-test",
            "local_id": 100,
            "file_title": "采购合同V2.docx",
            "file_path": "/tmp/a.docx",
            "file_ext": ".docx",
            "message_timestamp": 1766280000,
            "status": "review_created",
            "client_id": 3,
            "client_name": "示例公司",
            "contract_id": 18,
            "contract_name": "设备采购项目",
            "folder_subpath": "微信来件/采购合同V2.docx",
            "error_message": "",
            "created_at": "2026-12-21T03:00:00+08:00"
          }]
        }
        """
        let page = try FachuanJSON.decoder().decode(WeChatIntakeRecordsPage.self, from: Data(intakeJSON.utf8))
        XCTAssertEqual(page.total, 1)
        XCTAssertEqual(page.items.first?.contractId, 18)
        XCTAssertEqual(page.items.first?.fileTitle, "采购合同V2.docx")

        let botJSON = """
        [{
          "bot_id": "b-1",
          "name": "合同审查专家",
          "agent_kind": "pi",
          "model": "test-model",
          "scope_origin": "contract",
          "scope_ref_id": 18,
          "scope_title": "设备采购项目",
          "approval_tier": "standard",
          "skills": ["contract-review"],
          "instructions": "",
          "is_builtin": false,
          "owner_id": 1,
          "created_at": "2026-12-21T03:00:00+08:00",
          "updated_at": "2026-12-21T03:00:00+08:00"
        }]
        """
        let bots = try FachuanJSON.decoder().decode([AgentBotSummary].self, from: Data(botJSON.utf8))
        XCTAssertEqual(bots.count, 1)
        XCTAssertEqual(bots.first?.name, "合同审查专家")
    }

    @MainActor
    func testSelectBackendResetsUnsupportedThinkingLevel() async throws {
        let json = """
        [
          {"kind":"pi","label":"Pi","description":"","available":true,"reason":"","models":["m1"],"default_model":"m1","thinking_levels":["off","low","high","xhigh","max"]},
          {"kind":"dsh","label":"DSH","description":"","available":true,"reason":"","models":["m2"],"default_model":"m2","thinking_levels":["low","high"]}
        ]
        """
        let backends = try FachuanJSON.decoder().decode([BackendOption].self, from: Data(json.utf8))
        let store = CopilotStore(api: StubCopilotAPI())
        store.backends = backends
        store.selectBackend("pi")
        store.selectThinkingLevel("max")
        XCTAssertEqual(store.selectedThinkingLevel, "max")

        // 切到不支持 max 的后端时必须重置为空，防止发出网关 400
        store.selectBackend("dsh")
        XCTAssertEqual(store.selectedBackend, "dsh")
        XCTAssertEqual(store.selectedModel, "m2")
        XCTAssertEqual(store.selectedThinkingLevel, "")

        // 显式选不支持的 medium 也会被拦截清空
        store.selectThinkingLevel("medium")
        XCTAssertEqual(store.selectedThinkingLevel, "")
    }

    func testMemoryNoteListAndSnapshotWireDecoding() throws {
        let snapJSON = "{\"content\":\"## 团队笔记\\n- 先给结论\"}"
        let snap = try FachuanJSON.decoder().decode(MemorySnapshotResponse.self, from: Data(snapJSON.utf8))
        XCTAssertTrue(snap.content.contains("先给结论"))

        let wireJSON = """
        {
          "id": "note-1",
          "scope": "case",
          "kind": "inference",
          "content": "违约金上限主张按实际损失 130%",
          "status": "confirmed",
          "confidence": 0.9,
          "hit_count": 2,
          "created_at": "2026-12-21T03:00:00+08:00",
          "source_session_id": "s-1",
          "contract_id": null,
          "case_id": 12,
          "confirmed_at": "2026-12-21T04:00:00+08:00",
          "confirmed_by": "测试律师",
          "supersedes_id": "",
          "is_superseded": false
        }
        """
        let wire = try FachuanJSON.decoder().decode(MemoryNoteWire.self, from: Data(wireJSON.utf8))
        let note = wire.toMemoryNote()
        XCTAssertEqual(note.id, "note-1")
        XCTAssertEqual(note.target, MemoryNoteTarget(scope: .caseFile, id: 12, isTrusted: true))
        XCTAssertTrue(note.isConfirmedFact)
        XCTAssertEqual(note.confirmedBy, "测试律师")

        XCTAssertEqual(MemoryNoteHTTPFailure.retainReason(for: FachuanAPIError.http(status: 403, body: "forbidden")), .permissionDenied)
        XCTAssertEqual(MemoryNoteHTTPFailure.retainReason(for: FachuanAPIError.http(status: 404, body: "not found")), .noteNotFound)
        XCTAssertEqual(MemoryNoteHTTPFailure.retainReason(for: FachuanAPIError.http(status: 409, body: "duplicate note")), .duplicateOnSameTarget)
        XCTAssertEqual(MemoryNoteHTTPFailure.retainReason(for: FachuanAPIError.http(status: 409, body: "锚点冲突")), .anchorConflict)
    }

    func testReviewTurnMappingBlocksIncompleteWindowAndExtractsActualTurnLanes() {
        var localCopy = CopilotMessage(role: .user, content: "本地副本")
        localCopy.isLocalCopy = true
        let messages: [CopilotMessage] = [
            CopilotMessage(serverId: 101, role: .user, content: "第一问"),
            CopilotMessage(serverId: 102, role: .assistant, content: "第一答", agentKind: "pi"),
            localCopy,
            CopilotMessage(serverId: 205, role: .user, content: "第二问"),
            CopilotMessage(serverId: 206, role: .assistant, content: "Pi 回答", agentKind: "pi"),
            CopilotMessage(serverId: 207, role: .assistant, content: "DSH 回答", agentKind: "dsh"),
            CopilotMessage(serverId: 208, role: .assistant, content: "已综合结论", agentKind: "synthesis"),
            CopilotMessage(serverId: nil, role: .user, content: "发送中未落库的第三问"),
        ]

        // 历史分页未翻到顶（windowComplete == false）必须返回 nil，阻断评审防错位
        XCTAssertNil(ReviewTurnMapping.fromCompleteTranscript(sessionId: "s-1", messages: messages, windowComplete: false))
        let blocked = ReviewScopeResolver.resolve(
            sessionId: "s-1",
            userMessageId: 205,
            mapping: ReviewTurnMapping.fromCompleteTranscript(sessionId: "s-1", messages: messages, windowComplete: false),
            agents: ["pi", "dsh"]
        )
        XCTAssertEqual(blocked, .blocked(.missingAuthoritativeTurnMapping))

        // 完整历史窗口：准确映射第 1、2 轮，跳过本地副本，且不在未落库第 3 问上虚构轮次
        let mapping = ReviewTurnMapping.fromCompleteTranscript(sessionId: "s-1", messages: messages, windowComplete: true)
        XCTAssertEqual(mapping?.turn(sessionId: "s-1", userMessageId: 101)?.value, 1)
        XCTAssertEqual(mapping?.turn(sessionId: "s-1", userMessageId: 205)?.value, 2)

        let lanes = ReviewTurnMapping.lanesForTurn(
            userMessageId: 205,
            in: messages,
            defaultKind: "pi",
            fallbackKinds: ["pi"]
        )
        XCTAssertEqual(lanes, ["pi", "dsh"])

        let ready = ReviewScopeResolver.resolve(
            sessionId: "s-1",
            userMessageId: 205,
            mapping: mapping,
            agents: lanes,
            maxLanes: 5
        )
        XCTAssertEqual(ready.scope?.turnValue, 2)
        XCTAssertEqual(ready.scope?.agents, ["pi", "dsh"])
    }

    func testDocWriteTimestampParserActionMenuCandidateDraftAndToolSummaryRewrite() throws {
        let isoEpoch = try XCTUnwrap(DocWriteTimestampParser.parseEpochSeconds("2026-12-21T09:00:00+08:00"))
        let rfcEpoch = try XCTUnwrap(DocWriteTimestampParser.parseEpochSeconds("Mon, 21 Dec 2026 01:00:00 GMT"))
        XCTAssertEqual(isoEpoch, rfcEpoch, accuracy: 0.001)
        XCTAssertNil(DocWriteTimestampParser.parseEpochSeconds(""))
        XCTAssertNil(DocWriteTimestampParser.parseEpochSeconds("not-a-date"))

        let assistant = CopilotMessage(role: .assistant, content: "建议将违约金调整为合同总额 10%。")
        let items = MessageActions.actionMenu(
            for: assistant,
            hasInsertToDraft: true,
            hasEditAndResend: true,
            hasCopyToNewSession: true,
            hasOpenCandidateDraft: true
        ).filter(\.isVisible)
        XCTAssertTrue(items.contains { $0.action == .openCandidateDraft && $0.isEnabled })

        let settledTool = CopilotMessage(
            role: .tool,
            content: "{\"applied\":false}",
            toolName: "mcp__fachuan__rewrite_folder_file",
            toolState: .ok,
            toolArgs: .object([
                "subpath": .string("1-合同/采购合同.docx"),
                "original": .string("违约金为 30%"),
                "replacement": .string("违约金为 10%"),
            ])
        )
        let runningTool = CopilotMessage(
            role: .tool,
            content: "",
            toolName: "mcp__fachuan__rewrite_folder_file",
            toolState: .running,
            toolArgs: .object([
                "original": .string("半截"),
                "replacement": .string("半截"),
            ])
        )
        let summary = try XCTUnwrap(ToolActivitySummary.summarize([settledTool, runningTool]))
        XCTAssertEqual(summary.steps.count, 2)
        XCTAssertEqual(summary.steps[0].rewriteArgs?.subpath, "1-合同/采购合同.docx")
        XCTAssertEqual(summary.steps[0].rewriteArgs?.filename, "采购合同.docx")
        XCTAssertEqual(summary.steps[0].rewriteArgs?.original, "违约金为 30%")
        XCTAssertNil(summary.steps[1].rewriteArgs, "运行中改写参数未结算，不应暴露半截修订")

        // 无时区 ISO（后端 bound_folder_browse 的当前输出）也要能解析；非法路径不进入 subpath
        let naiveISO = try XCTUnwrap(DocWriteTimestampParser.parseEpochSeconds("2026-12-21T12:00:00"))
        XCTAssertGreaterThan(naiveISO, 1_700_000_000)
        let unsafeArgs: JSONValue = .object([
            "original": .string("甲"),
            "replacement": .string("乙"),
            "subpath": .string("../越界.docx"),
        ])
        XCTAssertNil(DiffModel.rewriteArgs(from: unsafeArgs)?.subpath)
    }

    func testUIActionTargetPathRoutesNavigateAndCopilotOpenContext() {
        XCTAssertEqual(
            CopilotStore.uiActionTargetPath(action: "ui_navigate", arguments: .object(["path": .string("/material-prep?stage=todo")])),
            "/material-prep?stage=todo"
        )
        XCTAssertNil(CopilotStore.uiActionTargetPath(action: "ui_navigate", arguments: .object(["path": .string("//evil.example")])))
        XCTAssertNil(CopilotStore.uiActionTargetPath(action: "ui_navigate", arguments: .object(["path": .string("https://evil.example")])))
        XCTAssertEqual(
            CopilotStore.uiActionTargetPath(action: "ui_copilot_open", arguments: .object([
                "origin": .string("case"), "refId": .int(812), "title": .string("示例案"),
            ])),
            "/cases/812"
        )
        // 半截上下文（缺 title）不算业务内会话，不得拼出假路径
        XCTAssertNil(CopilotStore.uiActionTargetPath(action: "ui_copilot_open", arguments: .object([
            "origin": .string("contract"), "refId": .int(44),
        ])))
    }

    func testCompleteTranscriptTurnRecoversUnsavedUserBubbleWhenWindowComplete() {
        let messages: [CopilotMessage] = [
            CopilotMessage(role: .user, content: "第一问"),
            CopilotMessage(role: .assistant, content: "第一答"),
            CopilotMessage(role: .user, content: "第二问"),
            CopilotMessage(role: .assistant, content: "第二答"),
        ]
        XCTAssertEqual(ReviewTurnMapping.completeTranscriptTurn(messages: messages, windowComplete: true)?.value, 2)
        XCTAssertNil(ReviewTurnMapping.completeTranscriptTurn(messages: messages, windowComplete: false))
        let resolved = ReviewScopeResolver.resolve(
            sessionId: "s-1",
            turn: ReviewTurnMapping.completeTranscriptTurn(messages: messages, windowComplete: true),
            userMessageId: nil,
            agents: ["pi", "dsh"],
            maxLanes: 5
        )
        XCTAssertEqual(resolved.scope?.turnValue, 2)
        XCTAssertEqual(resolved.scope?.agents, ["pi", "dsh"])

        // 本地已落库的 user 气泡（有 serverId）与未落库的新气泡组合：
        // 未落库指针为 0 时，最后一条非副本 user 后面的实际参与者是 pi + dsh。
        let withIds: [CopilotMessage] = [
            CopilotMessage(serverId: 101, role: .user, content: "第一问"),
            CopilotMessage(serverId: 102, role: .assistant, content: "第一答", agentKind: "pi"),
            CopilotMessage(role: .user, content: "第二问"),
            CopilotMessage(role: .assistant, content: "Pi 回答", agentKind: "pi"),
            CopilotMessage(role: .assistant, content: "DSH 回答", agentKind: "dsh"),
        ]
        XCTAssertEqual(
            ReviewTurnMapping.lanesForLastTurn(in: withIds, defaultKind: "pi", fallbackKinds: ["pi"]),
            ["pi", "dsh"]
        )
    }

    func testAdoptUserServerIDsBindsSentBubbleWithoutDuplicatingOrFolding() {
        let sent = CopilotMessage(role: .user, content: "第二问")
        let shown: [CopilotMessage] = [
            CopilotMessage(serverId: 101, role: .user, content: "第一问"),
            CopilotMessage(serverId: 102, role: .assistant, content: "第一答"),
            sent,
            CopilotMessage(role: .assistant, content: "第二答", streaming: true),
        ]
        let rows: [AgentHistoryMessage] = [
            AgentHistoryMessage(messageId: 101, role: "user", content: "第一问"),
            AgentHistoryMessage(messageId: 102, role: "assistant", content: "第一答"),
            AgentHistoryMessage(messageId: 201, role: "user", content: "第二问"),
        ]
        let adopted = TranscriptReconciler.adoptUserServerIDs(shown, rows: rows)
        XCTAssertEqual(adopted.count, shown.count, "不得插入重复的 user 行")
        XCTAssertEqual(adopted.last(where: { $0.content == "第二问" })?.serverId, 201)
        XCTAssertEqual(adopted.last(where: { $0.content == "第二问" })?.id, sent.id, "稳定气泡 ID 保持不变")
        XCTAssertFalse(adopted.last(where: { $0.content == "第二问" })?.isLocalCopy == true)
    }

    func testSynthesisJobAppearsInTaskCenterAsFollowUpJob() {
        let presentation = SynthesisJobPresentation.make(job: SynthesisJob(
            jobId: "job-9",
            sessionId: "sess-1",
            turn: 2,
            status: .running,
            stage: "synthesis",
            updatedAt: "2026-12-21T05:00:00+08:00"
        ))
        let registration = SynthesisTaskCenterRegistration(job: presentation)
        let model = TaskCenterModel(synthesisJobs: [registration])
        let entry = model.entries(in: .running).first { $0.kind == .followUpJob }
        XCTAssertNotNil(entry, "综合 job 必须出现在任务中心运行中")
        XCTAssertEqual(entry?.id, "synthesis|sess-1|2|job-9")
        XCTAssertEqual(entry?.title, "综合结论 · 第 2 轮")
        XCTAssertEqual(entry?.sessionId, "sess-1")
        XCTAssertEqual(entry?.typeText, "后续综合")
    }

    @MainActor
    func testConcurrentRunRegistryTracksOrderedSessionsAndStableFullSlotID() {
        let registry = RunRegistry()
        let account = AccountNamespace(apiURL: URL(string: "https://example.test/api/v1")!, userID: 7)
        let k1 = DraftKey(account: account, destination: .session("s-1"), scope: .chat)
        let k2 = DraftKey(account: account, destination: .session("s-2"), scope: .chat)
        let k3 = DraftKey(account: account, destination: .session("s-3"), scope: .chat)
        let k4 = DraftKey(account: account, destination: .session("s-4"), scope: .chat)
        let s1 = registry.project(k1)
        let s2 = registry.project(k2)
        let s3 = registry.project(k3)
        let s4 = registry.project(k4)
        let agents = [AgentSpec(kind: "pi")]
        let r1 = SessionRun(source: 1, mode: .regenerate, scope: .chat, agents: agents, supportsSteering: false)
        let r2 = SessionRun(source: 2, mode: .regenerate, scope: .chat, agents: agents, supportsSteering: false)
        let r3 = SessionRun(source: 3, mode: .regenerate, scope: .chat, agents: agents, supportsSteering: false)

        XCTAssertLessThan(registry.activeCount, RunRegistry.maxConcurrent)
        registry.begin(r1, in: s1)
        registry.begin(r2, in: s2)
        registry.begin(r3, in: s3)
        XCTAssertEqual(registry.activeCount, RunRegistry.maxConcurrent)
        XCTAssertEqual(registry.activeSessionIDs, ["s-1", "s-2", "s-3"])
        XCTAssertEqual(registry.activeOtherSessionIDs(excluding: s4), ["s-1", "s-2", "s-3"])
        XCTAssertEqual(registry.activeOtherSessionIDs(excluding: s2), ["s-1", "s-3"])
        XCTAssertEqual(RunRegistry.fullSlotStatusID, RunRegistry.fullSlotStatusID)
    }

    @MainActor
    func testStreamTextCoalescingFlushesSynchronouslyBeforeControlAndDone() async throws {
        func frame(_ id: Int, _ json: String) throws -> SSEFrame {
            let event = try FachuanJSON.decoder().decode(AgentStreamEvent.self, from: Data(json.utf8))
            return SSEFrame(id: id, event: event)
        }
        let frames: [SSEFrame] = [
            try frame(1, #"{"type":"thinking","content":"先核","agent":"pi"}"#),
            try frame(2, #"{"type":"thinking","content":"对条款","agent":"pi"}"#),
            try frame(3, #"{"type":"delta","content":"第一","agent":"pi"}"#),
            try frame(4, #"{"type":"delta","content":"段","agent":"pi"}"#),
            try frame(5, #"{"type":"delta","content":"结论。","agent":"pi"}"#),
            try frame(6, #"{"type":"tool_call","agent":"pi","tool_call_id":"tc-1","tool_name":"read_file"}"#),
            try frame(7, #"{"type":"delta","content":"补充说明。","agent":"pi"}"#),
            try frame(8, #"{"type":"done","agent":"pi","session_id":"s-coalesce","message_id":88,"finish_reason":"ok"}"#),
        ]
        let api = BurstStreamCopilotAPI(frames: frames)
        let store = CopilotStore(api: api)
        await store.loadSessions()
        await store.selectSession("s-coalesce")
        store.setDraftText("请审查违约责任", for: store.draftOwner)
        store.submit(store.intent())

        let deadline = Date().addingTimeInterval(2.0)
        while store.isStreaming && Date() < deadline {
            try await Task.sleep(for: .milliseconds(10))
        }
        XCTAssertFalse(store.isStreaming)
        let assistant = try XCTUnwrap(store.messages.last(where: { $0.role == .assistant }))
        XCTAssertEqual(assistant.thinking, "先核对条款")
        XCTAssertTrue(assistant.thinkingDone)
        XCTAssertEqual(assistant.content, "第一段结论。补充说明。")
        XCTAssertEqual(assistant.serverId, 88)
        XCTAssertTrue(store.messages.contains(where: { $0.role == .tool && $0.toolCallId == "tc-1" }))
    }

    func testActionMenuSaveAsMemoryNoteAndDownloadedFileLoadIDUniqueness() {
        let assistant = CopilotMessage(role: .assistant, content: "本案诉讼时效自 2026-01-01 起算。")
        let items = MessageActions.actionMenu(
            for: assistant,
            hasInsertToDraft: false,
            hasEditAndResend: false,
            hasCopyToNewSession: false,
            hasOpenCandidateDraft: false,
            hasSaveAsMemoryNote: true
        ).filter(\.isVisible)
        XCTAssertEqual(items.map(\.action), [.saveAsMemoryNote])
        XCTAssertTrue(items[0].isEnabled)

        let emptyAssistant = CopilotMessage(role: .assistant, content: "   ")
        let emptyItems = MessageActions.actionMenu(
            for: emptyAssistant,
            hasInsertToDraft: false,
            hasEditAndResend: false,
            hasCopyToNewSession: false,
            hasOpenCandidateDraft: false,
            hasSaveAsMemoryNote: true
        ).filter(\.isVisible)
        let disabledSaveNote = emptyItems.first { $0.action == .saveAsMemoryNote }
        XCTAssertNotNil(disabledSaveNote)
        XCTAssertEqual(disabledSaveNote?.isEnabled, false)

        let fileA = DownloadedFolderFile(data: Data("1234".utf8), filename: "合同.pdf", mimeType: "application/pdf")
        let fileB = DownloadedFolderFile(data: Data("5678".utf8), filename: "合同.pdf", mimeType: "application/pdf")
        XCTAssertNotEqual(fileA.loadID, fileB.loadID, "同名同字节数的文件切换/重载必须拥有唯一 loadID 驱动预览刷新")
    }

    func testPendingIndexCountsPeerHandledRemovalsWithoutCountingLocalHandled() {
        var index = PendingIndex(accountID: "acc-1")
        let verified: Set<String> = ["s-1"]
        let a1 = PendingApproval(approvalId: "ap-peer", sessionId: "s-1", toolName: "rewrite", message: "需批")
        let a2 = PendingApproval(approvalId: "ap-local", sessionId: "s-1", toolName: "rewrite", message: "需批")
        index.ingestSSEApproval(a1, verifiedSessionIDs: verified)
        index.ingestSSEApproval(a2, verifiedSessionIDs: verified)
        index.markHandled(index.key(approvalId: "ap-local", sessionId: "s-1"))

        let started = index.beginSnapshot()
        let removed = index.mergeApprovalsSnapshot([], verifiedSessionIDs: verified, startedAt: started, complete: true)
        XCTAssertEqual(removed, 1, "只统计未在本地处理但从完整快照消失的他端已处理条目")
    }
}

private struct BurstStreamCopilotAPI: CopilotAPI {
    let frames: [SSEFrame]
    func listSessions(limit: Int, origin: String?, caseId: Int?, contractId: Int?) async throws -> [AgentSession] {
        [AgentSession(sessionId: "s-coalesce", title: "流式合帧测试", origin: "chat", updatedAt: "2026-12-21T10:00:00Z")]
    }
    func createSession(title: String, agentKind: String?, scope: SessionScope) async throws -> AgentSession {
        AgentSession(sessionId: "s-coalesce", title: title)
    }
    func renameSession(sessionId: String, title: String) async throws -> AgentSession {
        AgentSession(sessionId: sessionId, title: title)
    }
    func deleteSession(sessionId: String) async throws -> Int { 1 }
    func fetchHistory(sessionId: String, limit: Int, beforeId: Int?) async throws -> [AgentHistoryMessage] { [] }
    func fetchBackends() async throws -> [BackendOption] { [] }
    func sessionStats(sessionId: String) async throws -> SessionStats {
        SessionStats(outputTokens: 0, inputTokens: 0, cacheReadTokens: 0, cacheWriteTokens: 0)
    }
    func compact(sessionId: String) async throws -> CompactReceipt { CompactReceipt(compacted: false) }
    func fetchScopeOptions() async throws -> [ScopeOption] { [] }
    func steer(sessionId: String, message: String) async throws -> SteerReceipt { SteerReceipt(success: false, disposition: "none") }
    func followUp(sessionId: String, message: String) async throws -> SteerReceipt { SteerReceipt(success: false, disposition: "none") }
    func clearQueue(sessionId: String) async throws -> ClearQueueReceipt { ClearQueueReceipt(success: true, messages: []) }
    func cancelTool(sessionId: String, toolCallId: String) async throws -> ToolCancelReceipt { ToolCancelReceipt(ok: false) }
    func replayEvents(sessionId: String, lastEventId: Int) async throws -> [AgentStreamEvent] { [] }
    func sendMessage(sessionId: String, message: String, agents: [AgentSpec], idempotencyKey: String) async throws -> AsyncThrowingStream<SSEFrame, Error> {
        let list = frames
        return AsyncThrowingStream { cont in
            for frame in list { cont.yield(frame) }
            cont.finish()
        }
    }
    func regenerate(sessionId: String, fromMessageId: Int, mode: RegenerateMode, agent: String?) async throws -> AsyncThrowingStream<SSEFrame, Error> {
        AsyncThrowingStream { $0.finish() }
    }
    func abort(sessionId: String) async throws -> AbortReceipt { AbortReceipt(success: false, disposition: "not_running") }
    func decideApproval(approvalId: String, approved: Bool, reason: String) async throws -> ApprovalDecideResult {
        ApprovalDecideResult(success: false, approved: approved)
    }
    func pendingApprovals() async throws -> [PendingApproval] { [] }
    func answerQuestion(questionId: String, answers: [QuestionAnswerItem], skipped: Bool) async throws -> QuestionAnswerReceipt {
        QuestionAnswerReceipt(success: false)
    }
    func pendingQuestions() async throws -> [PendingQuestion] { [] }
    func rateMessage(messageId: Int, rating: String) async throws -> RatingReceipt { RatingReceipt(messageId: messageId, rating: rating) }
    func uploadAttachment(sessionId: String, filename: String, mime: String, data: Data) async throws -> AttachmentReceipt {
        AttachmentReceipt(attachmentId: "a-1", filename: filename, size: data.count, mime: mime)
    }
}

private struct StubCopilotAPI: CopilotAPI {
    func listSessions(limit: Int, origin: String?, caseId: Int?, contractId: Int?) async throws -> [AgentSession] { [] }
    func createSession(title: String, agentKind: String?, scope: SessionScope) async throws -> AgentSession {
        AgentSession(sessionId: "s-stub", title: title)
    }
    func renameSession(sessionId: String, title: String) async throws -> AgentSession {
        AgentSession(sessionId: sessionId, title: title)
    }
    func deleteSession(sessionId: String) async throws -> Int { 1 }
    func fetchHistory(sessionId: String, limit: Int, beforeId: Int?) async throws -> [AgentHistoryMessage] { [] }
    func fetchBackends() async throws -> [BackendOption] { [] }
    func sessionStats(sessionId: String) async throws -> SessionStats {
        SessionStats(outputTokens: 0, inputTokens: 0, cacheReadTokens: 0, cacheWriteTokens: 0)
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
    func abort(sessionId: String) async throws -> AbortReceipt { AbortReceipt(success: false, disposition: "not_running") }
    func decideApproval(approvalId: String, approved: Bool, reason: String) async throws -> ApprovalDecideResult {
        ApprovalDecideResult(success: false, approved: approved)
    }
    func pendingApprovals() async throws -> [PendingApproval] { [] }
    func answerQuestion(questionId: String, answers: [QuestionAnswerItem], skipped: Bool) async throws -> QuestionAnswerReceipt {
        QuestionAnswerReceipt(success: false)
    }
    func pendingQuestions() async throws -> [PendingQuestion] { [] }
    func rateMessage(messageId: Int, rating: String) async throws -> RatingReceipt { RatingReceipt(messageId: messageId, rating: rating) }
    func uploadAttachment(sessionId: String, filename: String, mime: String, data: Data) async throws -> AttachmentReceipt {
        AttachmentReceipt(attachmentId: "a-1", filename: filename, size: data.count, mime: mime)
    }
}
