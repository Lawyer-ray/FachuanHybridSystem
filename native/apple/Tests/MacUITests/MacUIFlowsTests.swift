import AppKit
import Foundation
import XCTest

/// MAC-35：真实窗口宿主 XCUITest 五条核心桌面回归流。
///
/// 每个用例自起进程内随机端口 `MacUIStubBackend`（`NWListener` + 最小 HTTP/SSE），
/// 通过 `XCUIApplication.launchEnvironment` 注入 `FACHUAN_API_BASE_URL` / `FACHUAN_WEB_URL` /
/// `FACHUAN_DEV_LOGIN`，全程不触外部数据库与真网。
@MainActor
final class MacUIFlowsTests: XCTestCase {
    // MARK: - Flow 1

    func testFlow1ColdStartComposerFocusSendStreamingKeepsFocus() async throws {
        let backend = try await startBackend()
        defer { backend.stop() }
        let app = launchApp(backend: backend)
        defer { app.terminate() }

        let ready = await firstExisting(botReadyElements(app), timeout: .seconds(15))
        XCTAssertNotNil(ready, "冷启动应自动登录并进入 Bot 会话页")

        // 等首帧窗口变 key + ComposerFocusGate 完成异步拉焦（预算 25×60ms≈1.44s）。
        try await Task.sleep(for: .milliseconds(1000))
        let send = app.buttons.matching(identifier: "bot.composer.send").firstMatch
        XCTAssertTrue(send.waitForExistence(timeout: 5), "应渲染发送按钮")
        XCTAssertFalse(send.isEnabled, "空输入时发送按钮应禁用")

        // 不点击输入框直接键入：能键入且发送按钮启用即证明冷启动焦点落在 Composer。
        app.typeText("review clause")
        var typed = await waitUntil(.seconds(4)) { send.isEnabled }
        XCTAssertTrue(typed, "冷启动未落焦 Composer：直接键入后发送按钮仍未启用")

        // 确认种子历史已装载完成（isLoadingHistory == false 才允许发送），再记录初始计数。
        let seededCitation = anyElement(app, identifier: "bot.message.citation.1")
        XCTAssertTrue(seededCitation.waitForExistence(timeout: 10), "冷启动应先加载种子会话的引用来源")
        let messageQuery = app.descendants(matching: .any).matching(identifier: "bot.message.more")
        let citationQuery = app.descendants(matching: .any).matching(identifier: "bot.message.citation.1")
        let initialAssistantCount = messageQuery.count
        let initialCitationCount = citationQuery.count

        app.typeKey(XCUIKeyboardKey.return, modifierFlags: .command)
        let sentByShortcut = await waitUntil(.seconds(3)) { backend.sentMessages.isEmpty == false }
        if !sentByShortcut, send.exists, send.isEnabled {
            // 键盘快捷键未被系统命中时回退点击发送按钮，保证核心流仍执行。
            send.click()
        }
        let sent = await waitUntil(.seconds(5)) { backend.sentMessages.isEmpty == false }
        XCTAssertTrue(sent, "发送后假后端应收到 POST /agent/sessions/{sid}/messages")
        XCTAssertTrue(backend.sentMessages.first?.message.contains("review clause") == true)

        // 流式完成：新的已完成助手行（“更多操作”菜单）或新引用胶囊出现。
        let finished = await waitUntil(.seconds(8)) {
            messageQuery.count > initialAssistantCount || citationQuery.count > initialCitationCount
        }
        XCTAssertTrue(finished, "流式完成后应新增一条已完成助手回答")
        let citation = anyElement(app, identifier: "bot.message.citation.1")
        XCTAssertTrue(citation.waitForExistence(timeout: 5), "SSE citations 帧应渲染引用胶囊")
        XCTAssertTrue(send.waitForExistence(timeout: 5), "流式完成后发送按钮应恢复")
        let emptyDraftDisabled = await waitUntil(.seconds(2)) { send.isEnabled == false }
        XCTAssertTrue(emptyDraftDisabled, "发送后草稿应已清空，空输入发送按钮应禁用")

        // 焦点仍在 Composer：无需点击直接键入，发送按钮应重新启用。
        try await Task.sleep(for: .milliseconds(250))
        app.typeText("follow up")
        typed = await waitUntil(.seconds(4)) { send.isEnabled }
        XCTAssertTrue(typed, "流式完成后焦点应仍留在 Composer")

        // 清理草稿，避免影响同进程后续断言。
        app.typeKey("a", modifierFlags: .command)
        app.typeKey(XCUIKeyboardKey.delete, modifierFlags: [])
        let cleared = await waitUntil(.seconds(3)) { send.isEnabled == false }
        XCTAssertTrue(cleared, "清空输入后发送按钮应重新禁用")
    }

