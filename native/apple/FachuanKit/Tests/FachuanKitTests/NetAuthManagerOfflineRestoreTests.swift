import XCTest
@testable import FachuanKit

/// MAC-R1 P1-2：冷启动断网时 restoreSession 不再把已登录用户误判为未登录。
/// 三态：401/refresh 被拒 → `.unauthenticated` 且清凭证/身份；传输/超时/5xx → `.offline(cachedUser)`
/// 保留 token 与身份缓存；在线成功 → `.authenticated(user)` 并刷新身份缓存。
final class NetAuthManagerOfflineRestoreTests: XCTestCase {
    private let baseURL = URL(string: "https://offline-restore.test/api/v1")!
    private let expiredAccess = "e30.eyJleHAiOjF9.sig"

    override func tearDown() {
        NetMockURLProtocol.reset()
        super.tearDown()
    }

    private func makeStores() -> (tokens: KeychainStore, identity: KeychainStore) {
        let service = "top.xlaw.fachuan.tests.offline.\(UUID().uuidString)"
        return (
            KeychainStore(service: service, account: "tokens"),
            KeychainStore(service: service, account: "identity:test")
        )
    }

    private func makeManager(
        tokens: KeychainStore,
        identity: KeychainStore,
        baseURL: URL? = nil
    ) -> AuthManager {
        AuthManager(
            store: tokens,
            baseURL: baseURL ?? self.baseURL,
            session: NetMockURLProtocol.makeSession(),
            identityStore: identity
        )
    }

    private func cachedUser(id: Int = 7, username: String = "offline-lawyer") -> LawyerUser {
        LawyerUser(id: id, username: username, realName: "离线律师", isActive: true)
    }

    // MARK: - 传输失败 / 超时 → 离线（保留 token 与身份）

    func testOfflineMeFailureReturnsCachedUserAndKeepsTokens() async throws {
        let stores = makeStores()
        let manager = makeManager(tokens: stores.tokens, identity: stores.identity)
        let user = cachedUser()
        await manager.save(tokens: TokenPair(access: "access-1", refresh: "refresh-1"))
        await manager.saveCachedUser(user)

        NetMockURLProtocol.install { request in
            XCTAssertEqual(request.url?.path, "/api/v1/organization/me")
            return .init(error: URLError(.notConnectedToInternet))
        }

        let outcome = await manager.restoreSessionOutcome()
        XCTAssertEqual(outcome, .offline(cachedUser: user), "断网不得误报未登录，应返回缓存身份进入离线只读")
        let stored = await manager.storedTokens()
        XCTAssertEqual(stored, TokenPair(access: "access-1", refresh: "refresh-1"), "离线恢复必须保留 token")
        let cached = await manager.loadCachedUser()
        XCTAssertEqual(cached, user, "离线恢复不得清身份缓存")
        let legacy = await manager.restoreSession()
        XCTAssertNil(legacy, "兼容旧接口：离线时不应把缓存身份伪装成在线确认")
    }

