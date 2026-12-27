import XCTest
@testable import FachuanKit

/// 2026-12-27 macOS 原生客户端 R2：
/// - NOW-2 三类通知（回答完成 / 审批到达 / 提问到达）的固定通用文案、去重键与不泄密约束；
/// - NOW-3 运行中防睡眠状态机（`PowerAssertionState`，begin/end 闭包注入计数）；
/// - `CopilotStore.onRunFinished` / `onActiveRunCountChanged` 钩子（成功/失败/停止各一次，绝不携带正文）。
@MainActor
final class MacR2NoticesPowerTests: XCTestCase {
    // MARK: - Helpers

    private func api() -> MockCopilotAPI {
        MockCopilotAPI(
            sessions: [
                AgentSession(sessionId: "A", origin: "case", caseId: 1, scopeName: "示例采购"),
                AgentSession(sessionId: "B", origin: "chat"),
            ],
            history: [:],
            pendingApprovals: [],
            pendingQuestions: []
        )
    }

    private func event(_ type: String, _ configure: (inout AgentStreamEvent) -> Void = { _ in }) -> AgentStreamEvent {
        var result = AgentStreamEvent(type: type)
        configure(&result)
        return result
    }

    private func until(_ label: String, timeout: Duration = .seconds(3),
                       _ condition: @MainActor () async -> Bool) async throws {
        let end = ContinuousClock.now + timeout
        while !(await condition()) {
            if ContinuousClock.now >= end { throw SendIssue("等待超时：\(label)") }
            try await Task.sleep(for: .milliseconds(2))
        }
    }

    // MARK: - NOW-2：固定通用文案与去重键

    func testAppNoticeCopyIsFixedGenericAndNeverCarriesSensitiveText() {
        // 回答完成三类终态：文案互不相同且固定。
        XCTAssertEqual(AppNoticeCopy.answerTitle(.completed), "回答已完成")
        XCTAssertEqual(AppNoticeCopy.answerTitle(.failed), "回答生成失败")
        XCTAssertEqual(AppNoticeCopy.answerTitle(.stopped), "回答已停止")
        XCTAssertEqual(AppNoticeCopy.answerBody(.completed), "法穿已回答，打开查看。")
        XCTAssertEqual(AppNoticeCopy.answerBody(.failed), "本轮回答未完成，打开法穿查看。")
        XCTAssertEqual(AppNoticeCopy.answerBody(.stopped), "本轮回答已停止，打开法穿查看。")
        // 审批/提问：固定文案，不写工具名/参数/提问正文/案名/文件名。
        XCTAssertEqual(AppNoticeCopy.pendingTitle(.approval), "需要审批")
        XCTAssertEqual(AppNoticeCopy.pendingTitle(.question), "需要回答提问")
        XCTAssertEqual(AppNoticeCopy.pendingBody(.approval), "有一项操作等待你确认，打开法穿查看。")
        XCTAssertEqual(AppNoticeCopy.pendingBody(.question), "有一个提问等待你回答，打开法穿查看。")
        let allCopy = [
            AppNoticeCopy.answerTitle(.completed), AppNoticeCopy.answerBody(.completed),
            AppNoticeCopy.answerTitle(.failed), AppNoticeCopy.answerBody(.failed),
            AppNoticeCopy.answerTitle(.stopped), AppNoticeCopy.answerBody(.stopped),
            AppNoticeCopy.pendingTitle(.approval), AppNoticeCopy.pendingBody(.approval),
            AppNoticeCopy.pendingTitle(.question), AppNoticeCopy.pendingBody(.question),
        ]
        let forbidden = ["示例采购", "示例合同.pdf", "write_file", "tool_arg", "提问正文", "案名", "会话标题"]
        for text in allCopy {
            for secret in forbidden {
                XCTAssertFalse(text.contains(secret), "通知文案不得包含敏感字段：\(secret)")
            }
        }
    }