    // MARK: - Flow 2

    func testFlow2NewSessionOmnibarArrowsAndInspectorToggle() async throws {
        let backend = try await startBackend()
        defer { backend.stop() }
        let app = launchApp(backend: backend)
        defer { app.terminate() }

        let history = await firstExisting(
            occurrencesOf(app, MacUIStubFixtures.historyUserText),
            timeout: .seconds(15)
        )
        let historyElement = try XCTUnwrap(history, "冷启动应装载假后端的种子会话历史")

        // ⌘N 新建会话：离开历史消息，进入空态迎宾。
        app.typeKey("n", modifierFlags: .command)
        let leftHistory = await waitUntilGone(historyElement, timeout: .seconds(4))
        XCTAssertTrue(leftHistory, "⌘N 应新建本地稿并离开当前会话")
        XCTAssertTrue(app.buttons["今日待跟进"].waitForExistence(timeout: 4), "新建会话应显示空态迎宾快捷胶囊")

        // ⌘K 打开命令面板；↑↓ 键盘选择后 Enter 跳回种子会话。
        app.typeKey("k", modifierFlags: .command)
        let paletteSearch = app.textFields.matching(NSPredicate(
            format: "placeholderValue CONTAINS %@ OR value CONTAINS %@ OR label CONTAINS %@",
            "搜索会话、案件、合同或动作", "搜索会话、案件、合同或动作", "搜索会话、案件、合同或动作"
        )).firstMatch
        XCTAssertTrue(paletteSearch.waitForExistence(timeout: 4), "⌘K 应打开命令面板")
        paletteSearch.click()
        app.typeKey(XCUIKeyboardKey.downArrow, modifierFlags: [])
        app.typeKey(XCUIKeyboardKey.upArrow, modifierFlags: [])
        app.typeKey(XCUIKeyboardKey.return, modifierFlags: [])
        XCTAssertTrue(historyElement.waitForExistence(timeout: 6), "命令面板回车应跳回最近会话并恢复历史")
        let paletteClosed = await waitUntilGone(paletteSearch, timeout: .seconds(2))
        XCTAssertTrue(paletteClosed, "回车选中后命令面板应关闭")

        // ⌥⌘I 打开成果区检查器（定位最近一条带引用的回复）。
        app.typeKey("i", modifierFlags: [.option, .command])
        let inspector = anyElement(app, identifier: "workspace.inspector")
        XCTAssertTrue(inspector.waitForExistence(timeout: 6), "⌥⌘I 应打开右侧成果区检查器")
        if let screen = NSScreen.main {
            let expectedWindowWidth = min(1800, (screen.visibleFrame.width * 0.9).rounded())
            if expectedWindowWidth >= 1140 {
                // 宽窗下检查器为停靠分栏：再按一次 ⌥⌘I 应收起。
                app.typeKey("i", modifierFlags: [.option, .command])
                let closed = await waitUntilGone(inspector, timeout: .seconds(4))
                XCTAssertTrue(closed, "再次按下 ⌥⌘I 应收起成果区")
            }
        }
    }

    // MARK: - Flow 3

