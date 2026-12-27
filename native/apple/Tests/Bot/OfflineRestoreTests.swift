import CryptoKit
import Foundation
import XCTest
import FachuanKit

/// MAC-R1 P1-2 回归：冷启动断网不再把已登录用户停在登录页。
///
/// 三态：
/// - `.offline(cachedUser)`：保留 token/缓存身份 → `AppModel` 用缓存身份完成 attach，
///   进入离线只读壳（`isOfflineReadOnly == true`、`offlineRestoreNotice != nil`），
///   `CopilotStore` 从本地加密缓存回填会话（`isShowingCachedSessions`）；
/// - `.unauthenticated`（401/refresh 被拒）：清凭证、回登录页并提示「登录已过期」；
/// - `.authenticated`（在线成功）：正常 attach。
/// 另覆盖：离线且无缓存身份、网络恢复后退出只读壳并刷新、恢复时 401 回登录、离线 attach 不触发 refresh。
@MainActor
final class OfflineRestoreTests: XCTestCase {
    // MARK: - Fixtures

    /// 可编程的 Auth 替身：`outcome` 由测试控制；记录 `refreshTokens` / `storedTokens` 调用。
    private actor OfflineAuth: AppAuthentication {
        enum Mode: Sendable {
            case offline(LawyerUser?)
            case unauthenticated
            case accessVerificationRequired
            case authenticated(LawyerUser)
        }

        private var pair: TokenPair?
        private var handler: (@Sendable (TokenPair?) -> Void)?
        private var mode: Mode
        private var cachedUser: LawyerUser?
        private var _refreshCalls = 0
        private var _storedTokenCalls = 0
        private var _restoreOutcomeCalls = 0
        private var _legacyRestoreCalls = 0

        init(pair: TokenPair?, cachedUser: LawyerUser?, mode: Mode) {
            self.pair = pair
            self.cachedUser = cachedUser
            self.mode = mode
        }

        var refreshCalls: Int { _refreshCalls }
        var storedTokenCalls: Int { _storedTokenCalls }
        var restoreOutcomeCalls: Int { _restoreOutcomeCalls }
        var legacyRestoreCalls: Int { _legacyRestoreCalls }

        func setMode(_ mode: Mode) { self.mode = mode }

        func setTokenChangeHandler(_ handler: (@Sendable (TokenPair?) -> Void)?) { self.handler = handler }
        func accessToken() -> String? { pair?.access }
        func refreshToken() -> String? { pair?.refresh }
        func save(tokens: TokenPair) { pair = tokens; handler?(pair) }
        func clear() { pair = nil; cachedUser = nil; handler?(nil) }
        func logout() { pair = nil; cachedUser = nil; handler?(nil) }
        func refreshTokens() throws -> TokenPair {
            _refreshCalls += 1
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
            _legacyRestoreCalls += 1
            if case .authenticated(let user) = mode { return user }
            return nil
        }
        func restoreSessionOutcome() async -> AuthRestoreOutcome {
            _restoreOutcomeCalls += 1
            switch mode {
            case .authenticated(let user): return .authenticated(user)
            case .offline(let user): return .offline(cachedUser: user)
            case .unauthenticated:
                // 与真实 AuthManager 同语义：401/refresh 被拒会清 token 与身份缓存。
                pair = nil
                cachedUser = nil
                return .unauthenticated
            case .accessVerificationRequired:
                return .accessVerificationRequired
            }
        }
        func loadCachedUser() async -> LawyerUser? { cachedUser }
        func saveCachedUser(_ user: LawyerUser) async { cachedUser = user }
        func storedTokens() async -> TokenPair? {
            _storedTokenCalls += 1
            return pair
        }
    }

