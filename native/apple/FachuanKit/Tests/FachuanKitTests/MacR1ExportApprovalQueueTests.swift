import XCTest
@testable import FachuanKit
@testable import FachuanKitUI

/// macOS 原生客户端审计 R1：P2-2 待审批/待答提问队列 + P2-4 导出全量状态机与临时文件清理。
final class MacR1ExportApprovalQueueTests: XCTestCase {
    // MARK: - Helpers

    private func message(_ serverId: Int, role: CopilotMessage.Role = .assistant, content: String? = nil) -> CopilotMessage {
        CopilotMessage(serverId: serverId, role: role, content: content ?? "回答 \(serverId)")
    }

    private func approval(_ id: String, createdAt: String? = nil, sessionId: String? = "s-1") -> PendingApproval {
        PendingApproval(
            approvalId: id,
            sessionId: sessionId,
            toolName: "mcp__fachuan__rewrite_folder_file",
            message: "审批 \(id)",
            riskLevel: "high",
            createdAt: createdAt
        )
    }

    private func question(_ id: String, createdAt: String? = nil) -> PendingQuestion {
        PendingQuestion(
            questionId: id,
            sessionId: "s-1",
            questions: [QuestionSpec(id: "scope", question: "范围？", context: nil, options: nil,
                                     allowFreeform: true, allowMultiple: nil, allowComment: nil)],
            timeoutSeconds: 120,
            createdAt: createdAt
        )
    }

    private func pendingEntry(
        kind: PendingKind,
        itemID: String,
        sessionID: String? = "s-1",
        seq: UInt64,
        approval: PendingApproval? = nil,
        question: PendingQuestion? = nil
    ) -> PendingEntry {
        PendingEntry(
            key: PendingKey(accountID: "acc", sessionID: sessionID, kind: kind, itemID: itemID),
            approval: approval,
            question: question,
            sources: [.sse],
            ownership: .verifiedSession,
            stale: false,
            arrivedSeq: seq
        )
    }

    private func temporaryDirectory() -> URL {
        let dir = URL(fileURLWithPath: NSTemporaryDirectory(), isDirectory: true)
            .appendingPathComponent("fachuan-export-tests-\(UUID().uuidString)", isDirectory: true)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir
    }

    // MARK: - P2-2 PendingQueueSelection

    func testQueueSelectionDefaultsToFirstAndStepsWithinBounds() {
        var selection = PendingQueueSelection()
        let ids = ["a", "b", "c"]
        selection.sync(ids: ids)
        XCTAssertEqual(selection.selectedID(in: ids), "a")
        XCTAssertEqual(selection.index(in: ids), 0)

        selection.step(1, in: ids)
        XCTAssertEqual(selection.selectedID(in: ids), "b")
        XCTAssertEqual(selection.index(in: ids), 1)

        selection.step(1, in: ids)
        XCTAssertEqual(selection.selectedID(in: ids), "c")
        // 下一条在末尾夹住，不越界也不回绕。
        selection.step(1, in: ids)
        XCTAssertEqual(selection.selectedID(in: ids), "c")

        selection.step(-1, in: ids)
        XCTAssertEqual(selection.selectedID(in: ids), "b")
        selection.step(-5, in: ids)
        XCTAssertEqual(selection.selectedID(in: ids), "a")
        XCTAssertEqual(selection.index(in: ids), 0)
    }

    func testQueueSelectionFallsBackToFirstWhenSelectedItemDisappears() {
        var selection = PendingQueueSelection()
        let initial = ["a", "b", "c"]
        selection.sync(ids: initial)
        selection.select("b", in: initial)
        XCTAssertEqual(selection.selectedID(in: initial), "b")

        // 当前选中项被处理掉：剩余队列无新项到达，应回退第一条。
        let afterHandled = ["a", "c"]
        selection.sync(ids: afterHandled)
        XCTAssertEqual(selection.selectedID(in: afterHandled), "a")
        XCTAssertEqual(selection.index(in: afterHandled), 0)

        // 无关条目消失时保持当前选中，不跳走。
        selection.select("c", in: afterHandled)
        let afterUnrelatedRemoved = ["c"]
        selection.sync(ids: afterUnrelatedRemoved)
        XCTAssertEqual(selection.selectedID(in: afterUnrelatedRemoved), "c")
    }

