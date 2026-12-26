import XCTest
@testable import FachuanKit

/// 2026-12-27 macOS 原生客户端 R1 修复：ContextUsage 百分比（MAC-R1-004）与
/// 历史分页守卫 / 新会话 `noMoreHistory`（MAC-R1-005）的行为契约。
final class MacR1AppModelFixesTests: XCTestCase {
    // MARK: - MAC-R1-004：ContextUsage.percent

    func testContextUsagePercentNeverRoundsPositiveUsageDownToZero() {
        // 真机复现：2282 / 1_000_000 = 0.2282% 旧逻辑 rounded() → 0（底栏显示空环 + 0%）。
        XCTAssertEqual(ContextUsage(used: 2282, total: 1_000_000).percent, 1)
        XCTAssertEqual(ContextUsage(used: 1, total: 1_000_000).percent, 1)
        XCTAssertEqual(ContextUsage(used: 9, total: 1_000).percent, 1)
        // 0 用量仍是 0（不伪造用量）。
        XCTAssertEqual(ContextUsage(used: 0, total: 1_000_000).percent, 0)
        // 负值/异常值夹到 0，不显示负数百分比。
        XCTAssertEqual(ContextUsage(used: -5, total: 100).percent, 0)
        // ≥ 1% 维持既有四舍五入口径（既有测试 1/3 → 33 不变）。
        XCTAssertEqual(ContextUsage(used: 1, total: 3).percent, 33)
        XCTAssertEqual(ContextUsage(used: 12, total: 100).percent, 12)
        XCTAssertEqual(ContextUsage(used: 250, total: 1_000).percent, 25)
        XCTAssertEqual(ContextUsage(used: 87, total: 100).percent, 87)
        // 超过 100% 保持真实值（UI 绘制时 clamp；不在这里抹平）。
        XCTAssertEqual(ContextUsage(used: 1_200, total: 1_000).percent, 120)
        // 未知 / 非法 total 保持 nil 语义。
        XCTAssertNil(ContextUsage().percent)
        XCTAssertNil(ContextUsage(used: 10, total: nil).percent)
        XCTAssertNil(ContextUsage(used: nil, total: 100).percent)
        XCTAssertNil(ContextUsage(used: 10, total: 0).percent)
        XCTAssertNil(ContextUsage(used: 10, total: -1).percent)
        // 真实 0.2% 用量的 tokenDetailText 仍透出原始计数，便于 tooltip 解释「1%」。
        XCTAssertEqual(ContextUsage(used: 2282, total: 1_000_000).tokenDetailText, "2282 / 1000000 tokens")
    }

    // MARK: - MAC-R1-005：hasOlderHistory 分页守卫

    @MainActor
    private func waitUntil(_ label: String, timeout: Duration = .seconds(3),
                           _ condition: @MainActor () async -> Bool) async throws {
        let end = ContinuousClock.now + timeout
        while !(await condition()) {
            if ContinuousClock.now >= end { throw SendIssue("等待超时：\(label)") }
            try await Task.sleep(for: .milliseconds(2))
        }
    }

    private func event(_ type: String, _ configure: (inout AgentStreamEvent) -> Void = { _ in }) -> AgentStreamEvent {
        var result = AgentStreamEvent(type: type)
        configure(&result)
        return result
    }

    @MainActor
    func testNewSessionFirstTurnNeverShowsLoadOlderButton() async throws {
        let mock = MockCopilotAPI(sessions: [], history: [:], pendingApprovals: [], pendingQuestions: [])
        let store = CopilotStore(api: mock)
        store.startDraft(scope: .chat)
        XCTAssertFalse(store.hasOlderHistory, "空白本地稿没有可翻页的历史")
        store.setDraftText("新会话首问", for: store.draftOwner)
        let task = try XCTUnwrap(store.submit(store.intent()))
        try await waitUntil("发送被接受") { await mock.sentCalls.count == 1 }
        // 绑定新会话后立刻已知「没有更早历史」，而非等到首轮 done 才纠正。
        XCTAssertTrue(store.noMoreHistory, "新会话首次绑定后应立刻标记 noMoreHistory")
        XCTAssertFalse(store.hasOlderHistory, "新会话不应出现「加载更早的消息」")

        await mock.yield(event("delta") { $0.content = "收到" })
        await mock.yield(event("done") { $0.messageId = 8; $0.finishReason = "ok" })
        await mock.finishStream()
        await task.value
        try await waitUntil("首轮完成") {
            store.messages.contains { $0.role == .assistant && !$0.streaming && $0.serverId != nil }
        }
        XCTAssertEqual(store.messages.count, 2)
        XCTAssertTrue(store.messages.contains { $0.serverId != nil }, "已完成一轮后本地确有 serverId")
        XCTAssertTrue(store.noMoreHistory)
        XCTAssertFalse(store.hasOlderHistory, "2 条消息的全新会话不得显示「加载更早的消息」")
    }

