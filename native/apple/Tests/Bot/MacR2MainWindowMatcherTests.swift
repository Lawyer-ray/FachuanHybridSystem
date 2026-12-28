import AppKit
import CryptoKit
import SwiftUI
import XCTest
import FachuanKit
import FachuanKitUI

/// R2-005（P2）：`fachuan://` 深链在已有主窗时多开第二个主窗并被 AppKit 状态恢复持久化。
///
/// 修复两头：
/// 1. `FachuanApp.mainWindow` 改单实例 `Window("法穿", id: "main")`（运行时 identifier=`main`；
///    旧 WindowGroup 是 `main-AppWindow-1/2`，收到深链/状态恢复会多开实例）；
/// 2. `OpenEventBridge.showMainWindow()` / 菜单栏 `showMainWindow()` 用 `MainWindowMatcher.isMain`
///    命中主窗（`main` 或旧 `main-AppWindow-N`，排除 `secondary-bot*`，无 id 时按标题「法穿」）。
///
/// 另含 R2-001 的端到端窗口测试：真实 `NSWindow` + `BotTabView`，点「新对话」等价的
/// `.fachuanNewSession` 令牌后，断言输入 `NSTextView` 成为 firstResponder；
/// 以及「触发时窗口非 key → 预算耗尽 → 窗口变 key（didBecomeKey）→ 重试成功」回归。
@MainActor
final class MacR2MainWindowMatcherTests: XCTestCase {
    // MARK: - MainWindowMatcher 纯函数（主窗判定）

    func testMatcherAcceptsSingleWindowAndLegacyWindowGroupIdentifiers() {
        XCTAssertTrue(MainWindowMatcher.isMain(windowID: "main", title: "法穿"))
        XCTAssertTrue(MainWindowMatcher.isMain(windowID: "main-AppWindow-1", title: "法穿"),
                      "旧 WindowGroup 的主窗 identifier")
        XCTAssertTrue(MainWindowMatcher.isMain(windowID: "main-AppWindow-2", title: "法穿"),
                      "R2 现场状态恢复残留的 main-AppWindow-2 也要认作主窗（避免再多开一个）")
    }

    func testMatcherRejectsSecondaryWindowAndUnknownIdentifiers() {
        XCTAssertFalse(MainWindowMatcher.isMain(windowID: "secondary-bot", title: "独立办案窗口"))
        XCTAssertFalse(MainWindowMatcher.isMain(windowID: "secondary-bot-AppWindow-1", title: "独立办案窗口"))
        XCTAssertFalse(MainWindowMatcher.isMain(windowID: "secondary-bot-AppWindow-2", title: "法穿"),
                       "副窗即使标题碰巧相同也不得当主窗")
        XCTAssertFalse(MainWindowMatcher.isMain(windowID: "main-settings", title: "法穿"),
                       "非空但不认识的 identifier 不靠标题兜底")
        XCTAssertFalse(MainWindowMatcher.isMain(windowID: "other-AppWindow-1", title: "法穿"))
    }

    func testMatcherFallsBackToExactTitleOnlyWhenIdentifierIsMissing() {
        XCTAssertTrue(MainWindowMatcher.isMain(windowID: nil, title: "法穿"))
        XCTAssertTrue(MainWindowMatcher.isMain(windowID: "", title: "法穿"))
        XCTAssertTrue(MainWindowMatcher.isMain(windowID: "   ", title: "法穿"))
        XCTAssertFalse(MainWindowMatcher.isMain(windowID: nil, title: "独立办案窗口"))
        XCTAssertFalse(MainWindowMatcher.isMain(windowID: nil, title: "法穿SI Copilot 速问"))
        XCTAssertFalse(MainWindowMatcher.isMain(windowID: nil, title: nil))
        XCTAssertFalse(MainWindowMatcher.isMain(windowID: nil, title: "法穿 2"))
    }

    // MARK: - 端到端：真实窗口 + BotTabView（R2-001 新对话焦点）

