import XCTest
@testable import FachuanKit

/// 2026-12-27 macOS R2 回归：R2-007 轮次大纲 popover 行缺 HH:mm。
///
/// 根因：`Transcript.userBubble` 构造实时用户气泡时未赋 `createdAt`，而 `TurnOutline.build`
/// 取用户消息的 `createdAt` 作为 `TurnOutlineItem.at`；实时发的轮次 `at` 恒 nil → 行右侧无时间。
/// 修复：`userBubble(id:content:createdAt:)` 增加默认 nil 参数兼容旧调用，实时发送两处调用点
/// 显式传创建时刻并保留首次入列的时间；历史回放继续使用服务端 `created_at`。
@MainActor
final class MacR2RealtimeUserTimestampTests: XCTestCase {
    private func waitUntil(_ label: String, timeout: Duration = .seconds(3),
                           _ condition: @MainActor () async -> Bool) async throws {
        let end = ContinuousClock.now + timeout
        while !(await condition()) {
            if ContinuousClock.now >= end { throw SendIssue("等待超时：\(label)") }
            try await Task.sleep(for: .milliseconds(2))
        }
    }

    // MARK: - Transcript.userBubble

    func testUserBubbleCarriesExplicitCreatedAtAndDefaultsToNil() {
        let fixed = Date(timeIntervalSince1970: 1_800_000_000)
        let stamped = Transcript.userBubble(id: "u-1", content: "问题", createdAt: fixed)
        XCTAssertEqual(stamped.createdAt, fixed)
        XCTAssertEqual(stamped.role, .user)
        XCTAssertEqual(stamped.content, "问题")

        let legacy = Transcript.userBubble(id: "u-2", content: "旧调用")
        XCTAssertNil(legacy.createdAt, "默认参数保持旧调用兼容，不伪造时间")
    }

    func testTurnOutlineProducesAtWhenUserBubbleHasCreatedAt() {
        let fixed = Date(timeIntervalSince1970: 1_800_000_000)
        let messages = [
            Transcript.userBubble(id: "u-1", content: "问题一", createdAt: fixed),
            CopilotMessage(id: "a-1", role: .assistant, content: "回答一", agentKind: "pi"),
            Transcript.userBubble(id: "u-2", content: "问题二", createdAt: fixed.addingTimeInterval(60)),
            CopilotMessage(id: "a-2", role: .assistant, content: "回答二", agentKind: "pi"),
        ]
        let outline = TurnOutline.build(from: messages)
        XCTAssertEqual(outline.count, 2)
        XCTAssertEqual(outline[0].at, fixed)
        XCTAssertEqual(outline[1].at, fixed.addingTimeInterval(60))
        XCTAssertNotNil(TurnOutline.clockText(for: outline[0].at), "带 createdAt 的轮次必须能格式化 HH:mm")
        XCTAssertNotNil(TurnOutline.clockText(for: outline[1].at))
    }

    // MARK: - 实时发送路径

    func testRealtimeSentUserBubbleHasCreatedAtAndKeepsItThroughWireBuild() async throws {
        let mock = MockCopilotAPI(
            sessions: [AgentSession(sessionId: "s1", origin: "chat")],
            history: [:],
            pendingApprovals: [],
            pendingQuestions: []
        )
        let store = CopilotStore(api: mock)
        await store.loadSessions()
        await store.selectSession("s1")
        store.selectedBackend = "pi"
        store.selectedModel = "kimi-test"

        let before = Date()
        store.send(text: "实时提问", attachments: [])
        let userAfterStart = try XCTUnwrap(store.messages.first(where: { $0.role == .user }))
        let createdAt = try XCTUnwrap(userAfterStart.createdAt, "startStream 入列的用户气泡必须带创建时刻")
        XCTAssertGreaterThanOrEqual(createdAt, before)
        XCTAssertLessThanOrEqual(createdAt, Date())

        try await waitUntil("真正发送") { await mock.sentCalls.count == 1 }
        // openStream 会用最终 wire 重建同一气泡（重算引用块/附件行），必须保留首次入列的时间。
        let userAfterWire = try XCTUnwrap(store.messages.first(where: { $0.role == .user }))
        XCTAssertEqual(userAfterWire.createdAt, createdAt, "wire 重编码不得丢/改提问时间")

        await mock.yield(event("delta") { $0.content = "回答" })
        await mock.yield(event("done") { $0.messageId = 12 })
        await mock.finishStream()
        try await waitUntil("完成") { !store.isStreaming }

        let outline = TurnOutline.build(from: store.messages)
        XCTAssertEqual(outline.count, 1)
        XCTAssertEqual(outline[0].at, createdAt, "实时轮次大纲行必须拿到提问时刻（popover 显示 HH:mm）")
        XCTAssertNotNil(TurnOutline.clockText(for: outline[0].at))
    }

    // MARK: - 历史回放路径

    func testHistoryUserRowStillCarriesServerCreatedAt() throws {
        let rows = [
            AgentHistoryMessage(
                messageId: 7,
                role: "user",
                content: "历史提问",
                createdAt: "2026-12-27T19:23:30+00:00"
            ),
            AgentHistoryMessage(
                messageId: 8,
                role: "assistant",
                content: "历史回答",
                agentKind: "pi",
                createdAt: "2026-12-27T19:23:35+00:00"
            ),
        ]
        let messages = Transcript.historyToMessages(rows)
        let user = try XCTUnwrap(messages.first(where: { $0.role == .user }))
        XCTAssertNotNil(user.createdAt, "历史 user 气泡必须带服务端 created_at")
        let outline = TurnOutline.build(from: messages)
        XCTAssertEqual(outline.first?.at, user.createdAt)
        XCTAssertNotNil(TurnOutline.clockText(for: outline.first?.at))
    }

    private func event(_ type: String, _ configure: (inout AgentStreamEvent) -> Void = { _ in }) -> AgentStreamEvent {
        var result = AgentStreamEvent(type: type)
        configure(&result)
        return result
    }
}