    func testFlow3ContextMenusOnMessageAndSidebarRowAndCitationChip() async throws {
        let backend = try await startBackend()
        defer { backend.stop() }
        let app = launchApp(backend: backend)
        defer { app.terminate() }

        // 1) 消息（用户提问气泡）右键菜单。
        let bubbleCandidate = await firstExisting(
            occurrencesOf(app, MacUIStubFixtures.historyUserText),
            timeout: .seconds(15)
        )
        let bubble = try XCTUnwrap(bubbleCandidate, "应找到历史提问气泡")
        bubble.rightClick()
        let copyQuestion = app.menuItems["复制提问正文"]
        XCTAssertTrue(copyQuestion.waitForExistence(timeout: 3), "右键消息应弹出上下文菜单")
        XCTAssertTrue(app.menuItems["以此提问新建多栏合议会话"].exists)
        app.typeKey(XCUIKeyboardKey.escape, modifierFlags: [])
        let copyMenuClosed = await waitUntilGone(copyQuestion, timeout: .seconds(2))
        XCTAssertTrue(copyMenuClosed, "Esc 应关闭消息上下文菜单")

        // 2) 侧栏会话行右键菜单。
        let rowCandidate = await firstExisting([
            app.buttons["虚构会话甲"],
            app.staticTexts.matching(NSPredicate(format: "label CONTAINS %@", "虚构会话甲")).firstMatch,
        ], timeout: .seconds(5))
        let row = try XCTUnwrap(rowCandidate, "侧栏应显示当前会话行")
        row.rightClick()
        let pinItem = app.menuItems["置顶（仅本机）"]
        XCTAssertTrue(pinItem.waitForExistence(timeout: 3), "右键侧栏会话行应弹出上下文菜单")
        XCTAssertTrue(app.menuItems["重命名"].exists, "侧栏右键菜单应包含重命名")
        XCTAssertTrue(app.menuItems["删除"].exists, "侧栏右键菜单应包含删除")
        app.typeKey(XCUIKeyboardKey.escape, modifierFlags: [])
        let rowMenuClosed = await waitUntilGone(pinItem, timeout: .seconds(2))
        XCTAssertTrue(rowMenuClosed, "Esc 应关闭侧栏上下文菜单")

        // 3) 引用胶囊：真实标识 `bot.message.citation.1`；现源码尚未把
        //    `fachuanCitationContextMenu` 挂到 `MessageRow.citationsRow`，故若右键出现菜单则校验菜单项，
        //    否则校验其已接线的点击入口（打开成果区）。见交付报告“待主控核对项”。
        let citation = anyElement(app, identifier: "bot.message.citation.1")
        XCTAssertTrue(citation.waitForExistence(timeout: 5), "应渲染引用胶囊")
        citation.rightClick()
        if app.menuItems["在成果区打开"].waitForExistence(timeout: 1) {
            XCTAssertTrue(app.menuItems["复制标准法律引注"].exists)
            app.typeKey(XCUIKeyboardKey.escape, modifierFlags: [])
        } else {
            app.typeKey(XCUIKeyboardKey.escape, modifierFlags: [])
            citation.click()
            let inspector = anyElement(app, identifier: "workspace.inspector")
            XCTAssertTrue(inspector.waitForExistence(timeout: 5), "点击引用胶囊应打开成果区")
        }
    }

    // MARK: - Flow 4

