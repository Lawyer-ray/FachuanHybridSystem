import XCTest
@testable import FachuanKit

/// 2026-12-27 macOS R2 回归：R2-006 历史分页入口（旧会话满页时 `hasOlderHistory` / `noMoreHistory`）。
///
/// 旧实现把「是否还有更早」绑在 `messages.count >= 200` 且 `noMoreHistory` 只置 true 不复位：
/// 1. 服务端恰好返回 200 行时，本地合并会按 `superseded` 过滤/去重，合并后条数 < 200 →
///    真实还有更早历史却把「加载更早的消息」藏掉；
/// 2. 先按短历史选中过（`noMoreHistory = true`），之后会话在服务端变长再选中，标记从不复位 → 入口永不出现。
/// 修复后改用显式分页状态（`serverHasOlderHistory` + 双向同步 `noMoreHistory`），且不再要求 `messages.count >= 200`。
@MainActor
final class MacR2HistoryPagingTests: XCTestCase {
    private static let pageSize = 200

    private func userRows(_ ids: ClosedRange<Int>, superseded: Set<Int> = []) -> [AgentHistoryMessage] {
        ids.map { id in
            AgentHistoryMessage(
                messageId: id,
                role: "user",
                content: "问题\(id)",
                metadata: superseded.contains(id) ? ["superseded": .bool(true)] : nil
            )
        }
    }

    private func waitUntil(_ label: String, timeout: Duration = .seconds(3),
                           _ condition: @MainActor () async -> Bool) async throws {
        let end = ContinuousClock.now + timeout
        while !(await condition()) {
            if ContinuousClock.now >= end { throw SendIssue("等待超时：\(label)") }
            try await Task.sleep(for: .milliseconds(2))
        }
    }

    // MARK: - 根因 1：服务端返回恰好 200 行但本地合并后条数 < 200

    func testServerReturns200RowsWithSupersededFilteredStillOffersPaging() async {
        // 服务端返回恰好 200 行（满页）；其中 2 行 metadata.superseded=true 被 merge 过滤 →
        // 本地 messages.count = 198 < 200。旧判据 `messages.count >= 200` 会把入口藏掉。
        let rows = userRows(1...200, superseded: [50, 51])
        let mock = MockCopilotAPI(
            sessions: [AgentSession(sessionId: "s1", origin: "chat")],
            history: ["s1": rows],
            pendingApprovals: [],
            pendingQuestions: []
        )
        // 更早一页只有 3 条 → 翻一页即到头。
        await mock.setHistoryBefore(["s1": userRows(1...3)])
        let store = CopilotStore(api: mock)
        await store.loadSessions()
        await store.selectSession("s1")

        XCTAssertEqual(store.messages.count, 198, "superseded 行不进转录")
        XCTAssertFalse(store.noMoreHistory, "首屏返回满一页，服务端大概率还有更早历史")
        XCTAssertTrue(store.hasOlderHistory, "合并后条数 < 200 不得误判为到头")
        XCTAssertFalse(store.isHistoryWindowComplete, "满页未翻到头 → 历史窗口不完整（评审/综合须阻断）")

        await store.loadOlderHistory()
        XCTAssertTrue(store.noMoreHistory, "翻到不足一页的旧页后到头")
        XCTAssertFalse(store.hasOlderHistory)
        XCTAssertTrue(store.isHistoryWindowComplete)
    }

    func testExactly200RowsOffersPaging() async {
        let mock = MockCopilotAPI(
            sessions: [AgentSession(sessionId: "s1", origin: "chat")],
            history: ["s1": userRows(1...200)],
            pendingApprovals: [],
            pendingQuestions: []
        )
        let store = CopilotStore(api: mock)
        await store.loadSessions()
        await store.selectSession("s1")

        XCTAssertEqual(store.messages.count, 200)
        XCTAssertFalse(store.noMoreHistory)
        XCTAssertTrue(store.hasOlderHistory)
    }

    func test199RowsMarksCompleteAndHidesPaging() async {
        let mock = MockCopilotAPI(
            sessions: [AgentSession(sessionId: "s1", origin: "chat")],
            history: ["s1": userRows(1...199)],
            pendingApprovals: [],
            pendingQuestions: []
        )
        let store = CopilotStore(api: mock)
        await store.loadSessions()
        await store.selectSession("s1")

        XCTAssertEqual(store.messages.count, 199)
        XCTAssertTrue(store.noMoreHistory, "不足一页即到头")
        XCTAssertFalse(store.hasOlderHistory)
        XCTAssertTrue(store.isHistoryWindowComplete)
    }