    func testQueueSelectionFallsBackToFirstWhenNewItemArrives() {
        var selection = PendingQueueSelection()
        let initial = ["a", "b"]
        selection.sync(ids: initial)
        selection.select("b", in: initial)
        XCTAssertEqual(selection.selectedID(in: initial), "b")

        // b 仍在，但有新审批 c 到达：默认回退第一条（新的待处理优先可见）。
        let withNew = ["a", "b", "c"]
        selection.sync(ids: withNew)
        XCTAssertEqual(selection.selectedID(in: withNew), "a")

        // 队列清空再重新到达：回到第一条。
        selection.sync(ids: [])
        XCTAssertNil(selection.selectedID)
        selection.sync(ids: ["x", "y"])
        XCTAssertEqual(selection.selectedID(in: ["x", "y"]), "x")
    }

    func testQueueSelectionIgnoresUnknownSelectAndHandlesEmpty() {
        var selection = PendingQueueSelection()
        let ids = ["a", "b"]
        selection.sync(ids: ids)
        selection.select("missing", in: ids)
        XCTAssertEqual(selection.selectedID(in: ids), "a")
        selection.step(1, in: [])
        XCTAssertNil(selection.selectedID(in: []))
        XCTAssertNil(selection.index(in: []))
    }

    // MARK: - P2-2 Stable queue ordering

    func testApprovalQueueOrderingUsesArrivedSeqThenCreatedAtThenInputOrder() {
        let late = approval("late", createdAt: "2026-12-26T09:00:00Z")
        let early = approval("early", createdAt: "2026-12-26T08:00:00Z")
        let noDate = approval("no-date", createdAt: nil)
        let entries: [String: PendingEntry] = [
            "late": pendingEntry(kind: .approval, itemID: "late", seq: 2, approval: late),
            "early": pendingEntry(kind: .approval, itemID: "early", seq: 1, approval: early),
            "no-date": pendingEntry(kind: .approval, itemID: "no-date", seq: 3, approval: noDate),
        ]
        let ordered = PendingQueueOrdering.approvals([late, noDate, early], entries: entries)
        XCTAssertEqual(ordered.map(\.approvalId), ["early", "late", "no-date"])

        // 没有 entry（SSE 直推还没进 TaskMonitor）时按 createdAt 排，无 createdAt 的排后面。
        let byDate = PendingQueueOrdering.approvals([late, noDate, early])
        XCTAssertEqual(byDate.map(\.approvalId), ["early", "late", "no-date"])

        // 两者都不可比：保持输入顺序（稳定排序）。
        let a = approval("a")
        let b = approval("b")
        XCTAssertEqual(PendingQueueOrdering.approvals([b, a]).map(\.approvalId), ["b", "a"])
    }

    func testQuestionQueueOrderingMatchesApprovalOrdering() {
        let q1 = question("q1", createdAt: "2026-12-26T08:30:00Z")
        let q2 = question("q2", createdAt: "2026-12-26T08:00:00Z")
        let entries: [String: PendingEntry] = [
            "q1": pendingEntry(kind: .question, itemID: "q1", seq: 2, question: q1),
            "q2": pendingEntry(kind: .question, itemID: "q2", seq: 1, question: q2),
        ]
        XCTAssertEqual(PendingQueueOrdering.questions([q1, q2], entries: entries).map(\.questionId), ["q2", "q1"])
        XCTAssertEqual(PendingQueueOrdering.questions([q1, q2]).map(\.questionId), ["q2", "q1"])
    }

    func testTaskCenterPendingItemIDParsesEntryIDsIncludingPipes() {
        XCTAssertEqual(PendingQueueOrdering.taskCenterPendingItemID(from: "pending|s-1|approval|ap-1"), "ap-1")
        XCTAssertEqual(PendingQueueOrdering.taskCenterPendingItemID(from: "pending||question|q|1"), "q|1")
        XCTAssertNil(PendingQueueOrdering.taskCenterPendingItemID(from: "pending|s-1|approval|"))
        XCTAssertNil(PendingQueueOrdering.taskCenterPendingItemID(from: "pending|only-two"))
        XCTAssertNil(PendingQueueOrdering.taskCenterPendingItemID(from: "task|s-1|approval|ap-1"))
    }

    // MARK: - P2-4 Full export state machine

