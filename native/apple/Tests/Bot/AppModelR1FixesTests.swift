import CryptoKit
import Foundation
import XCTest
import FachuanKit

/// 2026-12-27 macOS 原生客户端 R1：AppModel 壳层修复的行为测试。
/// - P1-3（QUALITY §0 #9）：系统通知 observer 在 deinit 统一移除（不随构造次数累计）。
/// - P1-2（QUALITY §0 #4）：冷启 bootstrap 三路并行（backends / sessions / scopeOptions）。
/// - P2-3（MAC-R1-006）：notificationsEnabled 默认 true 时登录后只在 `.notDetermined` 请求一次授权。
/// - P2-4（MAC-R1-002）：⌘, 持久打开设置请求标记「消费一次即清」。
@MainActor
final class AppModelR1FixesTests: XCTestCase {
    // MARK: - Fixtures

    /// 仅用于本次测试的隔离 Auth 替身（不碰钥匙串/网络）。
    private actor R1Auth: AppAuthentication {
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

    /// 通知出口替身：可配置授权三态，记录 requestAuthorization 次数；请求成功后模拟系统把状态改为已允许。
    private final class R1NotificationSink: AppNotificationSink, @unchecked Sendable {
        private let lock = NSLock()
        private var _state: AppNotificationAuthorizationState
        private var _authorizationRequests = 0
        private var _posts = 0
        private var _withdrawn: [String] = []

        init(state: AppNotificationAuthorizationState = .notDetermined) {
            _state = state
        }

        var state: AppNotificationAuthorizationState { lock.withLock { _state } }
        func setState(_ value: AppNotificationAuthorizationState) { lock.withLock { _state = value } }
        var authorizationRequests: Int { lock.withLock { _authorizationRequests } }
        var posts: Int { lock.withLock { _posts } }
        var withdrawn: [String] { lock.withLock { _withdrawn } }

        func authorizationState() async -> AppNotificationAuthorizationState { state }

        func requestAuthorization() async {
            lock.withLock {
                _authorizationRequests += 1
                if _state == .notDetermined { _state = .authorized }
            }
        }

        func post(title: String, body: String, identifier: String, userInfo: [String: String]) {
            lock.withLock { _posts += 1 }
        }

        func withdraw(_ identifiers: [String]) {
            lock.withLock { _withdrawn.append(contentsOf: identifiers) }
        }
    }

    /// 慢响应传输桩：记录每个请求的开始/结束时间（用于断言冷启 RTT 并行），可让 backends 失败。
    private final class R1Transport: URLProtocol, @unchecked Sendable {
        struct Record: Sendable {
            let path: String
            let start: Date
            let end: Date
        }

        final class State: @unchecked Sendable {
            private let lock = NSLock()
            var records: [Record] = []
            var failBackends = false
            var delay: TimeInterval = 0.12

            func reset() {
                lock.withLock {
                    records = []
                    failBackends = false
                    delay = 0.12
                }
            }
            func setFailBackends(_ value: Bool) { lock.withLock { failBackends = value } }
            func setDelay(_ value: TimeInterval) { lock.withLock { delay = value } }
            func snapshot() -> (records: [Record], failBackends: Bool, delay: TimeInterval) {
                lock.withLock { (records, failBackends, delay) }
            }
            func append(start: Date, path: String) {
                lock.withLock { records.append(Record(path: path, start: start, end: start)) }
            }
            func close(path: String, start: Date, end: Date) {
                lock.withLock {
                    if let index = records.lastIndex(where: { $0.path == path && $0.start == start && $0.end == $0.start }) {
                        records[index] = Record(path: path, start: start, end: end)
                    }
                }
            }
        }

        static let state = State()

        override class func canInit(with request: URLRequest) -> Bool { true }
        override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
        override func stopLoading() {}

        override func startLoading() {
            guard let url = request.url, url.host == "h1.test" else {
                client?.urlProtocol(self, didFailWithError: URLError(.badURL))
                return
            }
            let path = url.path
            let start = Date()
            Self.state.append(start: start, path: path)
            let (_, failBackends, delay) = Self.state.snapshot()
            DispatchQueue.global().asyncAfter(deadline: .now() + delay) { [weak self] in
                guard let self else { return }
                let end = Date()
                Self.state.close(path: path, start: start, end: end)
                let status: Int
                let body: String
                if path.hasSuffix("/agent/backends") {
                    if failBackends {
                        status = 500
                        body = #"{"detail":"backends down"}"#
                    } else {
                        status = 200
                        body = #"[{"kind":"pi","label":"Pydantic AI","description":"默认","available":true,"reason":"","models":["kimi-2.6"],"default_model":"kimi-2.6","thinking_levels":["off","low","high"]}]"#
                    }
                } else if path.hasSuffix("/agent/sessions") {
                    status = 200
                    body = #"[{"session_id":"A","title":"甲","origin":"chat","agent_kind":"pi","status":"active","llm_model":"","created_at":"","updated_at":""}]"#
                } else if path.hasSuffix("/contracts/contracts") {
                    status = 200
                    body = #"{"items":[{"id":1,"name":"合同甲","status":"active"}]}"#
                } else if path.hasSuffix("/cases/cases") {
                    status = 200
                    body = #"[{"id":2,"name":"案件乙","status":"active"}]"#
                } else if path.hasSuffix("/stats") {
                    status = 200
                    body = #"{"input_tokens":0,"output_tokens":0,"cache_read_tokens":0,"cache_write_tokens":0}"#
                } else {
                    status = 200
                    body = "[]"
                }
                let response = HTTPURLResponse(url: url, statusCode: status, httpVersion: nil, headerFields: ["Content-Type": "application/json"])!
                self.client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
                self.client?.urlProtocol(self, didLoad: Data(body.utf8))
                self.client?.urlProtocolDidFinishLoading(self)
            }
        }
    }

    private let directory = URL.temporaryDirectory
        .appending(path: "appmodel-r1-\(UUID().uuidString)", directoryHint: .isDirectory)
    private let key = SymmetricKey(size: .bits256)

    private func makeModel(notificationsEnabled: Bool, sink: (any AppNotificationSink)? = nil) -> AppModel {
        let suite = "appmodel-r1-\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defaults.set(notificationsEnabled, forKey: "fachuan.notificationsEnabled")
        let settings = SettingsStore(defaults: defaults, environment: [
            "FACHUAN_API_BASE_URL": "https://h1.test/api/v1",
            "FACHUAN_WEB_URL": "https://h1.test",
        ])
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [R1Transport.self]
        let directory = self.directory
        let key = self.key
        return AppModel(
            settings: settings,
            session: URLSession(configuration: config),
            auth: R1Auth(),
            draftStorage: { EmptyR1DraftStorage() },
            cacheStore: EncryptedSQLiteCacheStore(
                directory: directory.appending(path: "cache", directoryHint: .isDirectory),
                keyProvider: { _, _ in key }
            ),
            notificationSink: sink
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
        R1Transport.state.reset()
    }

    override func tearDown() async throws {
        R1Transport.state.reset()
    }

    // MARK: - P1-3：系统通知 observer 生命周期

    #if os(macOS)
    func testSystemNotificationObserversAreRemovedWhenAppModelDeallocates() async throws {
        let baseline = AppSystemObserverBag.liveCount
        var app: AppModel? = makeModel(notificationsEnabled: false)
        XCTAssertEqual(app?.systemObserverCount, 9, "macOS AppModel 构造应登记 9 个系统通知 observer")
        XCTAssertEqual(AppSystemObserverBag.liveCount, baseline + 9)
        weak let weakModel = app
        app = nil
        // deinit 同步执行 systemObservers.removeAll()；等待弱引用归零。
        try await waitFor { weakModel == nil }
        XCTAssertEqual(AppSystemObserverBag.liveCount, baseline, "AppModel 释放后不得残留系统通知 observer")

        // 多次构造/释放不累计。
        for _ in 0..<5 {
            var repeated: AppModel? = makeModel(notificationsEnabled: false)
            XCTAssertEqual(repeated?.systemObserverCount, 9)
            repeated = nil
        }
        try await waitFor { AppSystemObserverBag.liveCount == baseline }
        XCTAssertEqual(AppSystemObserverBag.liveCount, baseline, "重复构造/释放后 observer 数不增长")
    }
    #endif

    // MARK: - P1-2：冷启 bootstrap 并行

    func testPrimaryBootstrapLoadsBackendsSessionsAndScopesInParallel() async throws {
        R1Transport.state.setDelay(0.15)
        let app = makeModel(notificationsEnabled: false)
        await app.login(username: "1", password: "")
        let store = try XCTUnwrap(app.store)
        try await waitFor {
            !store.backends.isEmpty && !store.sessions.isEmpty && !store.scopeOptions.isEmpty
        }
        await app.taskMonitor?.waitUntilIdle()
        let records = R1Transport.state.snapshot().records
        let backends = records.filter { $0.path.hasSuffix("/agent/backends") }
        let contracts = records.filter { $0.path.hasSuffix("/contracts/contracts") }
        let cases = records.filter { $0.path.hasSuffix("/cases/cases") }
        XCTAssertFalse(backends.isEmpty)
        XCTAssertFalse(contracts.isEmpty)
        XCTAssertFalse(cases.isEmpty)
        func overlaps(_ a: R1Transport.Record, _ b: R1Transport.Record) -> Bool {
            a.start < b.end && b.start < a.end
        }
        XCTAssertTrue(
            backends.contains { backend in contracts.contains { overlaps(backend, $0) } },
            "loadBackends 必须与 loadScopeOptions(合同) 并行发起"
        )
        XCTAssertTrue(
            backends.contains { backend in cases.contains { overlaps(backend, $0) } },
            "loadBackends 必须与 loadScopeOptions(案件) 并行发起"
        )
        XCTAssertEqual(store.backends.first?.kind, "pi")
        XCTAssertEqual(store.scopeOptions.count, 2)
        await app.logout()
    }

    func testSecondaryWindowBootstrapFiresAllThreeLoadsOnTheWireTogether() async throws {
        R1Transport.state.setDelay(0.15)
        let app = makeModel(notificationsEnabled: false)
        await app.login(username: "1", password: "")
        try await waitFor { app.store?.isScopeConfirmed == true }
        await app.taskMonitor?.waitUntilIdle()
        // 主窗口 bootstrap 与 TaskMonitor 首轮都已结束；清空记录后只观察副窗口的三路并行。
        R1Transport.state.reset()
        R1Transport.state.setDelay(0.15)
        let secondary = try XCTUnwrap(app.makeSecondaryWindowStore())
        try await waitFor {
            !secondary.backends.isEmpty && !secondary.sessions.isEmpty && !secondary.scopeOptions.isEmpty
        }
        let records = R1Transport.state.snapshot().records
        func record(_ suffix: String) -> [R1Transport.Record] {
            records.filter { $0.path.hasSuffix(suffix) }
        }
        let backends = record("/agent/backends")
        let sessions = record("/agent/sessions")
        let contracts = record("/contracts/contracts")
        let cases = record("/cases/cases")
        XCTAssertFalse(backends.isEmpty, "副窗口应请求 backends")
        XCTAssertFalse(sessions.isEmpty, "副窗口应请求 sessions")
        XCTAssertFalse(contracts.isEmpty && cases.isEmpty, "副窗口应请求 scopeOptions")
        func overlaps(_ a: R1Transport.Record, _ b: R1Transport.Record) -> Bool {
            a.start < b.end && b.start < a.end
        }
        let backend = try XCTUnwrap(backends.first)
        XCTAssertTrue(sessions.contains { overlaps(backend, $0) }, "backends 与 sessions 必须并行")
        XCTAssertTrue(contracts.contains { overlaps(backend, $0) }, "backends 与合同列表必须并行")
        XCTAssertTrue(cases.contains { overlaps(backend, $0) }, "backends 与案件列表必须并行")
        XCTAssertEqual(secondary.backends.first?.kind, "pi")
        XCTAssertEqual(secondary.scopeOptions.count, 2)
        await app.logout()
    }

    func testBootstrapBackendsFailureDoesNotBlockSessionsOrScopes() async throws {
        R1Transport.state.setFailBackends(true)
        let app = makeModel(notificationsEnabled: false)
        await app.login(username: "1", password: "")
        let store = try XCTUnwrap(app.store)
        try await waitFor { !store.sessions.isEmpty && !store.scopeOptions.isEmpty }
        XCTAssertTrue(store.backends.isEmpty, "backends 500 时模型列表保持为空")
        XCTAssertFalse(store.sessions.isEmpty, "backends 失败不得阻塞 sessions 加载")
        XCTAssertFalse(store.scopeOptions.isEmpty, "backends 失败不得阻塞 scopeOptions 加载")
        await app.logout()
    }

    // MARK: - P2-3：通知授权（MAC-R1-006）

    func testAttachRequestsNotificationAuthorizationOnceWhenDefaultEnabledAndNotDetermined() async throws {
        let sink = R1NotificationSink(state: .notDetermined)
        let app = makeModel(notificationsEnabled: true, sink: sink)
        await app.login(username: "1", password: "")
        try await waitFor { sink.authorizationRequests == 1 }
        XCTAssertEqual(sink.state, .authorized, "请求一次后系统状态变为已允许，后续不再请求")
        XCTAssertEqual(app.settings.notificationsEnabled, true)

        // 退登再登录：系统已是已允许 → 不再请求（幂等、不弹已决过的）。
        await app.logout()
        await app.login(username: "1", password: "")
        try await Task.sleep(for: .milliseconds(80))
        XCTAssertEqual(sink.authorizationRequests, 1, "已授权后重新 attach 不得重复请求")
        await app.logout()
    }

    func testAttachSkipsNotificationAuthorizationWhenAlreadyDeniedAuthorizedOrDisabled() async throws {
        // 已拒绝：不重复弹窗。
        let deniedSink = R1NotificationSink(state: .denied)
        let deniedApp = makeModel(notificationsEnabled: true, sink: deniedSink)
        await deniedApp.login(username: "1", password: "")
        try await waitFor { deniedApp.store?.isScopeConfirmed == true }
        XCTAssertEqual(deniedSink.authorizationRequests, 0)

        // 已允许：不重复请求。
        let allowedSink = R1NotificationSink(state: .authorized)
        let allowedApp = makeModel(notificationsEnabled: true, sink: allowedSink)
        await allowedApp.login(username: "1", password: "")
        try await waitFor { allowedApp.store?.isScopeConfirmed == true }
        XCTAssertEqual(allowedSink.authorizationRequests, 0)

        // 非 App 宿主（unknown，xctest 进程）：不触碰系统 API。
        let unknownSink = R1NotificationSink(state: .unknown)
        let unknownApp = makeModel(notificationsEnabled: true, sink: unknownSink)
        await unknownApp.login(username: "1", password: "")
        try await waitFor { unknownApp.store?.isScopeConfirmed == true }
        XCTAssertEqual(unknownSink.authorizationRequests, 0)

        // 用户关闭了通知开关：登录不请求授权。
        let disabledSink = R1NotificationSink(state: .notDetermined)
        let disabledApp = makeModel(notificationsEnabled: false, sink: disabledSink)
        await disabledApp.login(username: "1", password: "")
        try await waitFor { disabledApp.store?.isScopeConfirmed == true }
        XCTAssertEqual(disabledSink.authorizationRequests, 0)

        await deniedApp.logout()
        await allowedApp.logout()
        await unknownApp.logout()
        await disabledApp.logout()
    }

    func testExplicitEnableInSettingsStillRequestsAuthorizationOnce() async throws {
        let sink = R1NotificationSink(state: .notDetermined)
        let app = makeModel(notificationsEnabled: false, sink: sink)
        await app.login(username: "1", password: "")
        try await waitFor { app.store?.isScopeConfirmed == true }
        XCTAssertEqual(sink.authorizationRequests, 0)
        app.settings.notificationsEnabled = true
        app.notificationsSettingChanged(true)
        try await waitFor { sink.authorizationRequests == 1 }
        await app.logout()
    }

    // MARK: - P2-4：⌘, 持久打开设置请求（MAC-R1-002）

    func testPendingOpenSettingsRequestIsConsumedExactlyOnce() {
        let app = makeModel(notificationsEnabled: false)
        XCTAssertNil(app.pendingOpenSettings)
        XCTAssertFalse(app.consumeOpenSettingsRequest(), "无请求时消费返回 false")

        app.requestOpenSettings()
        let first = app.pendingOpenSettings
        XCTAssertNotNil(first)
        XCTAssertTrue(app.consumeOpenSettingsRequest(), "首次消费成功")
        XCTAssertNil(app.pendingOpenSettings, "消费后立即清零")
        XCTAssertFalse(app.consumeOpenSettingsRequest(), "同一请求只能消费一次")

        // 再次请求生成新的令牌（不同窗口/通知不会误判为同一次）。
        app.requestOpenSettings()
        let second = app.pendingOpenSettings
        XCTAssertNotNil(second)
        XCTAssertNotEqual(first, second)
        app.requestOpenSettings()
        XCTAssertNotEqual(second, app.pendingOpenSettings, "重复请求刷新令牌，仍只消费一次")
        XCTAssertTrue(app.consumeOpenSettingsRequest())
        XCTAssertFalse(app.consumeOpenSettingsRequest())
    }
}

/// 不落盘的草稿存储（测试隔离，不触碰 Keychain / 应用支持目录）。
private final class EmptyR1DraftStorage: DraftStorage {
    func read(for account: AccountNamespace) throws -> Data? { nil }
    func write(_ data: Data, for account: AccountNamespace) throws {}
}
