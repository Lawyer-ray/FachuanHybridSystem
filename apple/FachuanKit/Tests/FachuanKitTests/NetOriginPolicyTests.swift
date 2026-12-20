import XCTest
@testable import FachuanKit

/// OriginPolicy（Web 桥白名单）与 AuthManager 竞态/401 回归测试。
final class NetOriginPolicyTests: XCTestCase {
    override func tearDown() {
        NetMockURLProtocol.reset()
        super.tearDown()
    }

    // MARK: - OriginPolicy

    func testDefaultPortIsNormalizedSoSecurityOriginMatches() {
        // 生产入口 https://app.xlaw.top（URL.port == nil）vs WKSecurityOrigin（port = 443 或 0）
        let web = URL(string: "https://app.xlaw.top")!
        let allowed = OriginPolicy.allowedOrigins(for: web)
        XCTAssertTrue(allowed.contains("https://app.xlaw.top"))
        XCTAssertTrue(OriginPolicy.isAllowed(URL(string: "https://app.xlaw.top/")!, allowed: allowed))
        XCTAssertTrue(OriginPolicy.isAllowed(URL(string: "https://app.xlaw.top:443/x")!, allowed: allowed))
        XCTAssertTrue(OriginPolicy.key(scheme: "https", host: "app.xlaw.top", port: 443)
            == OriginPolicy.key(scheme: "https", host: "app.xlaw.top", port: nil))
        XCTAssertTrue(OriginPolicy.key(scheme: "https", host: "app.xlaw.top", port: 0)
            == OriginPolicy.key(scheme: "https", host: "app.xlaw.top", port: nil))
        XCTAssertTrue(OriginPolicy.key(scheme: "http", host: "example.test", port: 80)
            == OriginPolicy.key(scheme: "http", host: "example.test", port: nil))
    }

    func testNonLoopbackEntryDoesNotAllowLocalhost() {
        let web = URL(string: "https://app.xlaw.top")!
        let allowed = OriginPolicy.allowedOrigins(for: web)
        XCTAssertFalse(allowed.contains("http://localhost:8002"))
        XCTAssertFalse(allowed.contains("http://127.0.0.1:8002"))
        XCTAssertFalse(OriginPolicy.isAllowed(URL(string: "http://127.0.0.1:8002/")!, allowed: allowed))
        XCTAssertFalse(OriginPolicy.isAllowed(URL(string: "https://evil.example/")!, allowed: allowed))
    }

    func testLoopbackEntryAllowsLoopbackAliasesOnSameSchemeAndPort() {
        let web = URL(string: "http://127.0.0.1:5090")!
        let allowed = OriginPolicy.allowedOrigins(for: web)
        XCTAssertTrue(OriginPolicy.isAllowed(URL(string: "http://localhost:5090/")!, allowed: allowed))
        XCTAssertTrue(OriginPolicy.isAllowed(URL(string: "http://127.0.0.1:5090/a")!, allowed: allowed))
        XCTAssertFalse(OriginPolicy.isAllowed(URL(string: "http://127.0.0.1:8002/")!, allowed: allowed))
        XCTAssertFalse(OriginPolicy.isAllowed(URL(string: "https://127.0.0.1:5090/")!, allowed: allowed))

        let httpsLoopback = URL(string: "https://localhost:8443")!
        let httpsAllowed = OriginPolicy.allowedOrigins(for: httpsLoopback)
        XCTAssertTrue(OriginPolicy.isAllowed(URL(string: "https://127.0.0.1:8443/")!, allowed: httpsAllowed))
    }

    func testAccessVerificationDoesNotExpandTrustedBridgeOrigins() throws {
        let site = try XCTUnwrap(URL(string: "https://example.test/api/v1"))
        let portal = try XCTUnwrap(URL(string: "https://team.cloudflareaccess.com/cdn-cgi/access/login/example.test?state=demo"))
        XCTAssertTrue(OriginPolicy.isAccessLogin(portal, for: site))
        XCTAssertFalse(OriginPolicy.isAllowed(portal, allowed: OriginPolicy.allowedOrigins(for: site)))
        for target in [
            "http://team.cloudflareaccess.com/cdn-cgi/access/login/example.test",
            "https://team.cloudflareaccess.com.example.test/cdn-cgi/access/login/example.test",
            "https://team.cloudflareaccess.com/cdn-cgi/access/login/other.test",
            "https://team.cloudflareaccess.com:8443/cdn-cgi/access/login/example.test",
        ] {
            XCTAssertFalse(OriginPolicy.isAccessLogin(try XCTUnwrap(URL(string: target)), for: site))
        }
    }