    @MainActor
    func testExplicitNewSessionMarksNoMoreHistoryAndHidesOlderEntry() async throws {
        let mock = MockCopilotAPI(
            sessions: [AgentSession(sessionId: "A", origin: "chat")],
            history: ["A": [AgentHistoryMessage(messageId: 1, role: "user", content: "旧问题")]],
            pendingApprovals: [],
            pendingQuestions: []
        )
        let store = CopilotStore(api: mock)
        await store.loadSessions()
        await store.selectSession("A")
        XCTAssertEqual(store.messages.count, 1)
        XCTAssertFalse(store.hasOlderHistory, "不足一页的历史不显示翻页入口")

        await store.newSession()
        let created = try XCTUnwrap(store.currentSessionId)
        XCTAssertNotEqual(created, "A")
        XCTAssertTrue(store.noMoreHistory, "显式新建会话没有任何历史")
        XCTAssertFalse(store.hasOlderHistory)
    }

    @MainActor
    func testFullPageSessionStillOffersPagingAndStopsAfterShortOlderPage() async throws {
        let latest = (1...200).map { AgentHistoryMessage(messageId: 100 + $0, role: "user", content: "问题\($0)") }
        let older: [AgentHistoryMessage] = [AgentHistoryMessage(messageId: 100, role: "user", content: "更早的问题")]
        let mock = MockCopilotAPI(
            sessions: [AgentSession(sessionId: "s1", origin: "chat")],
            history: ["s1": latest],
            pendingApprovals: [],
            pendingQuestions: []
        )
        await mock.setHistoryBefore(["s1": older])
        let store = CopilotStore(api: mock)
        await store.loadSessions()
        await store.selectSession("s1")
        XCTAssertEqual(store.messages.count, 200)
        XCTAssertFalse(store.noMoreHistory)
        XCTAssertTrue(store.hasOlderHistory, "满一页且未到头才允许翻页")

        await store.loadOlderHistory()
        XCTAssertEqual(store.messages.count, 201)
        XCTAssertTrue(store.noMoreHistory)
        XCTAssertFalse(store.hasOlderHistory, "翻到不足一页的旧页后入口消失")
    }

    @MainActor
    func testShortHistoryMarkedCompleteAndNeverShowsPagingEntry() async throws {
        let mock = MockCopilotAPI(
            sessions: [AgentSession(sessionId: "s1", origin: "chat")],
            history: ["s1": [
                AgentHistoryMessage(messageId: 1, role: "user", content: "问"),
                AgentHistoryMessage(messageId: 2, role: "assistant", content: "答"),
            ]],
            pendingApprovals: [],
            pendingQuestions: []
        )
        let store = CopilotStore(api: mock)
        await store.loadSessions()
        await store.selectSession("s1")
        XCTAssertEqual(store.messages.count, 2)
        XCTAssertTrue(store.noMoreHistory)
        XCTAssertFalse(store.hasOlderHistory)
    }

    // MARK: - 静态源码守卫（GUI 验收 / 菜单 AX 不可离线时的可机检契约）

    /// `.../native/apple/FachuanKit/Tests/FachuanKitTests/<file>` → `.../native/apple`
    private static let appleRoot = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent() // FachuanKitTests
        .deletingLastPathComponent() // Tests
        .deletingLastPathComponent() // FachuanKit
        .deletingLastPathComponent() // apple

    private func source(_ relativePath: String) throws -> String {
        try String(contentsOf: Self.appleRoot.appendingPathComponent(relativePath), encoding: .utf8)
    }

    /// MAC-R1-003：两个 WindowGroup 各挂一份 `.commands` 会让 SwiftUI 合并成双份菜单项。
    /// 锁定 `FachuanApp.swift` 全文件只有一次 `.commands` 声明，且挂在 `mainWindow` 上。
    func testFachuanAppDeclaresCommandsExactlyOnceOnMainWindow() throws {
        let app = try source("Apps/Shared/FachuanApp.swift")
        let declarations = app.components(separatedBy: .newlines)
            .filter { $0.trimmingCharacters(in: .whitespaces).hasPrefix(".commands") }
        XCTAssertEqual(declarations.count, 1, "FachuanApp 只允许一次 .commands（否则编辑/显示菜单成组重复，MAC-R1-003）")
        XCTAssertTrue(app.contains("mainWindow\n            .commands { FachuanCommands(settings: settings, model: model) }"))
        XCTAssertFalse(
            app.contains("WindowGroup(\"独立办案窗口\", id: \"secondary-bot\")") && app.contains("\n        .commands"),
            "secondary-bot 不得再挂第二份 .commands"
        )
    }