    func testFullExportLoadsPagesUntilHasOlderFalseAndFinishesComplete() {
        var state = SessionFullExportState(loadedMessages: [message(3), message(4)])
        XCTAssertEqual(state.range.loadedCount, 2)
        XCTAssertTrue(state.range.isPartial)

        // 第一页：hasOlder=true、未在加载 → 请求更早历史。
        XCTAssertEqual(state.observe(messages: [message(3), message(4)], hasOlder: true, isLoadingOlder: false), .requestOlder)
        XCTAssertEqual(state.pagesRequested, 1)
        // 翻页期间 store 标记 isLoadingOlder → 等待。
        XCTAssertEqual(state.observe(messages: [message(3), message(4)], hasOlder: true, isLoadingOlder: true), .waiting)
        // 更早一页落地（messages 增长，仍在加载态切换边沿）：继续请求下一页。
        let page2 = [message(1), message(2), message(3), message(4)]
        XCTAssertEqual(state.observe(messages: page2, hasOlder: true, isLoadingOlder: false), .requestOlder)
        XCTAssertEqual(state.pagesRequested, 2)
        XCTAssertEqual(state.range.loadedCount, 4)

        // 已到底：以当前条数作权威总数收口为 complete。
        XCTAssertEqual(state.observe(messages: page2, hasOlder: false, isLoadingOlder: false), .ready)
        XCTAssertEqual(state.range.completeness, .complete)
        XCTAssertTrue(state.range.isComplete)
        XCTAssertEqual(state.range.loadedCount, 4)
        XCTAssertFalse(state.range.scopeNotice.contains("partial"))
    }

    func testFullExportWithoutOlderHistoryFinishesImmediatelyComplete() {
        var state = SessionFullExportState(loadedMessages: [message(1), message(2)])
        XCTAssertEqual(state.observe(messages: [message(1), message(2)], hasOlder: false, isLoadingOlder: false), .ready)
        XCTAssertEqual(state.pagesRequested, 0)
        XCTAssertTrue(state.range.isComplete)
        XCTAssertEqual(state.range.completeness, .complete)
    }

    func testFullExportFailsWhenPageReturnsNoNewMessages() {
        var state = SessionFullExportState(loadedMessages: [message(3)])
        XCTAssertEqual(state.observe(messages: [message(3)], hasOlder: true, isLoadingOlder: false), .requestOlder)
        XCTAssertEqual(state.observe(messages: [message(3)], hasOlder: true, isLoadingOlder: true), .waiting)
        guard case .failed(let reason) = state.observe(messages: [message(3)], hasOlder: true, isLoadingOlder: false) else {
            return XCTFail("页请求完成但没有新消息时必须失败，不能空转或宣称完整")
        }
        XCTAssertTrue(reason.contains("未返回新消息"), reason)
        XCTAssertTrue(state.range.isPartial)
    }

    func testFullExportFailsAtPageLimitAndOnTimeout() {
        var limited = SessionFullExportState(loadedMessages: [message(10)], maxPages: 2)
        var messages = [message(10)]
        for page in 0..<2 {
            XCTAssertEqual(limited.observe(messages: messages, hasOlder: true, isLoadingOlder: false), .requestOlder)
            XCTAssertEqual(limited.observe(messages: messages, hasOlder: true, isLoadingOlder: true), .waiting)
            messages.insert(message(9 - page), at: 0)
        }
        guard case .failed(let limitReason) = limited.observe(messages: messages, hasOlder: true, isLoadingOlder: false) else {
            return XCTFail("超过翻页上限应失败")
        }
        XCTAssertTrue(limitReason.contains("上限"))

        var stalled = SessionFullExportState(loadedMessages: [message(3)])
        XCTAssertEqual(stalled.observe(messages: [message(3)], hasOlder: true, isLoadingOlder: false), .requestOlder)
        guard case .failed(let timeoutReason) = stalled.timeout() else {
            return XCTFail("看门狗超时应失败")
        }
        XCTAssertTrue(timeoutReason.contains("超时"))
        XCTAssertTrue(stalled.range.isPartial)
    }

    func testFullExportKeepsWaitingWhenStreamingAppendsWhilePageRequestPending() {
        var state = SessionFullExportState(loadedMessages: [message(3), message(4)])
        XCTAssertEqual(state.observe(messages: [message(3), message(4)], hasOlder: true, isLoadingOlder: false), .requestOlder)
        // 流式追加一条（不是更早页）：不能误判为翻页完成，也不能误判为空转。
        let streamed = [message(3), message(4), message(5, role: .user, content: "新问题")]
        XCTAssertEqual(state.observe(messages: streamed, hasOlder: true, isLoadingOlder: false), .waiting)
        XCTAssertEqual(state.pagesRequested, 1)

        // 随后翻页启动并落地更早一页。
        XCTAssertEqual(state.observe(messages: streamed, hasOlder: true, isLoadingOlder: true), .waiting)
        let withOlder = [message(1)] + streamed
        XCTAssertEqual(state.observe(messages: withOlder, hasOlder: true, isLoadingOlder: false), .requestOlder)
        XCTAssertEqual(state.pagesRequested, 2)
    }

    // MARK: - P2-4 Preflight respects confirmed complete

