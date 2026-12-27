import CryptoKit
import Foundation
import Observation
import SwiftUI
import XCTest
import FachuanKit
#if os(macOS)
import AppKit
#endif

/// MAC-R1 P1-2 离线只读 UI 接线回归：
/// - 纯文案 `OfflineNotice.copy(isOfflineReadOnly:notice:)`：离线只读显示、在线隐藏、自定义 notice 优先；
/// - `AppModel.isOfflineReadOnly` / `offlineRestoreNotice` 均为 `@Observable` 可观察状态，
///   网络恢复清零后提示自动消失；
/// - 源码守卫：`BotTabView` 只在 `CopilotScreen` 离线只读壳上方挂 `OfflineNoticeBar` 并接手动重试。
@MainActor
final class MacR1OfflineNoticeUITests: XCTestCase {
    // MARK: - Fixtures

    private actor NoticeAuth: AppAuthentication {
        private var pair: TokenPair?
        private var handler: (@Sendable (TokenPair?) -> Void)?

        func setTokenChangeHandler(_ handler: (@Sendable (TokenPair?) -> Void)?) { self.handler = handler }
        func accessToken() -> String? { pair?.access }
        func refreshToken() -> String? { pair?.refresh }
        func save(tokens: TokenPair) { pair = tokens; handler?(pair) }
        func clear() { pair = nil; handler?(nil) }
        func logout() { clear() }
        func refreshTokens() throws -> TokenPair {
            guard let pair else { throw FachuanAPIError.unauthorized }
            return pair
        }
        func login(username: String, password: String) throws -> LawyerUser {
            save(tokens: TokenPair(access: username, refresh: UUID().uuidString))
            return LawyerUser(id: Int(username) ?? 1, username: username, isActive: true)
        }
        func register(username: String, password: String, realName: String?, phone: String?) throws -> RegisterResponse {
            RegisterResponse(success: true)
        }
        func restoreSession() async -> LawyerUser? {
            guard let name = pair?.access else { return nil }
            return LawyerUser(id: Int(name) ?? 1, username: name, isActive: true)
        }
    }

    private final class NoticeTransport: URLProtocol, @unchecked Sendable {
        override class func canInit(with request: URLRequest) -> Bool { true }
        override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
        override func stopLoading() {}