    func testAccessAuthorizationMustBeSecureAndScopedToTheAPIHost() throws {
        let site = try XCTUnwrap(URL(string: "https://example.test/api/v1"))
        func cookie(_ domain: String, _ name: String = "CF_Authorization", secure: Bool = true) throws -> HTTPCookie {
            var properties: [HTTPCookiePropertyKey: Any] = [
                .name: name, .value: "demo", .path: "/", .domain: domain
            ]
            if secure { properties[.secure] = "TRUE" }
            return try XCTUnwrap(HTTPCookie(properties: properties))
        }
        XCTAssertTrue(OriginPolicy.isSiteAccessCookie(try cookie("example.test"), for: site))
        XCTAssertFalse(OriginPolicy.isSiteAccessCookie(try cookie("team.cloudflareaccess.com"), for: site))
        XCTAssertFalse(OriginPolicy.isSiteAccessCookie(try cookie("example.test", "other"), for: site))
        XCTAssertFalse(OriginPolicy.isSiteAccessCookie(try cookie("example.test", secure: false), for: site))
    }

    func testNonHTTPSchemesAreNeverAllowed() {
        let web = URL(string: "https://app.xlaw.top")!
        let allowed = OriginPolicy.allowedOrigins(for: web)
        XCTAssertFalse(OriginPolicy.isAllowed(URL(string: "file:///etc/passwd")!, allowed: allowed))
        XCTAssertFalse(OriginPolicy.isAllowed(URL(string: "data:text/html,hi")!, allowed: allowed))
        XCTAssertNil(OriginPolicy.key(scheme: "file", host: "x", port: nil))
    }

    // MARK: - AuthManager regressions

    private func makeManager(store: KeychainStore) -> AuthManager {
        AuthManager(
            store: store,
            baseURL: URL(string: "https://example.test/api/v1")!,
            session: NetMockURLProtocol.makeSession()
        )
    }

    private func testStore() -> KeychainStore {
        KeychainStore(service: "top.xlaw.fachuan.tests.\(UUID().uuidString)", account: "tokens")
    }