    func testNoticeDeduplicatorCapsAndRemovesKeys() {
        var dedupe = NoticeDeduplicator(capacity: 3)
        XCTAssertTrue(dedupe.insert("k1"))
        XCTAssertFalse(dedupe.insert("k1"), "重复键不再提醒")
        XCTAssertTrue(dedupe.insert("k2"))
        XCTAssertTrue(dedupe.insert("k3"))
        XCTAssertEqual(dedupe.count, 3)
        // 超上限先进先出淘汰最旧键；被淘汰的键再次出现重新允许（有上限、不无限增长）。
        XCTAssertTrue(dedupe.insert("k4"))
        XCTAssertEqual(dedupe.count, 3)
        XCTAssertFalse(dedupe.contains("k1"))
        XCTAssertTrue(dedupe.insert("k1"))
        // remove 后可再次 insert；removeAll 清空。
        dedupe.remove("k1")
        XCTAssertTrue(dedupe.insert("k1"))
        dedupe.remove("不存在")
        dedupe.removeAll()
        XCTAssertEqual(dedupe.count, 0)

        // 去重键包含账号/类型/会话/条目；不同维度互不坍缩。
        let answerKey = AppNoticeCopy.answerDedupeKey(accountID: "acc", sessionId: "S", runId: UUID(uuidString: "00000000-0000-4000-8000-000000000001")!)
        XCTAssertTrue(answerKey.hasPrefix("acc|answer|S|"))
        let ap = AppNoticeCopy.pendingDedupeKey(accountID: "acc", kind: .approval, sessionId: "S", itemID: "ap-1")
        let q = AppNoticeCopy.pendingDedupeKey(accountID: "acc", kind: .question, sessionId: "S", itemID: "ap-1")
        let otherAccount = AppNoticeCopy.pendingDedupeKey(accountID: "acc2", kind: .approval, sessionId: "S", itemID: "ap-1")
        XCTAssertNotEqual(ap, q)
        XCTAssertNotEqual(ap, otherAccount)
        XCTAssertEqual(ap, "acc|pending|approval|S|ap-1")
    }

    // MARK: - NOW-3：PowerAssertionState 幂等

    func testPowerAssertionStateBeginsOnceAndEndsOnceAcrossRunCountChanges() {
        var begins = 0, ends = 0
        let state = PowerAssertionState(begin: { begins += 1 }, end: { ends += 1 })
        XCTAssertFalse(state.isHolding)
        XCTAssertFalse(PowerAssertionState.shouldHold(activeRuns: 0))

        // 0 → 1：begin 一次。
        state.update(activeRuns: 1)
        XCTAssertTrue(state.isHolding)
        XCTAssertEqual(begins, 1)
        XCTAssertEqual(ends, 0)
        // 1 → 2 → 1：重复变化不重复 begin。
        state.update(activeRuns: 2)
        state.update(activeRuns: 1)
        XCTAssertEqual(begins, 1)
        XCTAssertEqual(ends, 0)
        // 1 → 0：end 一次。
        state.update(activeRuns: 0)
        XCTAssertFalse(state.isHolding)
        XCTAssertEqual(begins, 1)
        XCTAssertEqual(ends, 1)
        // 0 → 0 / 负数 / 重复 release：全部幂等。
        state.update(activeRuns: 0)
        state.update(activeRuns: -3)
        state.release()
        XCTAssertEqual(begins, 1)
        XCTAssertEqual(ends, 1)
        // 再开始 → 再 end 一次（新一波运行）。
        state.update(activeRuns: 3)
        state.release()
        XCTAssertEqual(begins, 2)
        XCTAssertEqual(ends, 2)
        XCTAssertEqual(state.beginCount, 2)
        XCTAssertEqual(state.endCount, 2)
    }

    // MARK: - NOW-2：CopilotStore.onRunFinished（成功/失败/停止各一次，不泄密）