    func testPreflightConfirmedCompleteIsNotMarkedPartial() {
        let messages = [captionMessage("问题", role: .user), message(2)]
        let complete = SessionExporter.preflight(
            messages,
            options: SessionExportOptions(completeness: .complete)
        )
        XCTAssertEqual(complete.completeness, .complete)
        XCTAssertFalse(complete.rangeNotice.contains("partial"))
        XCTAssertTrue(complete.rangeNotice.contains("已确认完整"))

        let markdown = SessionExporter.toMarkdown(messages, options: SessionExportOptions(completeness: .complete))
        XCTAssertFalse(markdown.contains("partial"))

        let json = SessionExporter.toJSON(messages, options: SessionExportOptions(completeness: .complete))
        XCTAssertTrue(json.contains("\"completeness\" : \"complete\""))
        XCTAssertFalse(json.contains("\"completeness\" : \"partial\""))

        // 默认不传 complete 的既有调用仍是 partial（兼容不破坏）。
        let partial = SessionExporter.preflight(messages)
        XCTAssertEqual(partial.completeness, .partial)
        XCTAssertTrue(partial.rangeNotice.contains("partial"))
    }

    private func captionMessage(_ text: String, role: CopilotMessage.Role) -> CopilotMessage {
        CopilotMessage(role: role, content: text)
    }

    // MARK: - P2-4 Temporary export file cleanup

    func testTemporaryFilesCleanupRemovesOnlyExpiredFachuanExports() throws {
        let dir = temporaryDirectory()
        defer { try? FileManager.default.removeItem(at: dir) }
        let fm = FileManager.default
        let now = Date(timeIntervalSince1970: 1_800_000_000)

        let expiredMD = SessionExportTemporaryFiles.temporaryURL(filename: "法穿问答-2026-12-20-0900.md", directory: dir)
        let expiredJSON = SessionExportTemporaryFiles.temporaryURL(filename: "法穿问答-2026-12-20-0900.json", directory: dir)
        let fresh = SessionExportTemporaryFiles.temporaryURL(filename: "法穿问答-2026-12-26-0900.md", directory: dir)
        let unrelated = dir.appendingPathComponent("会议记录.md")
        let foreignPrefix = dir.appendingPathComponent("法穿问答附件-2026-12-20.md")
        for url in [expiredMD, expiredJSON, fresh, unrelated, foreignPrefix] {
            try Data("正文".utf8).write(to: url)
        }
        let oldDate = now.addingTimeInterval(-48 * 3600)
        try fm.setAttributes([.modificationDate: oldDate], ofItemAtPath: expiredMD.path)
        try fm.setAttributes([.modificationDate: oldDate], ofItemAtPath: expiredJSON.path)
        try fm.setAttributes([.modificationDate: oldDate], ofItemAtPath: unrelated.path)
        try fm.setAttributes([.modificationDate: oldDate], ofItemAtPath: foreignPrefix.path)
        try fm.setAttributes([.modificationDate: now.addingTimeInterval(-60)], ofItemAtPath: fresh.path)

        let removed = SessionExportTemporaryFiles.cleanup(directory: dir, now: now)
        XCTAssertEqual(Set(removed.map(\.lastPathComponent)), ["法穿问答-2026-12-20-0900.md", "法穿问答-2026-12-20-0900.json"])
        XCTAssertFalse(fm.fileExists(atPath: expiredMD.path))
        XCTAssertFalse(fm.fileExists(atPath: expiredJSON.path))
        XCTAssertTrue(fm.fileExists(atPath: fresh.path), "未超时的当次导出不能被清理")
        XCTAssertTrue(fm.fileExists(atPath: unrelated.path), "非本应用导出的文件绝不能清理")
        XCTAssertTrue(fm.fileExists(atPath: foreignPrefix.path), "前缀相近但不是导出的文件不能清理")

        // 二次调用幂等：无更多可清理项。
        XCTAssertTrue(SessionExportTemporaryFiles.cleanup(directory: dir, now: now).isEmpty)
    }

    func testTemporaryFilesImmediateRemovalRejectsForeignNames() throws {
        let dir = temporaryDirectory()
        defer { try? FileManager.default.removeItem(at: dir) }
        let fm = FileManager.default
        let export = SessionExportTemporaryFiles.temporaryURL(filename: "法穿问答-2026-12-26-0900.txt", directory: dir)
        let userFile = dir.appendingPathComponent("user.txt")
        try Data("a".utf8).write(to: export)
        try Data("b".utf8).write(to: userFile)

        XCTAssertTrue(SessionExportTemporaryFiles.removeTemporaryFile(at: export))
        XCTAssertFalse(fm.fileExists(atPath: export.path))
        XCTAssertFalse(SessionExportTemporaryFiles.removeTemporaryFile(at: userFile), "非导出文件名必须拒绝删除")
        XCTAssertTrue(fm.fileExists(atPath: userFile.path))
    }
}
