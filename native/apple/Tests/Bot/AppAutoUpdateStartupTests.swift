import CryptoKit
import Foundation
import XCTest
import FachuanKit

/// AUDIT P3-1：iOS 启动自动检查更新（24h 节流 + 失败静默 + 去重）、`lastUpdateCheckAt` 消费、
/// macOS `resetSettings()` 同步 Sparkle 自动检查开关。
@MainActor
final class AppAutoUpdateStartupTests: XCTestCase {
    // MARK: - Fixtures

    private actor UpdateFixtureAuth: AppAuthentication {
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

    /// URLProtocol 桩：记录 appcast 请求，可配置延迟 / 状态码 / 响应体 / 传输错误。
    private final class UpdateTransport: URLProtocol, @unchecked Sendable {
        struct Stub: Sendable {
            var statusCode = 200
            var body = #"{"version":"1.2.0"}"#
            var error: Error?
            var delay: TimeInterval = 0
        }

        final class State: @unchecked Sendable {
            private let lock = NSLock()
            private var _stub = Stub()
            private var _paths: [String] = []

            func reset() {
                lock.withLock {
                    _stub = Stub()
                    _paths = []
                }
            }
            func set(_ stub: Stub) { lock.withLock { _stub = stub } }
            func record(_ path: String) { lock.withLock { _paths.append(path) } }
            var paths: [String] { lock.withLock { _paths } }
            var stub: Stub { lock.withLock { _stub } }
        }

        static let state = State()

        override class func canInit(with request: URLRequest) -> Bool { true }
        override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
        override func stopLoading() {}

        override func startLoading() {
            guard let url = request.url else {
                client?.urlProtocol(self, didFailWithError: URLError(.badURL))
                return
            }
            Self.state.record(url.path)
            let stub = Self.state.stub
            if stub.delay > 0 {
                DispatchQueue.global().asyncAfter(deadline: .now() + stub.delay) { [weak self] in
                    self?.deliver(url: url, stub: stub)
                }
            } else {
                deliver(url: url, stub: stub)
            }
        }

        private func deliver(url: URL, stub: Stub) {
            if let error = stub.error {
                client?.urlProtocol(self, didFailWithError: error)
                return
            }
            guard let response = HTTPURLResponse(
                url: url,
                statusCode: stub.statusCode,
                httpVersion: nil,
                headerFields: ["Content-Type": "application/json"]
            ) else {
                client?.urlProtocol(self, didFailWithError: URLError(.badServerResponse))
                return
            }
            client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: Data(stub.body.utf8))
            client?.urlProtocolDidFinishLoading(self)
        }
    }

    private final class UpdateEmptyDraftStorage: DraftStorage {
        func read(for account: AccountNamespace) throws -> Data? { nil }
        func write(_ data: Data, for account: AccountNamespace) throws {}
    }

    private let fixedNow = Date(timeIntervalSince1970: 1_767_225_600)

    private func suite() -> UserDefaults {
        UserDefaults(suiteName: "app-auto-update-\(UUID().uuidString)")!
    }