    func testRunFinishedFiresOnceForSuccessfulTurnAndCarriesOnlyOpaqueIDs() async throws {
        let mock = api(), store = CopilotStore(api: mock)
        await store.selectSession("A")
        var notices: [RunFinishNotice] = []
        store.onRunFinished = { notices.append($0) }

        store.setDraftText("示例问题：请核对演示合同", for: store.draftOwner)
        let task = try XCTUnwrap(store.submit(store.intent()))
        try await until("发出") { await mock.sentCalls.count == 1 }
        await mock.yield(event("delta") { $0.content = "示例回答正文" })
        await mock.yield(event("done") { $0.messageId = 8; $0.finishReason = "ok" })
        await mock.finishStream()
        await task.value
        try await until("终态回调") { notices.count == 1 }

        XCTAssertEqual(notices.first?.sessionId, "A")
        XCTAssertEqual(notices.first?.outcome, .completed)
        // 同一 run 重复触发（例如再走一次 completeAnswer/对账）不重复回调。
        let run = try XCTUnwrap(store.runtime.turn)
        store.finalizeRunNotice(store.runtime, run, outcome: .completed)
        store.finalizeRunNotice(store.runtime, run, outcome: .failed)
        XCTAssertEqual(notices.count, 1, "同一 run 只回调一次")

        // 载荷只有不透明 ID + 结果枚举：字符串化后不含提问/回答/会话标题等正文。
        let reflection = String(describing: notices[0])
        XCTAssertFalse(reflection.contains("示例回答正文"))
        XCTAssertFalse(reflection.contains("演示合同"))
        XCTAssertFalse(reflection.contains("示例采购"))
    }

    func testRunFinishedFiresWithFailedOutcomeWhenStreamErrorsMidway() async throws {
        let mock = api(), store = CopilotStore(api: mock)
        await store.selectSession("A")
        var notices: [RunFinishNotice] = []
        store.onRunFinished = { notices.append($0) }

        store.setDraftText("会失败的提问", for: store.draftOwner)
        let task = try XCTUnwrap(store.submit(store.intent()))
        try await until("发出") { await mock.sentCalls.count == 1 }
        await mock.yield(event("delta") { $0.content = "半截" })
        await mock.finishStream(throwing: .network("断线"))
        await task.value
        try await until("失败终态回调") { notices.count == 1 }
        XCTAssertEqual(notices.first?.sessionId, "A")
        XCTAssertEqual(notices.first?.outcome, .failed)
    }

    func testRunFinishedFiresWithStoppedOutcomeWhenUserStopsSubmittedRun() async throws {
        let mock = api(), store = CopilotStore(api: mock)
        await store.selectSession("A")
        var notices: [RunFinishNotice] = []
        store.onRunFinished = { notices.append($0) }

        store.send(text: "要停止的提问")
        try await until("发出") { await mock.sentCalls.count == 1 }
        await mock.yield(event("meta") { $0.runId = "run-1" }, id: 1)
        try await until("首帧") { store.lastEventId == 1 }
        store.stop()
        try await until("停止终态回调") { notices.count == 1 }
        XCTAssertEqual(notices.first?.sessionId, "A")
        XCTAssertEqual(notices.first?.outcome, .stopped)
        XCTAssertEqual(notices.count, 1)
    }

    // MARK: - NOW-3：CopilotStore.onActiveRunCountChanged

    func testActiveRunCountCallbackTracksStartFinishStopAndInvalidate() async throws {
        let mock = api(), store = CopilotStore(api: mock)
        await store.selectSession("A")
        var counts: [Int] = []
        store.onActiveRunCountChanged = { counts.append($0) }

        store.send(text: "甲轮")
        try await until("A 发出") { await mock.sentCalls.count == 1 }
        XCTAssertEqual(counts.last, 1)
        XCTAssertEqual(store.activeRunCount, 1)

        // 并发第二会话：1 → 2。
        await store.selectSession("B")
        store.send(text: "乙轮")
        try await until("B 发出") { await mock.sentCalls.count == 2 }
        XCTAssertEqual(counts.last, 2)

        // A 完成 → 2 → 1。
        await mock.yield(event("done") { $0.messageId = 11 }, session: "A")
        await mock.finishStream(session: "A")
        try await until("A 结束") { store.activeRunCount == 1 }
        XCTAssertEqual(counts.last, 1)

        // B 停止 → 1 → 0。
        await store.selectSession("B")
        store.stop()
        try await until("B 释放") { store.activeRunCount == 0 }
        XCTAssertEqual(counts.last, 0)

        // 再开一轮后 invalidate：归零兜底（释放防睡眠断言）。
        store.send(text: "丙轮")
        try await until("再发出") { await mock.sentCalls.count == 3 }
        XCTAssertEqual(counts.last, 1)
        store.invalidate()
        XCTAssertEqual(counts.last, 0)
        XCTAssertEqual(store.activeRunCount, 0)
    }
}
