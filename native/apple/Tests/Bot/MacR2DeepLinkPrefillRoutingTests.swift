import CryptoKit
import Foundation
import XCTest
import FachuanKit

/// NOW-5：`fachuan://new-chat?q=` 壳层路由：预填草稿、不自动发送、未登录入队、登出清队列。
/// 使用与 `BotAssemblyTests` 同型的隔离替身（虚构数据，不触网/不碰钥匙串）。
@MainActor
final class MacR2DeepLinkPrefillRoutingTests: XCTestCase {
    private actor R2Auth: AppAuthentication {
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

    /// 只读 GET 桩：记录请求路径；任何写请求立刻 XCTFail（证明预填深链未自动发送）。
    private final class R2Transport: URLProtocol, @unchecked Sendable {
        final class State: @unchecked Sendable {
            private let lock = NSLock()
            private var _requests: [String] = []
            func reset() { lock.withLock { _requests = [] } }
            func record(_ value: String) { lock.withLock { _requests.append(value) } }
            var requests: [String] { lock.withLock { _requests } }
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
            Self.state.record("\(request.httpMethod ?? "GET") \(url.path)")
            if request.httpMethod != "GET" {
                XCTFail("预填深链不得自动发送：\(request.httpMethod ?? "") \(url.path)")
            }
            let body: String
            switch url.path {
            case "/api/v1/agent/sessions":
                body = #"[{"session_id":"A","title":"虚构会话","origin":"chat","agent_kind":"pi","status":"active","llm_model":"","created_at":"","updated_at":""}]"#
            case "/api/v1/contracts/contracts":
                body = #"{"items":[]}"#
            case "/api/v1/cases/cases":
                body = "[]"
            default:
                body = "[]"
            }
            let response = HTTPURLResponse(url: url, statusCode: 200, httpVersion: nil, headerFields: ["Content-Type": "application/json"])!
            client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: Data(body.utf8))
            client?.urlProtocolDidFinishLoading(self)
        }
    }

    private func makeModel() -> AppModel {
        R2Transport.state.reset()
        let suite = "macr2-prefill-\(UUID().uuidString)"
        let defaults = UserDefaults(suiteName: suite)!
        defaults.set(false, forKey: "fachuan.notificationsEnabled")
        let settings = SettingsStore(defaults: defaults, environment: [
            "FACHUAN_API_BASE_URL": "https://h1.test/api/v1",
            "FACHUAN_WEB_URL": "https://h1.test",
        ])
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [R2Transport.self]
        let directory = URL.temporaryDirectory
            .appending(path: "macr2-prefill-\(UUID().uuidString)", directoryHint: .isDirectory)
        let key = SymmetricKey(size: .bits256)
        return AppModel(
            settings: settings,
            session: URLSession(configuration: config),
            auth: R2Auth(),
            draftStorage: { R2EmptyDraftStorage() },
            cacheStore: EncryptedSQLiteCacheStore(
                directory: directory.appending(path: "cache", directoryHint: .isDirectory),
                keyProvider: { _, _ in key }
            )
        )
    }

    private func waitFor(timeout: Duration = .seconds(3), _ condition: @MainActor () async -> Bool) async throws {
        let end = ContinuousClock.now + timeout
        while !(await condition()) {
            if ContinuousClock.now >= end { throw URLError(.timedOut) }
            try await Task.sleep(for: .milliseconds(5))
        }
    }

    private func login(_ app: AppModel) async throws -> CopilotStore {
        await app.login(username: "1", password: "")
        let store = try XCTUnwrap(app.store)
        try await waitFor { store.isScopeConfirmed }
        return store
    }

    func testPrefillDeepLinkSetsDraftWithoutSendingAndSwitchesToBot() async throws {
        let app = makeModel()
        let store = try await login(app)
        let requestsBefore = R2Transport.state.requests
        let sessionsBefore = store.messages.count

        app.handleOpenURL(try XCTUnwrap(URL(string: "fachuan://new-chat?q=%E5%AE%A1%E6%9F%A5%E5%90%88%E5%90%8C")))
        XCTAssertEqual(app.requestedTab?.isBot, true, "深链应切回 Bot 标签")
        XCTAssertEqual(store.draft.text, "审查合同", "q 解码为纯文本预填草稿")
        XCTAssertFalse(store.isStreaming)
        XCTAssertFalse(store.isSubmitting)
        XCTAssertEqual(store.messages.count, sessionsBefore)
        XCTAssertEqual(R2Transport.state.requests, requestsBefore, "预填深链不得触发任何写请求")
        await app.logout()
    }

    func testEmptyPrefillSameAsNewChatAndOverlongIsIgnored() async throws {
        let app = makeModel()
        let store = try await login(app)

        app.handleOpenURL(try XCTUnwrap(URL(string: "fachuan://new-chat?q=")))
        XCTAssertEqual(app.requestedTab?.isBot, true)
        XCTAssertTrue(store.draft.isEmpty, "空 q 等同普通 new-chat，不写空稿")

        store.setDraftText("已有一半的草稿", for: store.draftOwner)
        let over = String(repeating: "a", count: FachuanDeepLink.maxPrefillLength + 1)
        app.handleOpenURL(try XCTUnwrap(URL(string: "fachuan://new-chat?q=\(over)")))
        XCTAssertEqual(store.draft.text, "已有一半的草稿", "超长深链被整条拒绝，不影响现有草稿")

        app.handleOpenURL(try XCTUnwrap(URL(string: "fachuan://new-chat?a=1")))
        XCTAssertEqual(store.draft.text, "已有一半的草稿", "非法参数深链被拒绝")
        await app.logout()
    }

    func testPrefillBeforeLoginQueuesUntilAttachAndLogoutClearsQueue() async throws {
        let app = makeModel()
        app.handleOpenURL(try XCTUnwrap(URL(string: "fachuan://new-chat?q=hello%20world")))
        XCTAssertNil(app.store)
        let store = try await login(app)
        XCTAssertEqual(store.draft.text, "hello world", "未登录入队，attach 后补预填")
        XCTAssertFalse(store.isStreaming)
        XCTAssertTrue(R2Transport.state.requests.allSatisfy { $0.hasPrefix("GET ") }, "全程无写请求")

        await app.logout()
        XCTAssertTrue(app.pendingOpenEvents.isEmpty, "显式登出清空待处理队列")
    }
}

private final class R2EmptyDraftStorage: DraftStorage {
    func read(for account: AccountNamespace) throws -> Data? { nil }
    func write(_ data: Data, for account: AccountNamespace) throws {}
}