    private func makeModel(
        defaults: UserDefaults? = nil,
        webURL: String = "https://updates.example.test",
        autoCheckUpdates: Bool = true,
        lastCheckAt: Date? = nil
    ) -> AppModel {
        let defaults = defaults ?? suite()
        defaults.set(false, forKey: "fachuan.notificationsEnabled")
        defaults.set(autoCheckUpdates, forKey: "fachuan.autoCheckUpdates")
        if let lastCheckAt {
            defaults.set(lastCheckAt, forKey: "fachuan.lastUpdateCheckAt")
        }
        let settings = SettingsStore(defaults: defaults, environment: [
            "FACHUAN_API_BASE_URL": "https://updates.example.test/api/v1",
            "FACHUAN_WEB_URL": webURL,
        ])
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [UpdateTransport.self]
        let key = SymmetricKey(size: .bits256)
        let cacheDirectory = URL.temporaryDirectory
            .appending(path: "app-auto-update-\(UUID().uuidString)", directoryHint: .isDirectory)
        return AppModel(
            settings: settings,
            session: URLSession(configuration: config),
            auth: UpdateFixtureAuth(),
            draftStorage: { UpdateEmptyDraftStorage() },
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

    override func setUp() async throws {
        UpdateTransport.state.reset()
    }

    override func tearDown() async throws {
        UpdateTransport.state.reset()
    }

    // MARK: - 24h 节流 + 写入 lastUpdateCheckAt

    func testAutoCheckSkipsWhenLastCheckWithin24Hours() async {
        let model = makeModel(lastCheckAt: fixedNow.addingTimeInterval(-23 * 3600))
        let result = await model.autoCheckForUpdatesIfDue(now: fixedNow, currentVersion: "1.0")
        XCTAssertNil(result, "距上次 < 24h 不发起自动检查")
        XCTAssertTrue(UpdateTransport.state.paths.isEmpty, "不应发任何 appcast 请求")
        XCTAssertEqual(
            model.settings.lastUpdateCheckAt,
            fixedNow.addingTimeInterval(-23 * 3600),
            "跳过时不得改写上次检查时间"
        )
    }

    func testAutoCheckFiresWhenNeverCheckedAndWritesTimestamp() async {
        let defaults = suite()
        let model = makeModel(defaults: defaults)
        XCTAssertNil(model.settings.lastUpdateCheckAt)
        let result = await model.autoCheckForUpdatesIfDue(now: fixedNow, currentVersion: "1.0")
        XCTAssertNotNil(result, "从未检查且开关开启 → 发起一次检查")
        XCTAssertEqual(UpdateTransport.state.paths, ["/releases/apple-appcast.json"])
        XCTAssertEqual(model.settings.lastUpdateCheckAt, fixedNow, "检查完成后写入 lastUpdateCheckAt")
        XCTAssertEqual(
            defaults.object(forKey: "fachuan.lastUpdateCheckAt") as? Date,
            fixedNow,
            "时间戳必须持久化到 UserDefaults（重启后仍生效）"
        )
    }

    func testAutoCheckFiresAtExactly24Hours() async {
        let last = fixedNow.addingTimeInterval(-24 * 3600)
        let model = makeModel(lastCheckAt: last)
        let result = await model.autoCheckForUpdatesIfDue(now: fixedNow, currentVersion: "1.0")
        XCTAssertNotNil(result, "恰好满 24h → 允许再检查")
        XCTAssertEqual(UpdateTransport.state.paths.count, 1)
        XCTAssertEqual(model.settings.lastUpdateCheckAt, fixedNow)
    }

    func testAutoCheckSkipsWhenSwitchDisabled() async {
        let defaults = suite()
        let model = makeModel(defaults: defaults, autoCheckUpdates: false)
        let result = await model.autoCheckForUpdatesIfDue(now: fixedNow, currentVersion: "1.0")
        XCTAssertNil(result, "开关关闭不自动检查")
        XCTAssertTrue(UpdateTransport.state.paths.isEmpty)
        XCTAssertNil(model.settings.lastUpdateCheckAt, "开关关闭不应写尝试时间")
        XCTAssertNil(defaults.object(forKey: "fachuan.lastUpdateCheckAt"))
    }

    func testAutoCheckDoesNotRepeatWithin24HoursAfterSuccess() async {
        let model = makeModel()
        _ = await model.autoCheckForUpdatesIfDue(now: fixedNow, currentVersion: "1.0")
        XCTAssertEqual(UpdateTransport.state.paths.count, 1)

        let repeatResult = await model.autoCheckForUpdatesIfDue(
            now: fixedNow.addingTimeInterval(3600),
            currentVersion: "1.0"
        )
        XCTAssertNil(repeatResult, "24h 内再次调用不重复发请求")
        XCTAssertEqual(UpdateTransport.state.paths.count, 1, "请求总数仍为 1")
        XCTAssertEqual(model.settings.lastUpdateCheckAt, fixedNow)

        let nextDay = await model.autoCheckForUpdatesIfDue(
            now: fixedNow.addingTimeInterval(24 * 3600),
            currentVersion: "1.0"
        )
        XCTAssertNotNil(nextDay, "满 24h 后再次允许检查")
        XCTAssertEqual(UpdateTransport.state.paths.count, 2)
        XCTAssertEqual(model.settings.lastUpdateCheckAt, fixedNow.addingTimeInterval(24 * 3600))
    }

    func testAutoCheckRecordsTimestampOnFailureAndDoesNotThrow() async {
        UpdateTransport.state.set(.init(statusCode: 503, body: "{}"))
        let model = makeModel()
        let result = await model.autoCheckForUpdatesIfDue(now: fixedNow, currentVersion: "1.0")
        XCTAssertEqual(result, .unavailable(reason: "暂未发布更新通道"), "失败返回三态结果，不抛错")
        XCTAssertEqual(model.settings.lastUpdateCheckAt, fixedNow, "失败也记录尝试时间")

        let second = await model.autoCheckForUpdatesIfDue(
            now: fixedNow.addingTimeInterval(600),
            currentVersion: "1.0"
        )
        XCTAssertNil(second, "失败后 24h 内不重复尝试（限流）")
        XCTAssertEqual(UpdateTransport.state.paths.count, 1)

        // 传输错误同样静默记录。
        UpdateTransport.state.reset()
        let offlineModel = makeModel()
        UpdateTransport.state.set(.init(error: URLError(.notConnectedToInternet)))
        let offline = await offlineModel.autoCheckForUpdatesIfDue(now: fixedNow, currentVersion: "1.0")
        XCTAssertEqual(offline, .unavailable(reason: "无法连接更新服务"))
        XCTAssertEqual(offlineModel.settings.lastUpdateCheckAt, fixedNow, "传输错误也写入尝试时间")
    }

    func testAutoCheckSkipsWebURLIssueButStillRecordsTimestamp() async {
        let model = makeModel(webURL: "http://attacker.example")
        XCTAssertNotNil(model.webURLIssue)
        let result = await model.autoCheckForUpdatesIfDue(now: fixedNow, currentVersion: "1.0")
        XCTAssertEqual(result, .unavailable(reason: "Web 地址配置无效，请先在设置中修正"), "webURLIssue fail-closed")
        XCTAssertTrue(UpdateTransport.state.paths.isEmpty, "Web 地址非法时不发请求")
        XCTAssertEqual(model.settings.lastUpdateCheckAt, fixedNow, "fail-closed 跳过也记录，避免每次启动重试")

        let second = await model.autoCheckForUpdatesIfDue(
            now: fixedNow.addingTimeInterval(60),
            currentVersion: "1.0"
        )
        XCTAssertNil(second)
        XCTAssertEqual(UpdateTransport.state.paths.count, 0)
    }

    func testConcurrentAutoCheckRequestsAreDeduplicated() async throws {
        UpdateTransport.state.set(.init(delay: 0.2))
        let model = makeModel()
        let first = Task { @MainActor in
            await model.autoCheckForUpdatesIfDue(now: fixedNow, currentVersion: "1.0")
        }
        try await waitFor { UpdateTransport.state.paths.count == 1 }
        let second = await model.autoCheckForUpdatesIfDue(now: fixedNow, currentVersion: "1.0")
        XCTAssertNil(second, "已有检查在途时并发调用直接跳过")
        let firstResult = await first.value
        XCTAssertNotNil(firstResult)
        XCTAssertEqual(UpdateTransport.state.paths.count, 1, "并发只发一个 appcast 请求")
        XCTAssertEqual(model.settings.lastUpdateCheckAt, fixedNow)
    }

    // MARK: - SettingsStore 导出 / 重置语义保持

    func testLastUpdateCheckAtNotExportedAndResetKeepsAutoCheckDefault() throws {
        let defaults = suite()
        defaults.set(false, forKey: "fachuan.notificationsEnabled")
        let settings = SettingsStore(defaults: defaults, environment: [:])
        settings.autoCheckUpdates = false
        settings.lastUpdateCheckAt = fixedNow

        let data = try settings.exportPortableSettings(appVersion: "1.0", platform: "iOS", exportedAt: fixedNow)
        let decoder = JSONDecoder()
        decoder.dateDecodingStrategy = .iso8601
        let payload = try decoder.decode(SettingsStore.PortableSettings.self, from: data)
        XCTAssertEqual(payload.settings["autoCheckUpdates"], .bool(false), "autoCheckUpdates 继续在白名单导出")
        XCTAssertNil(
            payload.settings["lastUpdateCheckAt"],
            "lastUpdateCheckAt 不在 13 个白名单键内（导出面保持不变）"
        )
        XCTAssertEqual(SettingsStore.PortableKey.allCases.count, 13)

        settings.resetToDefaults()
        XCTAssertTrue(settings.autoCheckUpdates, "恢复默认后 autoCheckUpdates 回到 true")
        XCTAssertEqual(settings.lastUpdateCheckAt, fixedNow, "恢复默认不改写 lastUpdateCheckAt（时间戳非偏好）")
    }

    // MARK: - 接线源码守卫

    private var appleRoot: URL {
        URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent() // Bot
            .deletingLastPathComponent() // Tests
            .deletingLastPathComponent() // apple
    }

    func testIOSStartupHooksAutoCheckAfterLogin() throws {
        let source = try String(
            contentsOf: appleRoot.appendingPathComponent("Apps/Shared/FachuanApp.swift"),
            encoding: .utf8
        )
        XCTAssertTrue(
            source.contains(".task(id: model.user != nil)"),
            "iOS 标签根必须按登录态触发启动自动检查"
        )
        XCTAssertTrue(
            source.contains("await model.autoCheckForUpdatesIfDue()"),
            "iOS 启动登录后必须调用 AppModel.autoCheckForUpdatesIfDue()"
        )
        XCTAssertTrue(
            source.contains("await model.restore()"),
            "原有启动恢复入口保持不变（自动检查挂在其后独立 task，不阻塞启动）"
        )
        // macOS 分支（FachuanApp 顶部 #if os(macOS) ... #else iOSTabs ... #endif）不调用：
        let macOSPart = source.components(separatedBy: "private var iOSTabs").first ?? ""
        XCTAssertFalse(
            macOSPart.contains("autoCheckForUpdatesIfDue"),
            "macOS 由 Sparkle 自行周期检查，不得重复发 AppUpdateChecker 请求"
        )
    }

    func testIOSManualCheckRecordsLastUpdateCheckAt() throws {
        let source = try String(
            contentsOf: appleRoot.appendingPathComponent("Apps/iOS/iOSSettingsView.swift"),
            encoding: .utf8
        )
        let checkUpdates = try XCTUnwrap(source.range(of: "private func checkUpdates() async"))
        let tail = String(source[checkUpdates.lowerBound...])
        let body = String(tail.prefix(500))
        XCTAssertTrue(
            body.contains("settings.lastUpdateCheckAt = Date()"),
            "iOS 手动检查也必须写回 lastUpdateCheckAt（失败也记录）"
        )
    }

    func testMacResetSettingsSyncsSparkleAutoCheck() throws {
        let source = try String(
            contentsOf: appleRoot.appendingPathComponent("Apps/macOS/SettingsView+PermissionsAndData.swift"),
            encoding: .utf8
        )
        let reset = try XCTUnwrap(source.range(of: "private func resetSettings()"))
        let tail = String(source[reset.lowerBound...])
        let body = String(tail.prefix(800))
        let resetToDefaults = try XCTUnwrap(body.range(of: "settings.resetToDefaults()"))
        let sparkle = try XCTUnwrap(body.range(of: "AppUpdaterBridge.shared.setAutomaticallyChecksForUpdates(true)"))
        XCTAssertLessThan(
            resetToDefaults.lowerBound,
            sparkle.lowerBound,
            "resetSettings 必须先把 settings 恢复默认，再同步 Sparkle 自动检查开关"
        )
    }
}
