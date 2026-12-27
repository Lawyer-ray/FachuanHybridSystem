import CryptoKit
import Foundation
import XCTest
import FachuanKit

/// C-12：macOS 全局速问面板（⌥Space）隐私锁回归。
/// - `AppModel.canUseQuickAsk` 由同一份 `PrivacyShieldDecision` 驱动：未登录 / 无 store /
///   系统锁屏 / 生物识别锁 / `lockOnInactive` 切后台任一成立即不可用；
/// - 源码守卫钉住 `QuickAskPanelController` 的 toggle / show / sendToDraft / sendDirectly
///   与面板锁定提示、以及 `FachuanApp` 在 `isPrivacyShielded` 变化时立即收起面板。
@MainActor
final class MacR1QuickAskPrivacyTests: XCTestCase {
    private actor QuickAskFixtureAuth: AppAuthentication {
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

    private final class QuickAskFixtureTransport: URLProtocol, @unchecked Sendable {
        override class func canInit(with request: URLRequest) -> Bool { true }
        override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
        override func stopLoading() {}

        override func startLoading() {
            guard let url = request.url, url.host == "h1.test" else {
                client?.urlProtocol(self, didFailWithError: URLError(.badURL))
                return
            }
            let body = "[]"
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

    private final class QuickAskEmptyDraftStorage: DraftStorage {
        func read(for account: AccountNamespace) throws -> Data? { nil }
        func write(_ data: Data, for account: AccountNamespace) throws {}
    }

    private func suite() -> UserDefaults {
        UserDefaults(suiteName: "macr1-quickask-privacy-\(UUID().uuidString)")!
    }

    private func makeModel() -> AppModel {
        let defaults = suite()
        defaults.set(false, forKey: "fachuan.notificationsEnabled")
        let settings = SettingsStore(defaults: defaults, environment: [
            "FACHUAN_API_BASE_URL": "https://h1.test/api/v1",
            "FACHUAN_WEB_URL": "https://h1.test",
        ])
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [QuickAskFixtureTransport.self]
        let key = SymmetricKey(size: .bits256)
        let cacheDirectory = URL.temporaryDirectory
            .appending(path: "macr1-quickask-privacy-\(UUID().uuidString)", directoryHint: .isDirectory)
        return AppModel(
            settings: settings,
            session: URLSession(configuration: config),
            auth: QuickAskFixtureAuth(),
            draftStorage: { QuickAskEmptyDraftStorage() },
            cacheStore: EncryptedSQLiteCacheStore(
                directory: cacheDirectory,
                keyProvider: { _, _ in key }
            )
        )
    }

    private func waitFor(timeout: Duration = .seconds(5), _ condition: @MainActor () async -> Bool) async throws {
        let end = ContinuousClock.now + timeout
        while !(await condition()) {
            if ContinuousClock.now >= end { throw URLError(.timedOut) }
            try await Task.sleep(for: .milliseconds(5))
        }
    }

    // MARK: - AppModel.canUseQuickAsk 判定

    func testQuickAskUnavailableBeforeLogin() {
        let app = makeModel()
        XCTAssertNil(app.user)
        XCTAssertFalse(app.canUseQuickAsk, "未登录不允许唤出速问面板")
    }

    func testQuickAskBlockedByScreenLockBiometricLockAndLockOnInactive() async throws {
        let app = makeModel()
        await app.login(username: "1", password: "")
        try await waitFor { app.user != nil && app.store != nil }
        XCTAssertTrue(app.canUseQuickAsk, "已登录且未遮罩时可用")

        // 1) 系统锁屏（睡眠/快速用户切换同用 isMacScreenLocked）→ 立刻不可用
        app.applyMacScreenLockState(true)
        XCTAssertTrue(app.isMacScreenLocked)
        XCTAssertFalse(app.canUseQuickAsk, "系统锁屏必须禁用速问面板")
        XCTAssertEqual(app.privacyShieldDecision.deviceLocked, true)
        app.applyMacScreenLockState(false)
        XCTAssertTrue(app.canUseQuickAsk)

        // 2) lockOnInactive：仅在「开启 + App 非活跃」时遮罩并禁用；开启但活跃时仍可用
        app.settings.lockOnInactive = true
        XCTAssertTrue(app.canUseQuickAsk, "开启 lockOnInactive 但 App 仍在活跃时不该误伤速问")
        app.applyAppScenePhase(active: false)
        XCTAssertTrue(app.isPrivacyShielded)
        XCTAssertFalse(app.canUseQuickAsk, "lockOnInactive 切后台必须禁用速问面板")
        app.applyAppScenePhase(active: true)
        app.settings.lockOnInactive = false
        XCTAssertTrue(app.canUseQuickAsk, "未开启 lockOnInactive 时切后台不遮挡")
        app.applyAppScenePhase(active: false)
        XCTAssertTrue(app.canUseQuickAsk)
        app.applyAppScenePhase(active: true)

        // 3) 生物识别锁：锁定时不可用，解锁后恢复
        app.settings.biometricLockEnabled = true
        app.biometricLock.bindAccount("acct-quickask", enabled: true)
        app.biometricLock.noteBackgrounded(enabled: true, immediateLock: true)
        XCTAssertTrue(app.biometricLock.isLocked)
        XCTAssertFalse(app.canUseQuickAsk, "生物识别锁锁定必须禁用速问面板")
        XCTAssertEqual(app.privacyShieldDecision.biometricLocked, true)
        app.settings.biometricLockEnabled = false
        app.biometricLock.reset()
        XCTAssertFalse(app.biometricLock.isLocked)
        XCTAssertTrue(app.canUseQuickAsk, "解锁后速问面板恢复可用")

        await app.logout()
        XCTAssertFalse(app.canUseQuickAsk, "退登后不可用")
    }

    // MARK: - 源码守卫（QuickAskPanelController / FachuanApp 接线）

    private var appleRoot: URL {
        URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent() // Bot
            .deletingLastPathComponent() // Tests
            .deletingLastPathComponent() // apple
    }

    private func source(_ relativePath: String) throws -> String {
        try String(contentsOf: appleRoot.appendingPathComponent(relativePath), encoding: .utf8)
    }

    /// 截取 `from` 起最多 `length` 个字符的片段，供断言同一函数体内必须出现某些语句。
    private func body(of marker: String, in source: String, length: Int = 600) throws -> String {
        let range = try XCTUnwrap(source.range(of: marker), "找不到入口：\(marker)")
        return String(source[range.lowerBound...].prefix(length))
    }

    func testQuickAskControllerGuardsToggleShowAndSendEntries() throws {
        let text = try source("Apps/macOS/QuickAskPanelController.swift")

        let toggle = try body(of: "func toggle(model: AppModel)", in: text, length: 260)
        XCTAssertTrue(toggle.contains("guard model.canUseQuickAsk else"), "toggle 必须拦截遮罩态")
        XCTAssertTrue(toggle.contains("dismiss()"), "拦截后不得残留已显示面板")

        let show = try body(of: "func show(model: AppModel)", in: text, length: 260)
        XCTAssertTrue(show.contains("guard model.canUseQuickAsk else"), "show 必须纵深防御拦截遮罩态")

        let sendToDraft = try body(of: "private func sendToDraft()", in: text, length: 320)
        XCTAssertTrue(sendToDraft.contains("guard !isPrivacyBlocked else"), "带入草稿入口必须再校验隐私锁")

        let sendDirectly = try body(of: "private func sendDirectly()", in: text, length: 320)
        XCTAssertTrue(sendDirectly.contains("guard !isPrivacyBlocked else"), "直接发送入口必须再校验隐私锁")

        let canDirectSend = try body(of: "private var canDirectSend: Bool", in: text, length: 260)
        XCTAssertTrue(canDirectSend.contains("guard !isPrivacyBlocked"), "直接发送可用态必须叠加隐私锁")
        XCTAssertTrue(canDirectSend.contains("!isPrivacyBlocked") || canDirectSend.contains("isPrivacyBlocked"))

        XCTAssertTrue(text.contains("private var isPrivacyBlocked: Bool"), "面板必须派生隐私锁状态")
        XCTAssertTrue(text.contains("if isPrivacyBlocked {"), "面板正文必须先判隐私锁")
        XCTAssertTrue(text.contains("解锁后可使用全局速问"), "锁定时必须显示不可用提示")
        XCTAssertTrue(text.contains(".accessibilityIdentifier(\"quickAsk.privacyLocked\")"))
    }

    func testFachuanAppDismissesQuickAskWhenPrivacyShieldTurnsOn() throws {
        let text = try source("Apps/Shared/FachuanApp.swift")
        // 遮罩覆盖层出现（系统锁屏 / 生物识别锁 / lockOnInactive 切后台）即收起速问面板。
        let overlay = try body(of: "private var privacyShieldOverlay: some View", in: text, length: 900)
        XCTAssertTrue(overlay.contains("if state.isShielded {"), "必须按遮罩态分支")
        XCTAssertTrue(overlay.contains(".onAppear { QuickAskPanelController.shared.dismiss() }"), "遮罩出现必须立即收起速问面板")

        // 热键回调仍走 toggle：由 toggle 内部统一判 canUseQuickAsk
        XCTAssertTrue(text.contains("QuickAskPanelController.shared.toggle(model: model)"))
    }
}