    /// MAC-R1-010：`@FocusedValue` 为 nil 时「停止生成」不得无条件 fail-open，需回退看 key window 的窗口令牌。
    func testStopStreamingCommandIsFailClosedWithoutWindowToken() throws {
        let commands = try source("Apps/macOS/Commands.swift")
        XCTAssertFalse(
            commands.contains("windowCommands.map { $0.isStreaming } ?? true"),
            "canStopStreaming 不得再无条件 fail-open"
        )
        XCTAssertTrue(commands.contains("NSApp?.keyWindow?.fachuanWindowToken != nil"), "应回退到 key window 窗口令牌判定")
    }

    /// MAC-R1-002：`⌘,` 兜底不得再用同步 NotificationCenter.post（新窗口未建好会丢），必须走持久请求标记。
    func testOpenSettingsFallbackUsesPersistentRequestInsteadOfSyncNotification() throws {
        let commands = try source("Apps/macOS/Commands.swift")
        XCTAssertFalse(
            commands.contains("NotificationCenter.default.post(name: .fachuanOpenSettings"),
            "performOpenSettings 不得再同步 post .fachuanOpenSettings"
        )
        XCTAssertTrue(commands.contains("model.requestOpenSettings()"))
        let app = try source("Apps/Shared/FachuanApp.swift")
        XCTAssertTrue(app.contains("model.consumeOpenSettingsRequest()"))
        XCTAssertTrue(app.contains("model.requestOpenSettings()"))
    }

    /// MAC-R1-009 / QUALITY §2.3：AppModel 的 9 个系统通知 observer 必须在 deinit 统一 removeObserver。
    func testAppModelRemovesSystemNotificationObserversInDeinit() throws {
        let model = try source("Apps/Shared/AppModel.swift")
        XCTAssertTrue(model.contains("final class AppSystemObserverBag"))
        XCTAssertTrue(model.contains("systemObservers.removeAll()"))
        XCTAssertTrue(model.contains("deinit {\n        #if os(macOS)\n        systemObservers.removeAll()"))
        XCTAssertFalse(model.contains("screenLockObservers"), "旧无移除句柄数组已废弃")
        XCTAssertFalse(model.contains("workspaceObservers"), "旧无移除句柄数组已废弃")
        XCTAssertFalse(model.contains("displayAccessibilityObservers"), "旧无移除句柄数组已废弃")
    }

    /// MAC-R1-006：attach 必须在默认开启时请求一次通知授权；SystemNotificationSink 须有宿主守卫。
    func testAttachRequestsNotificationAuthorizationAndSinkIsHostGuarded() throws {
        let model = try source("Apps/Shared/AppModel.swift")
        XCTAssertTrue(model.contains("requestInitialNotificationAuthorizationIfNeeded()"))
        let bridge = try source("Apps/Shared/NotificationCenterBridge.swift")
        XCTAssertTrue(bridge.contains("Bundle.main.bundleURL.pathExtension == \"app\""))
        XCTAssertTrue(bridge.contains("authorizationState()"))
    }

    /// QUALITY §0 #4：主窗口与副窗口 bootstrap 都必须并行发起三路加载，不得再串行 await。
    func testBootstrapLoadsBackandsSessionsAndScopesConcurrently() throws {
        let model = try source("Apps/Shared/AppModel.swift")
        XCTAssertTrue(model.contains("async let backends: Void = created.loadBackends()"))
        XCTAssertTrue(model.contains("async let sessions: Void = created.loadSessions()"))
        XCTAssertTrue(model.contains("async let scopes: Void = created.loadScopeOptions()"))
        let auth = try source("Apps/Shared/AppModel+AuthAndWeb.swift")
        XCTAssertTrue(auth.contains("async let backends: Void = secondary.loadBackends()"))
        XCTAssertTrue(auth.contains("async let sessions: Void = secondary.loadSessions()"))
        XCTAssertTrue(auth.contains("async let scopes: Void = secondary.loadScopeOptions()"))
    }
}