    func testServerTimeoutAndUnavailable5xxAreAlsoOffline() async throws {
        let stores = makeStores()
        let manager = makeManager(tokens: stores.tokens, identity: stores.identity)
        let user = cachedUser()
        await manager.save(tokens: TokenPair(access: "access-1", refresh: "refresh-1"))
        await manager.saveCachedUser(user)

        // 超时：接口在线但服务器不响应 → 仍可离线只读。
        NetMockURLProtocol.install { _ in .init(error: URLError(.timedOut)) }
        let timeoutOutcome = await manager.restoreSessionOutcome()
        XCTAssertEqual(timeoutOutcome, .offline(cachedUser: user))

        // 5xx：服务器暂时不可达，不是登录失效 → 不清 token。
        NetMockURLProtocol.install { _ in .json(#"{"detail":"upstream down"}"#, status: 503) }
        let unavailableOutcome = await manager.restoreSessionOutcome()
        XCTAssertEqual(unavailableOutcome, .offline(cachedUser: user))
        let stored = await manager.storedTokens()
        XCTAssertEqual(stored, TokenPair(access: "access-1", refresh: "refresh-1"))
    }

    func testExpiredAccessRefreshTimeoutFallsBackToOfflineAndKeepsTokens() async throws {
        let stores = makeStores()
        let manager = makeManager(tokens: stores.tokens, identity: stores.identity)
        let user = cachedUser()
        await manager.save(tokens: TokenPair(access: expiredAccess, refresh: "refresh-1"))
        await manager.saveCachedUser(user)

        NetMockURLProtocol.install { request in
            XCTAssertEqual(request.url?.path, "/api/v1/token/refresh")
            return .init(error: URLError(.timedOut))
        }

        let outcome = await manager.restoreSessionOutcome()
        XCTAssertEqual(outcome, .offline(cachedUser: user), "access 过期且刷新网络超时仍应进入离线只读")
        let stored = await manager.storedTokens()
        XCTAssertEqual(stored?.refresh, "refresh-1", "刷新超时不得清 token")
        let cached = await manager.loadCachedUser()
        XCTAssertEqual(cached, user, "刷新超时不得清身份缓存")
    }

    func testOfflineWithoutCachedIdentityReturnsOfflineNilButKeepsTokens() async throws {
        let stores = makeStores()
        let manager = makeManager(tokens: stores.tokens, identity: stores.identity)
        await manager.save(tokens: TokenPair(access: "access-1", refresh: "refresh-1"))

        NetMockURLProtocol.install { _ in .init(error: URLError(.notConnectedToInternet)) }
        let outcome = await manager.restoreSessionOutcome()
        XCTAssertEqual(outcome, .offline(cachedUser: nil))
        let stored = await manager.storedTokens()
        XCTAssertEqual(stored?.access, "access-1", "没有缓存身份也不得把离线当登录失效清 token")
    }

    // MARK: - 401 / refresh 被拒 → 未登录（清 token 与身份缓存）

    func testMeUnauthorizedAndRefreshRejectedClearsTokensAndCachedIdentity() async throws {
        let stores = makeStores()
        let manager = makeManager(tokens: stores.tokens, identity: stores.identity)
        await manager.save(tokens: TokenPair(access: "access-1", refresh: "refresh-1"))
        await manager.saveCachedUser(cachedUser())

        NetMockURLProtocol.install { request in
            if request.url?.path == "/api/v1/organization/me" {
                return .json(#"{"detail":"expired"}"#, status: 401)
            }
            return .json(#"{"detail":"token blacklisted"}"#, status: 401)
        }

        let outcome = await manager.restoreSessionOutcome()
        XCTAssertEqual(outcome, .unauthenticated, "refresh 被服务端拒绝才是真正的登录失效")
        let stored = await manager.storedTokens()
        XCTAssertNil(stored, "401 被拒必须清 token")
        let cached = await manager.loadCachedUser()
        XCTAssertNil(cached, "401 被拒必须清身份缓存，不能离线复活旧账号")
    }

    func testExpiredAccessRefresh401IsUnauthenticatedAndClears() async throws {
        let stores = makeStores()
        let manager = makeManager(tokens: stores.tokens, identity: stores.identity)
        await manager.save(tokens: TokenPair(access: expiredAccess, refresh: "refresh-1"))
        await manager.saveCachedUser(cachedUser())

        NetMockURLProtocol.install { _ in .json(#"{"detail":"bad refresh"}"#, status: 401) }
        let outcome = await manager.restoreSessionOutcome()
        XCTAssertEqual(outcome, .unauthenticated)
        let stored = await manager.storedTokens()
        XCTAssertNil(stored)
        let cached = await manager.loadCachedUser()
        XCTAssertNil(cached)
    }

    func testAccessVerificationRequiredIsNotTreatedAsOffline() async throws {
        let stores = makeStores()
        let manager = makeManager(tokens: stores.tokens, identity: stores.identity)
        await manager.save(tokens: TokenPair(access: "access-1", refresh: "refresh-1"))
        await manager.saveCachedUser(cachedUser())

        NetMockURLProtocol.install { _ in
            .init(
                statusCode: 302,
                headers: ["Location": "https://team.cloudflareaccess.com/cdn-cgi/access/login/offline-restore.test?state=x"]
            )
        }
        let outcome = await manager.restoreSessionOutcome()
        XCTAssertEqual(outcome, .accessVerificationRequired, "Cloudflare 访问验证要求应单列，不进入离线只读壳也不清凭证")
        let stored = await manager.storedTokens()
        XCTAssertEqual(stored?.access, "access-1", "访问验证要求保留 token（用户可在 Web 完成验证后恢复）")
        let cached = await manager.loadCachedUser()
        XCTAssertEqual(cached?.id, 7, "访问验证要求不清身份缓存")
    }

    // MARK: - 在线成功刷新身份缓存

    func testOnlineRestoreCachesIdentityAndInvalidIdentityNeverCaches() async throws {
        let stores = makeStores()
        let manager = makeManager(tokens: stores.tokens, identity: stores.identity)
        await manager.save(tokens: TokenPair(access: "access-1", refresh: "refresh-1"))

        NetMockURLProtocol.install { _ in
            .json(#"{"id":9,"username":"online-lawyer","real_name":"在线律师","is_active":true}"#)
        }
        let outcome = await manager.restoreSessionOutcome()
        guard case .authenticated(let user) = outcome else {
            XCTFail("在线 /me 成功应返回 .authenticated，实际 \(outcome)")
            return
        }
        XCTAssertEqual(user.id, 9)
        let cached = await manager.loadCachedUser()
        XCTAssertEqual(cached, user, "在线确认身份后应写入离线身份缓存")

        // 临时身份（无 id）或停用账号不得覆盖/残留缓存：保存会清旧缓存。
        await manager.saveCachedUser(LawyerUser(username: "temp-only"))
        let clearedByTemporary = await manager.loadCachedUser()
        XCTAssertNil(clearedByTemporary, "id 缺失的临时身份不能进入离线缓存，且应清掉旧缓存")
    }

    // MARK: - 按部署隔离 / logout 清除

    func testCachedIdentityIsIsolatedPerDeploymentAndClearedOnLogout() async throws {
        let stores = makeStores()
        let first = makeManager(tokens: stores.tokens, identity: stores.identity)
        let otherDeployment = URL(string: "https://staging.offline-restore.test/api/v1")!
        let second = makeManager(
            tokens: KeychainStore(service: stores.tokens.service, account: "tokens:other"),
            identity: KeychainStore(service: stores.tokens.service, account: "identity:other"),
            baseURL: otherDeployment
        )

        let user = cachedUser()
        await first.saveCachedUser(user)
        let firstCached = await first.loadCachedUser()
        XCTAssertEqual(firstCached, user)
        let secondCached = await second.loadCachedUser()
        XCTAssertNil(secondCached, "身份缓存必须按部署/apiURL 隔离，不能把正式站身份带到其它部署")

        await first.logout()
        let afterLogout = await first.loadCachedUser()
        XCTAssertNil(afterLogout, "logout 必须清掉离线身份缓存")
    }

    func testDefaultIdentityStoreDerivesDistinctKeychainAccountPerDeployment() {
        let production = URL(string: "https://app.xlaw.top/api/v1")!
        let staging = URL(string: "https://staging.example.test/api/v1")!
        let invalid = URL(string: "ftp://bad.example.test/api/v1")!
        let prodAccount = DeploymentIdentity.cachedIdentityKeychainAccount(for: production)
        let stagingAccount = DeploymentIdentity.cachedIdentityKeychainAccount(for: staging)
        let invalidAccount = DeploymentIdentity.cachedIdentityKeychainAccount(for: invalid)
        XCTAssertEqual(prodAccount, "identity")
        XCTAssertEqual(stagingAccount, "identity:https://staging.example.test/api/v1")
        XCTAssertTrue(invalidAccount.hasPrefix("identity:invalid:"))
        XCTAssertNotEqual(prodAccount, stagingAccount)
        XCTAssertNotEqual(prodAccount, KeychainStore.defaultAccount)
        XCTAssertNotEqual(prodAccount, "tokens:https://staging.example.test/api/v1")
    }

    // MARK: - accessToken 离线不误清凭证

    func testAccessTokenPreservesTokensWhenExpiredRefreshFailsOffline() async throws {
        let stores = makeStores()
        let manager = makeManager(tokens: stores.tokens, identity: stores.identity)
        await manager.save(tokens: TokenPair(access: expiredAccess, refresh: "refresh-1"))

        NetMockURLProtocol.install { _ in .init(error: URLError(.notConnectedToInternet)) }
        let token = await manager.accessToken()
        XCTAssertEqual(token, expiredAccess, "离线刷新失败应把可能过期的 access 交回上层由传输失败分类，而不是返回 nil")
        let stored = await manager.storedTokens()
        XCTAssertEqual(stored?.refresh, "refresh-1", "离线刷新失败不得清 token（否则会把已登录用户误判未登录）")
    }

    func testAccessTokenDoesNotMaskRefresh401() async throws {
        let stores = makeStores()
        let manager = makeManager(tokens: stores.tokens, identity: stores.identity)
        await manager.save(tokens: TokenPair(access: expiredAccess, refresh: "refresh-1"))

        NetMockURLProtocol.install { _ in .json(#"{"detail":"blacklisted"}"#, status: 401) }
        let token = await manager.accessToken()
        XCTAssertNil(token, "refresh 401 被拒时 accessToken 仍应返回 nil")
        let stored = await manager.storedTokens()
        XCTAssertNil(stored)
    }
}