    private actor FocusAuth: AppAuthentication {
        private var pair: TokenPair?
        func setTokenChangeHandler(_ handler: (@Sendable (TokenPair?) -> Void)?) {}
        func accessToken() -> String? { pair?.access }
        func refreshToken() -> String? { pair?.refresh }
        func save(tokens: TokenPair) { pair = tokens }
        func clear() { pair = nil }
        func logout() { pair = nil }
        func refreshTokens() throws -> TokenPair {
            guard let pair else { throw FachuanAPIError.unauthorized }
            return pair
        }
        func login(username: String, password: String) throws -> LawyerUser {
            save(tokens: TokenPair(access: username, refresh: UUID().uuidString))
            return LawyerUser(id: 1, username: username, isActive: true)
        }
        func register(username: String, password: String, realName: String?, phone: String?) throws -> RegisterResponse {
            RegisterResponse(success: true)
        }
        func restoreSession() async -> LawyerUser? {
            guard let name = pair?.access else { return nil }
            return LawyerUser(id: 1, username: name, isActive: true)
        }
    }

    private final class FocusTransport: URLProtocol, @unchecked Sendable {
        override class func canInit(with request: URLRequest) -> Bool { true }
        override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
        override func stopLoading() {}
        override func startLoading() {
            guard let url = request.url, url.host == "focus.test" else {
                client?.urlProtocol(self, didFailWithError: URLError(.badURL))
                return
            }
            let body: String
            switch url.path {
            case "/api/v1/agent/sessions": body = "[]"
            case "/api/v1/contracts/contracts": body = #"{"items":[]}"#
            case "/api/v1/cases/cases": body = "[]"
            case "/api/v1/agent/backends":
                body = #"[{"kind":"pi","label":"Pydantic AI","description":"默认","available":true,"reason":"","models":["kimi-2.6"],"default_model":"kimi-2.6","thinking_levels":["off","low","high"]}]"#
            default: body = "[]"
            }
            let response = HTTPURLResponse(url: url, statusCode: 200, httpVersion: nil, headerFields: ["Content-Type": "application/json"])!
            client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: Data(body.utf8))
            client?.urlProtocolDidFinishLoading(self)
        }
    }

    private final class EmptyStorage: DraftStorage {
        func read(for account: AccountNamespace) throws -> Data? { nil }
        func write(_ data: Data, for account: AccountNamespace) throws {}
    }

    /// 测试专用窗口：headless 测试进程拿不到真实 key window（NSApp 不在前台），
    /// 用可翻转的 `isKeyWindow` 覆盖模拟「窗口非 key → 用户切回应用变 key」的转换。
    private final class ProbeKeyWindow: NSWindow {
        var keyOverride = false
        override var isKeyWindow: Bool { keyOverride }
    }

    private func makeModel() -> AppModel {
        let defaults = UserDefaults(suiteName: "macr2-focus-\(UUID().uuidString)")!
        defaults.set(false, forKey: "fachuan.notificationsEnabled")
        let settings = SettingsStore(defaults: defaults, environment: [
            "FACHUAN_API_BASE_URL": "https://focus.test/api/v1",
            "FACHUAN_WEB_URL": "https://focus.test",
        ])
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [FocusTransport.self]
        let directory = URL.temporaryDirectory
            .appending(path: "macr2-focus-\(UUID().uuidString)", directoryHint: .isDirectory)
        return AppModel(
            settings: settings,
            session: URLSession(configuration: config),
            auth: FocusAuth(),
            draftStorage: { EmptyStorage() },
            cacheStore: EncryptedSQLiteCacheStore(
                directory: directory.appending(path: "cache", directoryHint: .isDirectory),
                keyProvider: { _, _ in SymmetricKey(size: .bits256) }
            )
        )
    }

    private func waitFor(timeout: Duration = .seconds(8), _ condition: @MainActor () -> Bool) async throws {
        let end = ContinuousClock.now + timeout
        while !condition() {
            if ContinuousClock.now >= end { throw URLError(.timedOut) }
            try await Task.sleep(for: .milliseconds(10))
        }
    }

    private func findEditor(in view: NSView) -> NSTextView? {
        if let tv = view as? NSTextView, tv.isEditable { return tv }
        for subview in view.subviews {
            if let found = findEditor(in: subview) { return found }
        }
        return nil
    }

    private func makeHostedWindow(app: AppModel) throws -> (ProbeKeyWindow, NSView) {
        _ = NSApplication.shared
        let window = ProbeKeyWindow(
            contentRect: NSRect(x: 0, y: 0, width: 1280, height: 860),
            styleMask: [.titled, .resizable],
            backing: .buffered,
            defer: false
        )
        window.isReleasedWhenClosed = false
        window.contentViewController = NSHostingController(rootView: BotTabView(model: app, onWebLogin: {}))
        let content = try XCTUnwrap(window.contentView)
        return (window, content)
    }

    /// R2-001 主路径：窗口已 key 时，新对话令牌应让新 Composer 的 NSTextView 成为 firstResponder。
    func testNewChatFocusTokenMakesComposerFirstResponderInKeyWindow() async throws {
        let app = makeModel()
        await app.login(username: "1", password: "")
        let store = try XCTUnwrap(app.store)
        try await waitFor { store.isScopeConfirmed && app.store != nil }
        let (window, content) = try makeHostedWindow(app: app)
        defer { window.close() }
        window.keyOverride = true

        try await waitFor {
            content.layoutSubtreeIfNeeded()
            return self.findEditor(in: content) != nil && window.fachuanWindowToken != nil
        }
        let token = try XCTUnwrap(window.fachuanWindowToken)
        let initialEditor = try XCTUnwrap(findEditor(in: content))
        // 初始 onAppear 令牌也应把焦点拉进输入框（冷启 focused=62 OK）
        try await waitFor { window.firstResponder === initialEditor }

        // 点「新对话」等价路径：.fachuanNewSession → CopilotScreen.newDraft → startDraft + composerFocusTrigger
        SessionWindowNotification.post(.fachuanNewSession, windowToken: token)
        try await waitFor {
            content.layoutSubtreeIfNeeded()
            guard let editor = self.findEditor(in: content) else { return false }
            return store.currentSessionId == nil && window.firstResponder === editor
        }
        XCTAssertNil(store.currentSessionId, "新对话应切到本地草稿")
        let editor = try XCTUnwrap(findEditor(in: content))
        XCTAssertTrue(window.firstResponder === editor, "新对话后 Composer 必须获得第一响应者（R2-001）")
        await app.logout()
    }

    /// R2-001 回归核心：触发新对话时窗口非 key（后台驱动 / 新窗尚未变 key）→ 1.44s 预算耗尽后，
    /// 窗口变 key（didBecomeKey）时必须重试成功（旧实现永久丢焦点）。
    func testNewChatFocusSurvivesNonKeyWindowUntilDidBecomeKey() async throws {
        let app = makeModel()
        await app.login(username: "1", password: "")
        let store = try XCTUnwrap(app.store)
        try await waitFor { store.isScopeConfirmed && app.store != nil }
        let (window, content) = try makeHostedWindow(app: app)
        defer { window.close() }
        window.keyOverride = true

        try await waitFor {
            content.layoutSubtreeIfNeeded()
            return self.findEditor(in: content) != nil && window.fachuanWindowToken != nil
        }
        let token = try XCTUnwrap(window.fachuanWindowToken)
        let initialEditor = try XCTUnwrap(findEditor(in: content))
        try await waitFor { window.firstResponder === initialEditor }

        // 窗口退到后台（非 key）后点「新对话」：新 Composer 的焦点令牌在预算内无法消费。
        window.keyOverride = false
        if window.firstResponder === initialEditor || window.firstResponder != nil {
            window.makeFirstResponder(nil)
        }
        SessionWindowNotification.post(.fachuanNewSession, windowToken: token)
        try await waitFor {
            content.layoutSubtreeIfNeeded()
            return store.currentSessionId == nil && self.findEditor(in: content) != nil
        }
        let editor = try XCTUnwrap(findEditor(in: content))
        // 超过 25×60ms≈1.44s 旧预算：旧实现此时令牌悬空且再无任何触发。
        try await Task.sleep(for: .milliseconds(1700))
        content.layoutSubtreeIfNeeded()
        XCTAssertFalse(window.firstResponder === editor, "窗口非 key 时不得抢焦点")

        // 用户切回应用：窗口变 key → didBecomeKey → 用未消费令牌重试。
        window.keyOverride = true
        NotificationCenter.default.post(name: NSWindow.didBecomeKeyNotification, object: window)
        try await waitFor(timeout: .seconds(4)) {
            content.layoutSubtreeIfNeeded()
            return window.firstResponder === editor
        }
        XCTAssertTrue(window.firstResponder === editor, "窗口变 key 后未消费的焦点令牌必须重试成功（R2-001）")
        await app.logout()
    }
}