    /// `offline.test` 传输：断网（URLError）或在线返回最小 JSON。
    private final class OfflineTransport: URLProtocol, @unchecked Sendable {
        final class State: @unchecked Sendable {
            private let lock = NSLock()
            private var offline = true
            func setOffline(_ value: Bool) { lock.withLock { offline = value } }
            var isOffline: Bool { lock.withLock { offline } }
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
            if Self.state.isOffline {
                client?.urlProtocol(self, didFailWithError: URLError(.notConnectedToInternet))
                return
            }
            let body: String
            if url.path.hasSuffix("/agent/sessions") {
                body = #"[{"session_id":"A","title":"甲（在线）","origin":"case","case_id":1,"scope_name":"采购","agent_kind":"pi","status":"active","llm_model":"","created_at":"","updated_at":""}]"#
            } else if url.path.hasSuffix("/agent/sessions/A/messages") {
                body = #"[{"message_id":1,"role":"user","content":"在线历史","tool_name":"","created_at":""}]"#
            } else if url.path.hasSuffix("/agent/backends") {
                body = #"[{"kind":"pi","label":"Pydantic AI","description":"默认","available":true,"reason":"","models":["kimi-2.6"],"default_model":"kimi-2.6","thinking_levels":["off","low","high"]}]"#
            } else if url.path.hasSuffix("/contracts/contracts") {
                body = #"{"items":[]}"#
            } else if url.path.hasSuffix("/cases/cases") {
                body = "[]"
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

    private final class EmptyDraftStorage: DraftStorage {
        func read(for account: AccountNamespace) throws -> Data? { nil }
        func write(_ data: Data, for account: AccountNamespace) throws {}
    }

    private let apiURL = URL(string: "https://offline.test/api/v1")!
    private let directory = URL.temporaryDirectory
        .appending(path: "offline-restore-\(UUID().uuidString)", directoryHint: .isDirectory)
    private let key = SymmetricKey(size: .bits256)

    private var account: AccountNamespace { AccountNamespace(apiURL: apiURL, userID: 7) }

    private func makeCache() -> EncryptedSQLiteCacheStore {
        let key = self.key
        return EncryptedSQLiteCacheStore(
            directory: directory.appending(path: "cache", directoryHint: .isDirectory),
            keyProvider: { _, _ in key }
        )
    }

    private func makeApp(auth: OfflineAuth, cache: EncryptedSQLiteCacheStore? = nil) -> AppModel {
        let defaults = UserDefaults(suiteName: "offline-restore-\(UUID().uuidString)")!
        defaults.set(false, forKey: "fachuan.notificationsEnabled")
        defaults.set(true, forKey: "fachuan.offlineCacheEnabled")
        let settings = SettingsStore(defaults: defaults, environment: [
            "FACHUAN_API_BASE_URL": apiURL.absoluteString,
            "FACHUAN_WEB_URL": "https://offline.test",
        ])
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [OfflineTransport.self]
        let cacheStore = cache ?? makeCache()
        let app = AppModel(
            settings: settings,
            session: URLSession(configuration: config),
            auth: auth,
            draftStorage: { EmptyDraftStorage() },
            cacheStore: cacheStore
        )
        app.offlineRecoveryPollInterval = .milliseconds(20)
        app.offlineRecoveryMaxPollInterval = .milliseconds(40)
        return app
    }

    private func waitFor(timeout: Duration = .seconds(5), _ condition: @MainActor () async -> Bool) async throws {
        let end = ContinuousClock.now + timeout
        while !(await condition()) {
            if ContinuousClock.now >= end { throw URLError(.timedOut) }
            try await Task.sleep(for: .milliseconds(5))
        }
    }

    private func seedCache(_ cache: EncryptedSQLiteCacheStore) async {
        let session = AgentSession(
            sessionId: "A", title: "甲", status: "active", llmModel: "", agentKind: "pi",
            origin: "case", caseId: 1, scopeName: "采购", createdAt: "", updatedAt: ""
        )
        let history = [
            AgentHistoryMessage(messageId: 11, role: "user", content: "离线缓存中的提问"),
            AgentHistoryMessage(messageId: 12, role: "assistant", content: "离线缓存中的回答"),
        ]
        await cache.saveSessions([session], for: account)
        await cache.saveHistory(history, sessionId: "A", for: account)
    }

    override func setUp() async throws {
        OfflineTransport.state.setOffline(true)
    }

    override func tearDown() async throws {
        OfflineTransport.state.setOffline(true)
    }

    // MARK: - 1. 离线冷启动有缓存身份 → 进入离线只读壳并回填缓存

    func testOfflineColdStartWithCachedIdentityEntersReadOnlyShellFromCache() async throws {
        let cache = makeCache()
        await seedCache(cache)
        let user = LawyerUser(id: 7, username: "lawyer", realName: "张律师", isActive: true)
        let auth = OfflineAuth(
            pair: TokenPair(access: "access-1", refresh: "refresh-1"),
            cachedUser: user,
            mode: .offline(user)
        )
        let app = makeApp(auth: auth, cache: cache)

        await app.restore()

        XCTAssertFalse(app.isRestoring)
        XCTAssertEqual(app.user, user, "离线冷启必须用缓存身份进入已登录壳，而不是停在登录页")
        XCTAssertNotNil(app.store, "离线只读壳必须有 store 才能展示缓存会话/历史")
        XCTAssertTrue(app.isOfflineReadOnly, "进入离线只读壳应置 isOfflineReadOnly")
        XCTAssertNotNil(app.offlineRestoreNotice, "离线只读应给出非阻断提示")
        XCTAssertNil(app.loginError, "离线不是登录失效，不得显示登录错误")
        XCTAssertEqual(app.tokens?.access, "access-1", "离线恢复保留 token")
        let refreshCalls = await auth.refreshCalls
        XCTAssertEqual(refreshCalls, 0, "离线只读 attach 不得触发 refresh（否则在离线时二次打点甚至清号）")

        let store = try XCTUnwrap(app.store)
        try await waitFor { !store.sessions.isEmpty }
        XCTAssertEqual(store.sessions.map(\.sessionId), ["A"], "离线只读壳应从加密缓存回填会话列表")
        XCTAssertTrue(store.isShowingCachedSessions, "缓存回填状态应置位，驱动只读横幅")

        try await waitFor { !store.messages.isEmpty }
        XCTAssertEqual(store.messages.map(\.content), ["离线缓存中的提问", "离线缓存中的回答"])
        XCTAssertTrue(store.isShowingCachedHistory, "离线 onboarding 选首会话后应从缓存回填历史")

        app.webLogout()
        await app.signingOut?.value
    }

    // MARK: - 2. 离线冷启动无缓存身份 → 不留登录壳，给离线提示，联网后自动恢复

    func testOfflineColdStartWithoutCachedIdentityStaysLoggedOutWithNoticeThenRecovers() async throws {
        let auth = OfflineAuth(
            pair: TokenPair(access: "access-1", refresh: "refresh-1"),
            cachedUser: nil,
            mode: .offline(nil)
        )
        let app = makeApp(auth: auth)

        await app.restore()
        XCTAssertFalse(app.isRestoring)
        XCTAssertNil(app.user, "没有缓存身份时无法装配只读壳，不得伪造身份")
        XCTAssertNil(app.store)
        XCTAssertFalse(app.isOfflineReadOnly)
        XCTAssertNotNil(app.offlineRestoreNotice, "应告知当前离线、联网后自动重试")
        XCTAssertNil(app.loginError)

        // 联网：auth 恢复在线身份 → 自动重试完成 attach。
        OfflineTransport.state.setOffline(false)
        let online = LawyerUser(id: 7, username: "lawyer", realName: "张律师", isActive: true)
        await auth.setMode(.authenticated(online))
        try await waitFor { app.user == online && app.store != nil }
        XCTAssertFalse(app.isOfflineReadOnly)
        XCTAssertNil(app.offlineRestoreNotice, "恢复在线后离线提示必须清零")
        XCTAssertNil(app.loginError)
        app.webLogout()
        await app.signingOut?.value
    }

    // MARK: - 3. 401 / refresh 被拒 → 回登录态并提示

    func testUnauthenticatedRestoreReturnsToLoginWithExpiredNotice() async throws {
        let cache = makeCache()
        await seedCache(cache)
        let auth = OfflineAuth(
            pair: TokenPair(access: "access-1", refresh: "refresh-1"),
            cachedUser: LawyerUser(id: 7, username: "lawyer", isActive: true),
            mode: .unauthenticated
        )
        let app = makeApp(auth: auth, cache: cache)

        await app.restore()
        XCTAssertFalse(app.isRestoring)
        XCTAssertNil(app.user, "401/refresh 被拒才是真正的登录失效")
        XCTAssertNil(app.store)
        XCTAssertFalse(app.isOfflineReadOnly)
        XCTAssertNil(app.offlineRestoreNotice)
        XCTAssertEqual(app.loginError, "登录已过期，请重新登录。")
        app.webLogout()
        await app.signingOut?.value
    }

    // MARK: - 3b. Cloudflare Access 挑战 → 引导验证且不清凭证

    func testAccessVerificationChallengeKeepsTokensAndGuidesWebVerification() async throws {
        let user = LawyerUser(id: 7, username: "lawyer", isActive: true)
        let auth = OfflineAuth(
            pair: TokenPair(access: "access-1", refresh: "refresh-1"),
            cachedUser: user,
            mode: .accessVerificationRequired
        )
        let app = makeApp(auth: auth)

        await app.restore()
        XCTAssertFalse(app.isRestoring)
        XCTAssertNil(app.user, "访问验证挑战不是已确认身份，不进入壳")
        XCTAssertTrue(app.needsAccessVerification, "应引导用户在 Web 完成 Cloudflare 访问验证")
        XCTAssertNil(app.loginError, "访问验证挑战不得误报「登录已过期」")
        let stored = await auth.storedTokens()
        XCTAssertEqual(stored?.access, "access-1", "访问验证挑战保留 token")
        app.webLogout()
        await app.signingOut?.value
    }

    // MARK: - 4. 网络恢复后退出离线只读壳、刷新身份与会话，且不重建 store

    func testNetworkRecoveryExitsOfflineReadOnlyShellAndRefreshesSilently() async throws {
        let cache = makeCache()
        await seedCache(cache)
        let user = LawyerUser(id: 7, username: "lawyer", realName: "张律师", isActive: true)
        let auth = OfflineAuth(
            pair: TokenPair(access: "access-1", refresh: "refresh-1"),
            cachedUser: user,
            mode: .offline(user)
        )
        let app = makeApp(auth: auth, cache: cache)
        await app.restore()
        let store = try XCTUnwrap(app.store)
        XCTAssertTrue(app.isOfflineReadOnly)
        try await waitFor { store.isShowingCachedSessions }

        // 网络恢复：接口在线 + auth 返回在线确认的更新身份。
        OfflineTransport.state.setOffline(false)
        let refreshedUser = LawyerUser(id: 7, username: "lawyer", realName: "张律师（已更新）", isActive: true)
        await auth.setMode(.authenticated(refreshedUser))

        try await waitFor { !app.isOfflineReadOnly && app.offlineRestoreNotice == nil }
        XCTAssertEqual(app.user, refreshedUser, "恢复在线后应换成 /organization/me 的权威身份")
        XCTAssertTrue(app.store === store, "在线恢复只更新状态，不重建 store（保留当前会话/选择）")
        try await waitFor { store.sessions.first?.title == "甲（在线）" }
        XCTAssertFalse(store.isShowingCachedSessions, "在线刷新成功后应退出缓存展示态")
        app.webLogout()
        await app.signingOut?.value
    }

    // MARK: - 5. 离线壳中恢复时 401 → 回登录态

    func testRecoveryUnauthorizedDropsOfflineShellBackToLogin() async throws {
        let user = LawyerUser(id: 7, username: "lawyer", isActive: true)
        let auth = OfflineAuth(
            pair: TokenPair(access: "access-1", refresh: "refresh-1"),
            cachedUser: user,
            mode: .offline(user)
        )
        let app = makeApp(auth: auth)
        await app.restore()
        XCTAssertTrue(app.isOfflineReadOnly)
        XCTAssertNotNil(app.store)

        OfflineTransport.state.setOffline(false)
        await auth.setMode(.unauthenticated)
        try await waitFor { app.user == nil && app.store == nil }
        XCTAssertFalse(app.isOfflineReadOnly)
        XCTAssertNil(app.offlineRestoreNotice)
        XCTAssertEqual(app.loginError, "登录已过期，请重新登录。")
        app.webLogout()
        await app.signingOut?.value
    }

    // MARK: - 6. 退出登录清离线状态并取消恢复任务

    func testLogoutFromOfflineShellClearsStateAndCancelsRecovery() async throws {
        let user = LawyerUser(id: 7, username: "lawyer", isActive: true)
        let auth = OfflineAuth(
            pair: TokenPair(access: "access-1", refresh: "refresh-1"),
            cachedUser: user,
            mode: .offline(user)
        )
        let app = makeApp(auth: auth)
        await app.restore()
        XCTAssertNotNil(app.offlineRestoreTask)

        await app.logout()
        XCTAssertNil(app.user)
        XCTAssertNil(app.store)
        XCTAssertFalse(app.isOfflineReadOnly)
        XCTAssertNil(app.offlineRestoreNotice)
        XCTAssertNil(app.offlineRestoreTask, "退出登录必须取消离线恢复任务")
        let cached = await auth.loadCachedUser()
        XCTAssertNil(cached, "退出登录清理缓存身份（由 AuthManager.logout 负责，替身同步语义）")
    }
}