        override func startLoading() {
            guard let url = request.url else {
                client?.urlProtocol(self, didFailWithError: URLError(.badURL))
                return
            }
            let body: String
            if url.path.hasSuffix("/agent/backends") {
                body = #"[{"kind":"pi","label":"Pydantic AI","description":"默认","available":true,"reason":"","models":["kimi-2.6"],"default_model":"kimi-2.6","thinking_levels":["off","low","high"]}]"#
            } else if url.path.hasSuffix("/contracts/contracts") {
                body = #"{"items":[]}"#
            } else {
                body = "[]"
            }
            let response = HTTPURLResponse(
                url: url,
                statusCode: 200,
                httpVersion: nil,
                headerFields: ["Content-Type": "application/json"]
            )!
            client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: Data(body.utf8))
            client?.urlProtocolDidFinishLoading(self)
        }
    }

    private final class NoticeEmptyDraftStorage: DraftStorage {
        func read(for account: AccountNamespace) throws -> Data? { nil }
        func write(_ data: Data, for account: AccountNamespace) throws {}
    }

    private final class FlagBox: @unchecked Sendable {
        private let lock = NSLock()
        private var value = false
        func mark() { lock.withLock { value = true } }
        var isMarked: Bool { lock.withLock { value } }
    }

    private let key = SymmetricKey(size: .bits256)

    private func makeModel() -> AppModel {
        let defaults = UserDefaults(suiteName: "offline-notice-ui-\(UUID().uuidString)")!
        defaults.set(false, forKey: "fachuan.notificationsEnabled")
        let settings = SettingsStore(defaults: defaults, environment: [
            "FACHUAN_API_BASE_URL": "https://notice.test/api/v1",
            "FACHUAN_WEB_URL": "https://notice.test",
        ])
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [NoticeTransport.self]
        let directory = URL.temporaryDirectory
            .appending(path: "offline-notice-ui-\(UUID().uuidString)", directoryHint: .isDirectory)
        let key = self.key
        return AppModel(
            settings: settings,
            session: URLSession(configuration: config),
            auth: NoticeAuth(),
            draftStorage: { NoticeEmptyDraftStorage() },
            cacheStore: EncryptedSQLiteCacheStore(
                directory: directory,
                keyProvider: { _, _ in key }
            )
        )
    }

    // MARK: - 1. 纯文案决策

    func testOfflineNoticeCopyOnlyShowsInOfflineReadOnlyShell() {
        XCTAssertNil(OfflineNotice.copy(isOfflineReadOnly: false, notice: nil), "在线态不显示离线提示")
        XCTAssertNil(
            OfflineNotice.copy(isOfflineReadOnly: false, notice: "当前离线，尚未缓存账号身份；联网后会自动重试恢复登录。"),
            "非离线只读壳（登录页）不占用离线只读提示条，避免与登录页自身提示叠加"
        )
        XCTAssertEqual(
            OfflineNotice.copy(isOfflineReadOnly: true, notice: nil),
            OfflineNotice.defaultCopy,
            "离线只读但 notice 缺失时回落固定文案"
        )
        XCTAssertEqual(
            OfflineNotice.copy(isOfflineReadOnly: true, notice: "   \n "),
            OfflineNotice.defaultCopy,
            "空白 notice 按缺失处理"
        )
        XCTAssertEqual(
            OfflineNotice.copy(isOfflineReadOnly: true, notice: "  自定义离线提示 \n"),
            "自定义离线提示",
            "AppModel.offlineRestoreNotice 非空时优先展示并去掉首尾空白"
        )
    }

    func testDefaultCopyMatchesAppModelOfflineNoticeWording() {
        XCTAssertEqual(
            OfflineNotice.defaultCopy,
            "当前离线，正在显示本地加密只读缓存；联网后自动核对最新内容。"
        )
        // 与 README:156（本地加密只读缓存 / 弱网只读）和 AppModel+AuthAndWeb 的恢复提示同口径。
        XCTAssertTrue(OfflineNotice.defaultCopy.contains("当前离线"))
        XCTAssertTrue(OfflineNotice.defaultCopy.contains("本地加密只读缓存"))
        XCTAssertTrue(OfflineNotice.defaultCopy.contains("联网后自动核对"))
    }

    func testRetryButtonCopyAndAccessibilityLabelFollowState() {
        XCTAssertEqual(OfflineNotice.retryButtonTitle(isRetrying: false), "重试")
        XCTAssertEqual(OfflineNotice.retryButtonTitle(isRetrying: true), "正在重试…")
        XCTAssertEqual(
            OfflineNotice.accessibilityLabel(isOfflineReadOnly: true, notice: "离线提示"),
            "离线提示"
        )
        XCTAssertNil(OfflineNotice.accessibilityLabel(isOfflineReadOnly: false, notice: "离线提示"))
    }

    // MARK: - 2. AppModel 状态可观察：恢复在线后提示自动消失

    func testOfflineStateIsObservableAndCopyClearsAfterRecovery() async {
        let app = makeModel()
        await app.login(username: "1", password: "")
        XCTAssertFalse(app.isOfflineReadOnly)
        XCTAssertNil(OfflineNotice.copy(isOfflineReadOnly: app.isOfflineReadOnly, notice: app.offlineRestoreNotice))

        let enteredOffline = FlagBox()
        withObservationTracking {
            _ = OfflineNotice.copy(isOfflineReadOnly: app.isOfflineReadOnly, notice: app.offlineRestoreNotice)
        } onChange: {
            enteredOffline.mark()
        }
        app.setOfflineRestoreState(
            readOnly: true,
            notice: "当前离线，正在显示本地加密只读缓存；联网后自动核对最新内容。"
        )
        XCTAssertTrue(enteredOffline.isMarked, "进入离线只读壳必须触发 SwiftUI 观察更新（提示条出现）")
        XCTAssertEqual(
            OfflineNotice.copy(isOfflineReadOnly: app.isOfflineReadOnly, notice: app.offlineRestoreNotice),
            "当前离线，正在显示本地加密只读缓存；联网后自动核对最新内容。"
        )

        let recovered = FlagBox()
        withObservationTracking {
            _ = OfflineNotice.copy(isOfflineReadOnly: app.isOfflineReadOnly, notice: app.offlineRestoreNotice)
        } onChange: {
            recovered.mark()
        }
        app.setOfflineRestoreState(readOnly: false, notice: nil)
        XCTAssertTrue(recovered.isMarked, "网络恢复清状态必须触发 SwiftUI 观察更新（提示条自动消失）")
        XCTAssertNil(
            OfflineNotice.copy(isOfflineReadOnly: app.isOfflineReadOnly, notice: app.offlineRestoreNotice),
            "恢复在线后离线只读提示条必须消失"
        )

        // 离线只读态但 notice 为空：使用默认文案（不会整条消失）。
        app.setOfflineRestoreState(readOnly: true, notice: nil)
        XCTAssertEqual(
            OfflineNotice.copy(isOfflineReadOnly: app.isOfflineReadOnly, notice: app.offlineRestoreNotice),
            OfflineNotice.defaultCopy
        )
        await app.logout()
    }

    // MARK: - 3. 渲染覆盖 + 源码守卫

    #if os(macOS)
    func testOfflineNoticeBarHostsInSwiftUI() {
        _ = NSApplication.shared
        let bar = OfflineNoticeBar(
            text: OfflineNotice.defaultCopy,
            isRetrying: false,
            onRetry: {}
        )
        let hosting = NSHostingView(rootView: bar)
        hosting.frame = NSRect(x: 0, y: 0, width: 640, height: 40)
        hosting.layoutSubtreeIfNeeded()
        XCTAssertGreaterThan(hosting.fittingSize.height, 0, "离线提示条应能正常实例化并参与布局")
        XCTAssertLessThanOrEqual(hosting.fittingSize.height, 80, "提示条应保持单段紧凑高度")
    }
    #endif

    func testBotTabViewMountsOfflineNoticeAboveCopilotScreenWithRetry() throws {
        let appleRoot = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent() // Bot
            .deletingLastPathComponent() // Tests
            .deletingLastPathComponent() // apple
        let source = try String(
            contentsOf: appleRoot.appendingPathComponent("Apps/Shared/BotTabView.swift"),
            encoding: .utf8
        )
        XCTAssertTrue(source.contains("if let notice = offlineNoticeCopy"), "BotTabView 必须按离线只读状态挂顶部提示条")
        XCTAssertTrue(
            source.contains("OfflineNoticeBar(text: notice, isRetrying: isRetryingOffline, onRetry: retryOfflineRestore)"),
            "提示条必须带手动重试按钮回调"
        )
        XCTAssertTrue(
            source.contains("OfflineNotice.copy(isOfflineReadOnly: model.isOfflineReadOnly, notice: model.offlineRestoreNotice)"),
            "文案只读 AppModel 的离线只读状态与离线恢复提示"
        )
        XCTAssertTrue(
            source.contains("await model.retryOfflineRestore(epoch: epoch)"),
            "重试按钮必须复用 AppModel 离线恢复状态机"
        )
        XCTAssertTrue(
            source.contains(".accessibilityIdentifier(\"bot.offline.notice\")"),
            "离线提示条需提供可访问性标识"
        )
        XCTAssertTrue(
            source.contains(".accessibilityIdentifier(\"bot.offline.retry\")"),
            "重试按钮需提供可访问性标识"
        )
    }
}