    func testInFlightRefreshIsDiscardedAfterLogout() async throws {
        let store = testStore()
        let manager = makeManager(store: store)
        NetMockURLProtocol.install { request in
            if request.url?.path == "/api/v1/token/refresh" {
                Thread.sleep(forTimeInterval: 0.15)
                return .json(#"{"access":"stale-access","refresh":"stale-refresh"}"#)
            }
            return .json("{}", status: 404)
        }

        await manager.save(tokens: TokenPair(access: "access-1", refresh: "refresh-1"))
        async let refresh = manager.refreshTokens()
        try await Task.sleep(nanoseconds: 30_000_000)
        await manager.logout()
        do {
            _ = try await refresh
            XCTFail("expected error after logout")
        } catch {
            // 预期：登出后旧刷新任务被取消（CancellationError）或判失效，结果不落盘
        }
        let stored = await manager.refreshToken()
        XCTAssertNil(stored, "logout 后在途刷新不得把旧 token 写回钥匙串")
    }

    func testTokenChangeHandlerReceivesSaveRefreshAndLogout() async throws {
        let store = testStore()
        let manager = makeManager(store: store)
        let recorder = TokenChangeRecorder()
        await manager.setTokenChangeHandler { pair in
            recorder.record(pair)
        }
        NetMockURLProtocol.install { _ in
            .json(#"{"access":"a2","refresh":"r2"}"#)
        }

        await manager.save(tokens: TokenPair(access: "a1", refresh: "r1"))
        _ = try await manager.refreshTokens()
        await manager.logout()

        let seen = recorder.values
        XCTAssertEqual(seen.count, 3)
        XCTAssertEqual(seen[0]?.access, "a1")
        XCTAssertEqual(seen[1]?.access, "a2")
        XCTAssertNil(seen[2])
    }

    func testRestoreSessionRefreshesOn401AndRetriesOnce() async throws {
        let store = testStore()
        let manager = makeManager(store: store)
        NetMockURLProtocol.install { request in
            switch request.url?.path ?? "" {
            case "/api/v1/organization/me":
                if request.value(forHTTPHeaderField: "Authorization") == "Bearer fresh" {
                    return .json(#"{"id":1,"username":"u"}"#)
                }
                return .json(#"{"detail":"expired"}"#, status: 401)
            case "/api/v1/token/refresh":
                return .json(#"{"access":"fresh","refresh":"fresh-refresh"}"#)
            default:
                return .json("{}", status: 404)
            }
        }

        await manager.save(tokens: TokenPair(access: "e30.eyJleHAiOjQxMDI0NDQ4MDB9.sig", refresh: "r1"))
        let user = await manager.restoreSession()
        XCTAssertEqual(user?.username, "u")
        let refresh = await manager.refreshToken()
        XCTAssertEqual(refresh, "fresh-refresh")
    }

    func testRestoreSessionClearsWhenRefreshFails() async throws {
        let store = testStore()
        let manager = makeManager(store: store)
        NetMockURLProtocol.install { request in
            if request.url?.path == "/api/v1/organization/me" {
                return .json(#"{"detail":"expired"}"#, status: 401)
            }
            return .json(#"{"detail":"bad"}"#, status: 401)
        }
        await manager.save(tokens: TokenPair(access: "e30.eyJleHAiOjQxMDI0NDQ4MDB9.sig", refresh: "r1"))
        let user = await manager.restoreSession()
        XCTAssertNil(user)
        // refresh 也 401 → 凭证清空
        let token = await manager.refreshToken()
        XCTAssertNil(token)
    }

    func testSSEReplayStill401ThrowsHTTP401() async throws {
        let store = NetMockTokenStore(access: "expired", refreshResult: .success(TokenPair(access: "still-bad", refresh: "r2")))
        NetMockURLProtocol.install { _ in
            .json(#"{"detail":"denied"}"#, status: 401)
        }
        let api = LiveCopilotAPI(
            baseURL: URL(string: "https://example.test/api/v1")!,
            tokenStore: store,
            session: NetMockURLProtocol.makeSession()
        )
        let stream = try await api.sendMessage(sessionId: "s-1", message: "hi", agents: [], idempotencyKey: "")
        do {
            for try await _ in stream {}
            XCTFail("expected http 401")
        } catch let error as FachuanAPIError {
            XCTAssertEqual(error, .http(status: 401, body: #"{"detail":"denied"}"#))
        }
        let refreshCount = await store.refreshCount
        XCTAssertEqual(refreshCount, 1)
    }
}

private final class TokenChangeRecorder: @unchecked Sendable {
    private let lock = NSLock()
    private var storage: [TokenPair?] = []

    func record(_ pair: TokenPair?) {
        lock.lock()
        defer { lock.unlock() }
        storage.append(pair)
    }

    var values: [TokenPair?] {
        lock.lock()
        defer { lock.unlock() }
        return storage
    }
}

/// KeychainStore 真机钥匙串 round-trip（macOS 上验证 save→新实例 load，防止回归到 memoryFallback 掩盖失败）。
final class KeychainStoreRoundTripTests: XCTestCase {
    func testSaveLoadUpdateDeleteRoundTrip() throws {
        let store = KeychainStore(service: "top.xlaw.fachuan.tests.\(UUID().uuidString)", account: "tokens")
        defer { store.clear() }
        XCTAssertNil(store.load())

        try store.save(TokenPair(access: "a1", refresh: "r1"))
        XCTAssertEqual(store.load(), TokenPair(access: "a1", refresh: "r1"))

        try store.save(TokenPair(access: "a2", refresh: "r2"))
        XCTAssertEqual(KeychainStore(service: store.service, account: store.account).load(), TokenPair(access: "a2", refresh: "r2"))

        store.clear()
        XCTAssertNil(store.load())
    }
}