    // MARK: - 根因 2：noMoreHistory 单向标记不复位

    func testSessionThatGrewFromShortToFullPageResetsNoMoreHistoryOnReselect() async {
        let mock = MockCopilotAPI(
            sessions: [AgentSession(sessionId: "s1", origin: "chat")],
            history: ["s1": userRows(1...2)],
            pendingApprovals: [],
            pendingQuestions: []
        )
        let store = CopilotStore(api: mock)
        await store.loadSessions()
        await store.selectSession("s1")
        XCTAssertTrue(store.noMoreHistory, "最初只有 2 条 → 短历史")
        XCTAssertFalse(store.hasOlderHistory)

        // 会话在服务端变长到满页（例如另一端持续发送）后再次选中。
        await mock.setHistory(userRows(1...200), for: "s1")
        await store.selectSession("s1")

        XCTAssertEqual(store.messages.count, 200)
        XCTAssertFalse(store.noMoreHistory, "首屏满页必须把旧的 noMoreHistory=true 复位为 false")
        XCTAssertTrue(store.hasOlderHistory, "旧会话变长后翻页入口必须重新出现")
    }

    // MARK: - 分页满页继续保留入口，短页收口

    func testFullOlderPageKeepsPagingAndShortOlderPageStopsIt() async {
        let mock = MockCopilotAPI(
            sessions: [AgentSession(sessionId: "s1", origin: "chat")],
            history: ["s1": userRows(201...400)],
            pendingApprovals: [],
            pendingQuestions: []
        )
        // 第一页更早历史也是满页（200 条）→ 仍可能有更早历史。
        await mock.setHistoryBefore(["s1": userRows(1...200)])
        let store = CopilotStore(api: mock)
        await store.loadSessions()
        await store.selectSession("s1")
        XCTAssertTrue(store.hasOlderHistory)

        await store.loadOlderHistory()
        XCTAssertEqual(store.messages.count, 400)
        XCTAssertFalse(store.noMoreHistory, "翻回的旧页仍是满页 → 不能判到头")
        XCTAssertTrue(store.hasOlderHistory)

        // 再翻一页只返回 50 条 → 到头，入口消失；后续翻页不再发请求。
        await mock.setHistoryBefore(["s1": userRows(401...450)])
        await store.loadOlderHistory()
        XCTAssertEqual(store.messages.count, 450)
        XCTAssertTrue(store.noMoreHistory)
        XCTAssertFalse(store.hasOlderHistory)
        let beforeCalls = await mock.historyCalls.count
        await store.loadOlderHistory()
        let afterCalls = await mock.historyCalls.count
        XCTAssertEqual(afterCalls, beforeCalls, "到头后不得再请求更早历史")
    }

    // MARK: - 新会话 / 空白稿仍不显示入口

    func testFreshDraftAndNewlyBoundSessionNeverOfferPaging() async throws {
        let mock = MockCopilotAPI(
            sessions: [],
            history: [:],
            pendingApprovals: [],
            pendingQuestions: []
        )
        let store = CopilotStore(api: mock)
        store.startDraft(scope: .chat)
        XCTAssertFalse(store.hasOlderHistory)

        store.setDraftText("新会话首问", for: store.draftOwner)
        let task = try XCTUnwrap(store.submit(store.intent()))
        try await waitUntil("发送被接受") { await mock.sentCalls.count == 1 }
        XCTAssertTrue(store.noMoreHistory)
        XCTAssertFalse(store.hasOlderHistory)

        await mock.yield(event("delta") { $0.content = "收到" })
        await mock.yield(event("done") { $0.messageId = 42 })
        await mock.finishStream()
        await task.value
        try await waitUntil("首轮完成") {
            store.messages.contains { $0.role == .assistant && !$0.streaming && $0.serverId != nil }
        }
        XCTAssertFalse(store.hasOlderHistory, "2 条消息的全新会话不得显示「加载更早的消息」")
        XCTAssertTrue(store.isHistoryWindowComplete)
    }

    private func event(_ type: String, _ configure: (inout AgentStreamEvent) -> Void = { _ in }) -> AgentStreamEvent {
        var result = AgentStreamEvent(type: type)
        configure(&result)
        return result
    }
}