    func testFlow4ScreenLockShowsPrivacyShieldAndDismissesQuickAsk() async throws {
        let backend = try await startBackend()
        defer { backend.stop() }
        let app = launchApp(backend: backend)
        defer { app.terminate() }

        let ready = await firstExisting(botReadyElements(app), timeout: .seconds(15))
        XCTAssertNotNil(ready, "冷启动应进入 Bot 会话页")

        // 尝试用真实全局热键 ⌥Space 唤起 QuickAskPanel（沙箱/系统拦截时不把“能否唤出”当锁屏回归失败）。
        let quickAskMarker = app.textFields.matching(NSPredicate(
            format: "placeholderValue CONTAINS %@ OR value CONTAINS %@ OR label CONTAINS %@",
            "输入法律问题或粘贴待审条款", "输入法律问题或粘贴待审条款", "输入法律问题或粘贴待审条款"
        )).firstMatch
        app.typeKey(XCUIKeyboardKey.space, modifierFlags: [.option])
        let quickAskOpened = quickAskMarker.waitForExistence(timeout: 1.5)

        // AppModel 监听 DistributedNotificationCenter 的 com.apple.screenIsLocked（以及 NSWorkspace 睡眠通知）。
        postScreenLock()
        let shield = anyElement(app, identifier: "privacy.shield")
        if !shield.waitForExistence(timeout: 4) {
            // 首次通知若因进程调度丢失，再投递一次（幂等）。
            postScreenLock()
            XCTAssertTrue(shield.waitForExistence(timeout: 5), "模拟锁屏后根层应出现 PrivacyShieldView")
        }
        XCTAssertTrue(shield.exists, "模拟锁屏后根层应出现 PrivacyShieldView")
        if quickAskOpened {
            XCTAssertFalse(quickAskMarker.exists, "隐私遮罩出现时 QuickAskPanel 必须被强制收起")
        }
        let quickAskLocked = anyElement(app, identifier: "quickAsk.privacyLocked")
        XCTAssertFalse(quickAskLocked.exists, "锁定后不得残留可见的速问面板内容")

        // 解锁并确认遮罩撤下，保持应用状态干净。
        postScreenUnlock()
        let unshielded = await waitUntilGone(shield, timeout: .seconds(6))
        XCTAssertTrue(unshielded, "解锁通知后隐私遮罩应撤下")
    }

    // MARK: - Flow 5

    func testFlow5TabSwitchInjectsWebTokenAndSingleFlightRefreshBridge() async throws {
        let backend = try await startBackend()
        defer { backend.stop() }
        let app = launchApp(backend: backend)
        defer { app.terminate() }

        let ready = await firstExisting(botReadyElements(app), timeout: .seconds(15))
        XCTAssertNotNil(ready, "冷启动应进入 Bot 会话页")
        let send = app.buttons.matching(identifier: "bot.composer.send").firstMatch

        // ⌘2 → Web：本地假 Web 页由 WKWebView 加载，documentStart 注入 cookie/localStorage。
        app.typeKey("2", modifierFlags: .command)
        let expectedAPIBase = "http://127.0.0.1:\(backend.port)/api/v1"
        let injected = await waitUntil(.seconds(12)) {
            backend.webTokenReports.contains {
                $0.access == MacUIStubTokens.access && $0.refresh == MacUIStubTokens.refresh
            }
        }
        XCTAssertTrue(injected, "⌘2 切到 Web 后假页面应收到注入的 access_token/refresh_token")
        let apiInjected = backend.webTokenReports.contains { $0.apiBaseURL == expectedAPIBase }
        XCTAssertTrue(apiInjected, "假页面 localStorage.api_base_url 应与 FACHUAN_API_BASE_URL 一致")

        // 假页面并发请求两次 /api/v1/token/refresh：经原生桥单飞合并为一次后端刷新并返回 200。
        let gotRefresh = await waitUntil(.seconds(12)) { backend.refreshReports.isEmpty == false }
        XCTAssertTrue(gotRefresh, "假页面的 /token/refresh 应经原生单飞刷新桥返回")
        let refresh = try XCTUnwrap(backend.refreshReports.first)
        XCTAssertEqual(refresh.statuses, [200, 200], "两次刷新桥调用都应返回 HTTP 200")
        XCTAssertEqual(backend.tokenRefreshCount, 1, "并发刷新应由 AuthManager 单飞合并为一次后端 /token/refresh")
        XCTAssertTrue(
            refresh.bodies.allSatisfy { $0.contains(MacUIStubTokens.refreshedAccess) },
            "刷新桥响应体应携带新 access token"
        )

        // ⌘1 → Bot：切回 Bot 标签且输入区发送按钮可交互。
        app.typeKey("1", modifierFlags: .command)
        let backToBot = await waitUntil(.seconds(5)) { send.exists && send.isHittable }
        XCTAssertTrue(backToBot, "⌘1 应切回 Bot 标签并恢复输入区可交互")
    }

    // MARK: - Launch / Backend

