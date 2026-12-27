import CryptoKit
import Foundation
import XCTest
import FachuanKit

/// 2026-12-27 macOS 原生客户端 R1 安全/隐私修复回归（AUDIT P1-7 / P1-8）：
/// - P1-7：`SettingsStore.webURL` 校验 fail-closed（仅 https / 回环 http，拒 userinfo/query/fragment）、
///   非法输入不覆盖已持久化有效值、启动非法不回退默认（生产）地址；`AppModel.webURLIssue` 双闸阻断 WebTabView。
/// - P1-8：主窗与菜单栏共用 `PrivacyShieldDecision`/`AppModel.isPrivacyShielded`；`lockOnInactive` 切后台
///   清空 `menuBarStore` 敏感内容；未开启时不清场、不遮罩。
@MainActor
final class MacR1WebURLPrivacyTests: XCTestCase {
    // MARK: - Fixtures

    private actor PrivacyFixtureAuth: AppAuthentication {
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

    private final class PrivacyFixtureTransport: URLProtocol, @unchecked Sendable {
        override class func canInit(with request: URLRequest) -> Bool { true }
        override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
        override func stopLoading() {}

        override func startLoading() {
            guard let url = request.url, url.host == "h1.test" else {
                client?.urlProtocol(self, didFailWithError: URLError(.badURL))
                return
            }
            let body: String
            switch url.path {
            case "/api/v1/inbox/messages":
                body = #"""
                [{"id":1,"source_name":"邮箱","source_type":"imap","subject":"虚构主题","sender":"a@example.test","recipient":"b@example.test","received_at":"2026-12-24T10:00:00Z","has_attachments":false,"attachment_count":0,"attachments":[],"is_read":false}]
                """#
            case "/api/v1/inbox/messages/counts":
                body = #"{"total":1,"unread":1}"#
            case "/api/v1/inbox/returned-filings":
                body = #"{"items":[]}"#
            case "/api/v1/contracts/contracts":
                body = #"{"items":[]}"#
            default:
                body = "[]"
            }
            let response = HTTPURLResponse(url: url, statusCode: 200, httpVersion: nil, headerFields: ["Content-Type": "application/json"])!
            client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: Data(body.utf8))
            client?.urlProtocolDidFinishLoading(self)
        }
    }

    private final class PrivacyEmptyDraftStorage: DraftStorage {
        func read(for account: AccountNamespace) throws -> Data? { nil }
        func write(_ data: Data, for account: AccountNamespace) throws {}
    }

    private func suite() -> UserDefaults {
        UserDefaults(suiteName: "macr1-weburl-privacy-\(UUID().uuidString)")!
    }

    private func makeModel(
        webURL: String = "https://h1.test",
        apiBaseURL: String = "https://h1.test/api/v1"
    ) -> AppModel {
        let defaults = suite()
        defaults.set(false, forKey: "fachuan.notificationsEnabled")
        let settings = SettingsStore(defaults: defaults, environment: [
            "FACHUAN_API_BASE_URL": apiBaseURL,
            "FACHUAN_WEB_URL": webURL,
        ])
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [PrivacyFixtureTransport.self]
        let key = SymmetricKey(size: .bits256)
        let cacheDirectory = URL.temporaryDirectory
            .appending(path: "macr1-weburl-privacy-\(UUID().uuidString)", directoryHint: .isDirectory)
        return AppModel(
            settings: settings,
            session: URLSession(configuration: config),
            auth: PrivacyFixtureAuth(),
            draftStorage: { PrivacyEmptyDraftStorage() },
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

    // MARK: - P1-7：SettingsStore.webURL 校验 fail-closed

    func testDefaultWebURLIsValidWithoutIssue() {
        let settings = SettingsStore(defaults: suite(), environment: [:])
        XCTAssertNil(settings.webURLIssue)
        XCTAssertEqual(settings.webURL, SettingsStore.defaultWebURL)
        XCTAssertEqual(settings.webURLValue?.absoluteString, SettingsStore.defaultWebURL)
        XCTAssertEqual(settings.effectiveWebURLString, SettingsStore.defaultWebURL)
    }

    func testValidHTTPSAndLoopbackHTTPWebURLsCommitTrimmedAndPersist() {
        let defaults = suite()
        let settings = SettingsStore(defaults: defaults, environment: [:])

        settings.webURL = "  https://web.example.test  "
        XCTAssertNil(settings.webURLIssue)
        XCTAssertEqual(settings.effectiveWebURL?.absoluteString, "https://web.example.test")
        XCTAssertEqual(settings.effectiveWebURLString, "https://web.example.test")
        XCTAssertEqual(settings.committedWebURL, "https://web.example.test", "合法输入持久化归一化（trimmed）值")
        XCTAssertEqual(defaults.string(forKey: "fachuan.webURL"), "https://web.example.test")
        XCTAssertEqual(settings.webURL, "  https://web.example.test  ", "草稿保留用户输入，不中途改写输入框")

        // 本机回环 http 放行（本地联调）：127.0.0.1 / localhost / ::1
        for loopback in ["http://127.0.0.1:5173", "http://localhost:5090", "http://[::1]:5090"] {
            settings.webURL = loopback
            XCTAssertNil(settings.webURLIssue, "回环 http 应放行：\(loopback)")
            XCTAssertEqual(settings.effectiveWebURL?.absoluteString, loopback)
            XCTAssertEqual(defaults.string(forKey: "fachuan.webURL"), loopback)
        }

        // 上一次非法输入后重新输入合法地址：错误清除、生效地址更新
        settings.webURL = "http://attacker.example"
        XCTAssertNotNil(settings.webURLIssue)
        settings.webURL = "https://fixed.example.test"
        XCTAssertNil(settings.webURLIssue)
        XCTAssertEqual(settings.effectiveWebURL?.absoluteString, "https://fixed.example.test")
        XCTAssertEqual(defaults.string(forKey: "fachuan.webURL"), "https://fixed.example.test")
    }

    func testPlaintextHTTPToArbitraryOriginIsRejectedAndDoesNotOverwritePersistedValue() {
        let defaults = suite()
        let first = "https://first.example.test"
        let settings = SettingsStore(defaults: defaults, environment: ["FACHUAN_WEB_URL": first])
        XCTAssertNil(settings.webURLIssue)
        XCTAssertEqual(settings.effectiveWebURL?.absoluteString, first)
        XCTAssertNil(defaults.string(forKey: "fachuan.webURL"), "环境变量值不写回 UserDefaults")

        let rejected = "http://attacker.example"
        settings.webURL = rejected
        XCTAssertEqual(settings.webURLIssue, .plaintextHTTPNotAllowed)
        XCTAssertEqual(settings.webURL, rejected, "被拒绝的输入原样留在输入框里")
        XCTAssertEqual(settings.effectiveWebURL?.absoluteString, first, "非法输入不得改写生效地址")
        XCTAssertEqual(settings.committedWebURL, first, "非法输入不得改写已提交地址")
        XCTAssertNil(defaults.string(forKey: "fachuan.webURL"), "非法草稿不得写入 UserDefaults")
    }

    func testWebURLRejectsQueryFragmentCredentialsAndNonHTTPSchemes() {
        let settings = SettingsStore(defaults: suite(), environment: ["FACHUAN_WEB_URL": "https://first.example.test"])
        let cases: [(String, DeploymentURLIssue)] = [
            ("https://attacker.example/path?x=1", .queryOrFragmentNotAllowed),
            ("https://attacker.example/#frag", .queryOrFragmentNotAllowed),
            ("https://user:pass@attacker.example", .credentialsNotAllowed), // pragma: allowlist secret
            ("https://user@attacker.example", .credentialsNotAllowed),
            ("ftp://attacker.example", .unsupportedScheme("ftp")),
            ("   ", .empty),
        ]
        for (raw, expected) in cases {
            settings.webURL = raw
            XCTAssertEqual(settings.webURLIssue, expected, "输入 \(raw) 应被拒绝为 \(expected)")
            XCTAssertEqual(settings.webURL, raw)
            XCTAssertEqual(settings.effectiveWebURL?.absoluteString, "https://first.example.test", "非法输入不覆盖上一次有效值：\(raw)")
        }
    }

    func testEnvironmentAndStoredInvalidWebURLFailClosedAtBoot() {
        // 环境变量非法：不回退默认（Release = 生产），不写回 UserDefaults
        let envDefaults = suite()
        let rawEnv = "http://attacker.example"
        let envSettings = SettingsStore(defaults: envDefaults, environment: ["FACHUAN_WEB_URL": rawEnv])
        XCTAssertEqual(envSettings.webURLIssue, .plaintextHTTPNotAllowed)
        XCTAssertEqual(envSettings.webURL, rawEnv, "输入框保留原值，不覆盖为默认地址")
        XCTAssertNil(envSettings.effectiveWebURL, "启动期非法配置必须 fail-closed，不得回退默认地址")
        XCTAssertNil(envSettings.webURLValue)
        XCTAssertNil(envSettings.effectiveWebURLString)
        XCTAssertNil(envDefaults.string(forKey: "fachuan.webURL"))

        // UserDefaults 里历史非法值：同样 fail-closed，且不静默改写持久化值
        let storedDefaults = suite()
        let rawStored = "https://attacker.example?token=leak"
        storedDefaults.set(rawStored, forKey: "fachuan.webURL")
        let storedSettings = SettingsStore(defaults: storedDefaults, environment: [:])
        XCTAssertEqual(storedSettings.webURLIssue, .queryOrFragmentNotAllowed)
        XCTAssertEqual(storedSettings.webURL, rawStored)
        XCTAssertNil(storedSettings.effectiveWebURL)
        XCTAssertEqual(storedDefaults.string(forKey: "fachuan.webURL"), rawStored, "不静默改写持久化值")
    }

    func testRevertAndUseDefaultWebURLDraftRecoverFromInvalidInput() {
        let defaults = suite()
        let first = "https://first.example.test"
        let settings = SettingsStore(defaults: defaults, environment: ["FACHUAN_WEB_URL": first])

        settings.webURL = "http://attacker.example"
        XCTAssertEqual(settings.webURLIssue, .plaintextHTTPNotAllowed)
        settings.revertWebURLDraft()
        XCTAssertNil(settings.webURLIssue)
        XCTAssertEqual(settings.webURL, first, "改用当前生效地址恢复上一次有效值")
        XCTAssertEqual(settings.effectiveWebURL?.absoluteString, first)

        settings.webURL = "http://attacker.example"
        settings.useDefaultWebURLDraft()
        XCTAssertNil(settings.webURLIssue)
        XCTAssertEqual(settings.webURL, SettingsStore.defaultWebURL)
        XCTAssertEqual(settings.effectiveWebURL?.absoluteString, SettingsStore.defaultWebURL)

        // 启动即非法（无生效地址）：revert 回到默认（显式用户动作），useDefault 同样恢复默认
        let bootInvalid = SettingsStore(defaults: suite(), environment: ["FACHUAN_WEB_URL": "http://attacker.example"])
        XCTAssertNil(bootInvalid.effectiveWebURL)
        bootInvalid.revertWebURLDraft()
        XCTAssertNil(bootInvalid.webURLIssue)
        XCTAssertEqual(bootInvalid.webURL, SettingsStore.defaultWebURL)
        XCTAssertEqual(bootInvalid.effectiveWebURL?.absoluteString, SettingsStore.defaultWebURL)

        // resetToDefaults 走校验流：清掉非法输入报错并回到默认合法地址
        let resetSettings = SettingsStore(defaults: suite(), environment: ["FACHUAN_WEB_URL": "http://attacker.example"])
        XCTAssertNotNil(resetSettings.webURLIssue)
        resetSettings.resetToDefaults()
        XCTAssertNil(resetSettings.webURLIssue)
        XCTAssertEqual(resetSettings.webURL, SettingsStore.defaultWebURL)
        XCTAssertEqual(resetSettings.effectiveWebURL?.absoluteString, SettingsStore.defaultWebURL)
    }

    // MARK: - P1-7：AppModel fail-closed 双闸

    func testAppModelPropagatesWebURLIssueAndBlocksWebTab() async {
        let app = makeModel(webURL: "http://attacker.example")
        XCTAssertEqual(app.webURLIssue, .plaintextHTTPNotAllowed)
        XCTAssertEqual(app.webTabConfiguration, .blocked(.plaintextHTTPNotAllowed))
        XCTAssertNil(app.startupConfigurationIssue, "Web 地址非法不阻断 Bot：API 地址仍可用")
        XCTAssertNotNil(app.apiURL)

        // Web 地址非法时更新检查也不发请求（不使用占位默认地址）
        let result = await app.checkForUpdates(currentVersion: "1.0")
        XCTAssertEqual(result, .unavailable(reason: "Web 地址配置无效，请先在设置中修正"))
    }

    func testAppModelValidWebURLIsReady() {
        let app = makeModel(webURL: "https://h1.test")
        XCTAssertNil(app.webURLIssue)
        XCTAssertEqual(app.webTabConfiguration, .ready(URL(string: "https://h1.test")!))
    }

    // MARK: - P1-8：主窗 / 菜单栏同源遮罩 + 切后台清 menuBarStore

    func testPrivacyShieldDecisionCoversAllCombinations() {
        // deviceLocked 任一为真 → 遮罩
        XCTAssertTrue(PrivacyShieldDecision(deviceLocked: true, biometricLocked: false, lockOnInactive: false, appInactive: false).isShielded)
        // biometricLocked 任一为真 → 遮罩
        XCTAssertTrue(PrivacyShieldDecision(deviceLocked: false, biometricLocked: true, lockOnInactive: false, appInactive: false).isShielded)
        // 仅 lockOnInactive + appInactive 同时成立才遮罩（主窗与菜单栏共享同一判定）
        XCTAssertTrue(PrivacyShieldDecision(deviceLocked: false, biometricLocked: false, lockOnInactive: true, appInactive: true).isShielded)
        XCTAssertFalse(PrivacyShieldDecision(deviceLocked: false, biometricLocked: false, lockOnInactive: true, appInactive: false).isShielded)
        XCTAssertFalse(PrivacyShieldDecision(deviceLocked: false, biometricLocked: false, lockOnInactive: false, appInactive: true).isShielded, "未开启 lockOnInactive 时切后台不遮挡")
        XCTAssertFalse(PrivacyShieldDecision(deviceLocked: false, biometricLocked: false, lockOnInactive: false, appInactive: false).isShielded)
    }

    func testLockOnInactiveBackgroundShieldsMenuBarAndClearsStore() async throws {
        let app = makeModel()
        await app.login(username: "1", password: "")
        try await waitFor { app.user != nil && app.menuBarStore != nil }
        let menuStore = try XCTUnwrap(app.menuBarStore)
        app.settings.lockOnInactive = true

        await menuStore.loadInbox()
        XCTAssertFalse(menuStore.inboxMessages.isEmpty, "前提：菜单栏 store 已载入敏感列表明细")
        XCTAssertFalse(app.isPrivacyShielded)

        // 切后台（App 级非活跃）：主窗与菜单栏共用 isPrivacyShielded = true，同时清空菜单栏敏感内容
        app.applyAppScenePhase(active: false)
        XCTAssertTrue(app.isAppInactive)
        XCTAssertTrue(app.isInactivityShielded)
        XCTAssertTrue(app.isPrivacyShielded, "lockOnInactive 切后台必须同时遮住菜单栏")
        XCTAssertTrue(menuStore.inboxMessages.isEmpty, "切后台必须清空 menuBarStore 敏感列表")
        XCTAssertNil(menuStore.inboxDetail)

        // 回前台：遮罩撤下（MenuBarRootView.onChange(isPrivacyShielded) 负责重拉）
        app.applyAppScenePhase(active: true)
        XCTAssertFalse(app.isAppInactive)
        XCTAssertFalse(app.isPrivacyShielded)

        await app.logout()
    }

    func testLockOnInactiveOffKeepsMenuBarUnshieldedAndKeepsStoreOnBackground() async throws {
        let app = makeModel()
        await app.login(username: "1", password: "")
        try await waitFor { app.user != nil && app.menuBarStore != nil }
        let menuStore = try XCTUnwrap(app.menuBarStore)
        XCTAssertFalse(app.settings.lockOnInactive, "macOS 默认关闭 lockOnInactive")

        await menuStore.loadInbox()
        XCTAssertFalse(menuStore.inboxMessages.isEmpty)

        app.applyAppScenePhase(active: false)
        XCTAssertTrue(app.isAppInactive)
        XCTAssertFalse(app.isPrivacyShielded, "未开启 lockOnInactive 时切后台不遮挡")
        XCTAssertFalse(menuStore.inboxMessages.isEmpty, "未开启 lockOnInactive 时切后台不清场")

        app.applyAppScenePhase(active: true)
        await app.logout()
    }

    func testScreenLockShieldsMenuBarEvenWhenAppActive() async {
        let app = makeModel()
        XCTAssertFalse(app.isPrivacyShielded)
        app.applyMacScreenLockState(true)
        XCTAssertTrue(app.isMacScreenLocked)
        XCTAssertTrue(app.isPrivacyShielded, "系统锁屏必须同时遮住菜单栏（即使 App 仍 active）")
        app.applyMacScreenLockState(false)
        XCTAssertFalse(app.isPrivacyShielded)
    }
}