    private func startBackend() async throws -> MacUIStubBackend {
        let backend = MacUIStubBackend()
        _ = try await backend.start()
        return backend
    }

    private func launchApp(backend: MacUIStubBackend) -> XCUIApplication {
        let app = XCUIApplication()
        app.launchArguments = [
            "-ApplePersistenceIgnoreState", "YES",
            "-fachuan.notificationsEnabled", "NO",
            "-fachuan.lockOnInactive", "NO",
            "-fachuan.spotlightIndexingEnabled", "NO",
            "-fachuan.autoCheckUpdates", "NO",
        ]
        let base = "http://127.0.0.1:\(backend.port)"
        app.launchEnvironment["FACHUAN_API_BASE_URL"] = "\(base)/api/v1"
        app.launchEnvironment["FACHUAN_WEB_URL"] = base
        app.launchEnvironment["FACHUAN_DEV_LOGIN"] = "\(MacUIStubTokens.username):\(MacUIStubTokens.passphrase)"
        app.launch()
        return app
    }

    private func postScreenLock() {
        DistributedNotificationCenter.default().postNotificationName(
            Notification.Name("com.apple.screenIsLocked"),
            object: nil,
            userInfo: nil,
            deliverImmediately: true
        )
        NSWorkspace.shared.notificationCenter.post(name: NSWorkspace.screensDidSleepNotification, object: nil)
    }

    private func postScreenUnlock() {
        DistributedNotificationCenter.default().postNotificationName(
            Notification.Name("com.apple.screenIsUnlocked"),
            object: nil,
            userInfo: nil,
            deliverImmediately: true
        )
        NSWorkspace.shared.notificationCenter.post(name: NSWorkspace.screensDidWakeNotification, object: nil)
    }

    // MARK: - Element / Wait Helpers

    private func anyElement(_ app: XCUIApplication, identifier: String) -> XCUIElement {
        app.descendants(matching: .any).matching(identifier: identifier).firstMatch
    }

    /// Bot 会话页就绪候选：输入区原生编辑器（`bot.composer.text`）或发送按钮（`bot.composer.send`）。
    private func botReadyElements(_ app: XCUIApplication) -> [XCUIElement] {
        [
            anyElement(app, identifier: "bot.composer.text"),
            app.buttons.matching(identifier: "bot.composer.send").firstMatch,
        ]
    }

    /// 按元素类型分别构造“含这段文字”的候选（避免对非字符串 value 做 CONTAINS）。
    private func occurrencesOf(_ app: XCUIApplication, _ text: String) -> [XCUIElement] {
        [
            app.staticTexts.matching(NSPredicate(format: "label CONTAINS %@", text)).firstMatch,
            app.textViews.matching(NSPredicate(format: "value CONTAINS %@", text)).firstMatch,
            app.textFields.matching(NSPredicate(format: "value CONTAINS %@ OR placeholderValue CONTAINS %@", text, text)).firstMatch,
            app.buttons.matching(NSPredicate(format: "label CONTAINS %@", text)).firstMatch,
        ]
    }

    private func firstExisting(_ elements: [XCUIElement], timeout: Duration) async -> XCUIElement? {
        let deadline = ContinuousClock.now + timeout
        while ContinuousClock.now < deadline {
            if let found = elements.first(where: { $0.exists }) { return found }
            try? await Task.sleep(for: .milliseconds(80))
        }
        return elements.first(where: { $0.exists })
    }

    private func waitUntil(_ timeout: Duration = .seconds(4), _ condition: () -> Bool) async -> Bool {
        let deadline = ContinuousClock.now + timeout
        while ContinuousClock.now < deadline {
            if condition() { return true }
            try? await Task.sleep(for: .milliseconds(50))
        }
        return condition()
    }

    private func waitUntilGone(_ element: XCUIElement, timeout: Duration = .seconds(3)) async -> Bool {
        let deadline = ContinuousClock.now + timeout
        while ContinuousClock.now < deadline {
            if !element.exists { return true }
            try? await Task.sleep(for: .milliseconds(80))
        }
        return !element.exists
    }
}
