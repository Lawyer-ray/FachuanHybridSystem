import XCTest
@testable import FachuanKit

final class NetAuthManagerTests: XCTestCase {
    override func tearDown() {
        NetMockURLProtocol.reset()
        super.tearDown()
    }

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

    func testLoginExchangesCredentialsThenLoadsProfile() async throws {
        let manager = makeManager(store: testStore())
        let recorder = NetRequestRecorder()
        NetMockURLProtocol.install { request in
            recorder.record(request)
            switch request.url?.path {
            case "/api/v1/token/pair":
                return .json(#"{"username":"tester","access":"demo-access","refresh":"demo-refresh"}"#)
            case "/api/v1/organization/me":
                XCTAssertEqual(request.value(forHTTPHeaderField: "Authorization"), "Bearer demo-access")
                return .json(#"{"username":"tester","id":7,"real_name":"测试律师"}"#)
            default:
                return .json("{}", status: 404)
            }
        }
        let sample = UUID().uuidString
        let user = try await manager.login(username: "tester", password: sample)
        XCTAssertEqual(user.id, 7)
        XCTAssertEqual(user.realName, "测试律师")
        XCTAssertEqual(recorder.requests.map(\.method), ["POST", "GET"])
        let body = try XCTUnwrap(recorder.requests.first?.body)
        XCTAssertEqual(try JSONDecoder().decode([String: String].self, from: body),
                       ["username": "tester", "password": sample])
        await manager.clear()
    }

    func testRegisterPostsAnonymousPayloadAndDecodesEnvelope() async throws {
        let manager = makeManager(store: testStore())
        let recorder = NetRequestRecorder()
        NetMockURLProtocol.install { request in
            recorder.record(request)
            return .json(#"{"success":true,"user":null,"requires_approval":true,"setup_in_progress":false,"message":"注册成功，请等待管理员审批后登录"}"#)
        }
        let response = try await manager.register(
            username: "newlawyer",
            password: "sample-password", // pragma: allowlist secret
            realName: "新律师",
            phone: nil
        )
        XCTAssertTrue(response.success)
        XCTAssertTrue(response.requiresApproval)
        XCTAssertFalse(response.setupInProgress)
        XCTAssertEqual(response.message, "注册成功，请等待管理员审批后登录")

        let request = try XCTUnwrap(recorder.requests.first)
        XCTAssertEqual(request.method, "POST")
        XCTAssertEqual(request.url?.path, "/api/v1/organization/register")
        XCTAssertNil(request.headers["Authorization"], "注册是匿名接口，不得携带 Bearer")
        let body = try XCTUnwrap(request.body)
        let decoded = try JSONDecoder().decode([String: String].self, from: body)
        // 可选字段为 nil 时编码器省略键（后端按可空收）
        XCTAssertEqual(decoded, ["username": "newlawyer", "password": "sample-password", "real_name": "新律师"]) // pragma: allowlist secret
        // 注册本身不得写 Keychain
        let saved = await manager.refreshToken()
        XCTAssertNil(saved)
        await manager.clear()
    }

    func testRegisterBusinessFailureIsReturnedAndRateLimitThrowsHTTP() async throws {
        let manager = makeManager(store: testStore())
        NetMockURLProtocol.install { _ in
            .json(#"{"success":false,"user":null,"requires_approval":true,"setup_in_progress":false,"message":"用户名至少3个字符"}"#)
        }
        let rejected = try await manager.register(username: "ab", password: "sample-password") // pragma: allowlist secret
        XCTAssertFalse(rejected.success)
        XCTAssertEqual(rejected.message, "用户名至少3个字符")

        NetMockURLProtocol.install { _ in
            .json(#"{"message":"请求过于频繁,请 17 秒后重试"}"#, status: 429)
        }
        do {
            _ = try await manager.register(username: "lawyer", password: "sample-password") // pragma: allowlist secret
            XCTFail("429 应抛 HTTP 错误")
        } catch let error as FachuanAPIError {
            guard case .http(let status, let body) = error else {
                XCTFail("应抛 .http，实际 \(error)")
                return
            }
            XCTAssertEqual(status, 429)
            XCTAssertEqual(MenuBarErrorMessage.message(for: error), "请求过于频繁,请 17 秒后重试")
            XCTAssertTrue(body.contains("请求过于频繁"))
        }
        await manager.clear()
    }

    func testLoginRecognizesAccessChallengeAndRejectsNonTokenResponses() async {
        let manager = makeManager(store: testStore())
        let loginURL = "https://team.cloudflareaccess.com/cdn-cgi/access/login/example.test?state=example"
        let cases: [(NetMockURLProtocol.Stub, FachuanAPIError)] = [
            (.init(statusCode: 302, headers: ["Location": loginURL]), .accessVerificationRequired),
            (.init(headers: ["Content-Type": "text/html; charset=UTF-8"], chunks: [Data("<html>".utf8)]), .invalidResponse),
            (.json(#"{"access":"","refresh":"example"}"#), .invalidResponse),
            (.json("{}", status: 401), .unauthorized),
        ]
        for (stub, expected) in cases {
            NetMockURLProtocol.install { _ in stub }
            do {
                _ = try await manager.login(username: "tester", password: UUID().uuidString)
                XCTFail("non-token response must not establish a session")
            } catch {
                XCTAssertEqual(error as? FachuanAPIError, expected)
            }
            let refresh = await manager.refreshToken()
            XCTAssertNil(refresh)
        }
        await manager.clear()
    }

    func testJWTExpiryUsesPayloadWithThirtySecondSkew() {
        XCTAssertEqual(AuthManager.expiration(of: "e30.eyJleHAiOjE3MDAwMDAwMDB9.sig"), 1_700_000_000)
        let expired = "e30.eyJleHAiOjE3MDAwMDAwMDB9.sig"
        let justBefore = Date(timeIntervalSince1970: 1_700_000_000 - 31)
        let withinSkew = Date(timeIntervalSince1970: 1_700_000_000 - 29)
        XCTAssertFalse(AuthManager.isExpired(expired, now: justBefore))
        XCTAssertTrue(AuthManager.isExpired(expired, now: withinSkew))
        XCTAssertFalse(AuthManager.isExpired("opaque-token"))
    }

    func testAccessTokenRefreshesExpiredJWT() async throws {
        let store = testStore()
        let manager = makeManager(store: store)

        NetMockURLProtocol.install { request in
            switch request.url?.path ?? "" {
            case "/api/v1/token/refresh":
                return .json(#"{"access":"new-access","refresh":"new-refresh"}"#)
            default:
                return .json("{}", status: 404)
            }
        }

        await manager.save(tokens: TokenPair(access: "e30.eyJleHAiOjF9.sig", refresh: "refresh-1"))
        let token = await manager.accessToken()
        XCTAssertEqual(token, "new-access")
        let refresh = await manager.refreshToken()
        XCTAssertEqual(refresh, "new-refresh")
        await manager.clear()
    }

    func testRefreshIsSingleFlightAndUsesRotatedRefreshOnNextCall() async throws {
        let store = testStore()
        let manager = makeManager(store: store)

        let recorder = NetRequestRecorder()
        NetMockURLProtocol.install { request in
            if request.url?.path == "/api/v1/token/refresh" {
                recorder.record(request)
                Thread.sleep(forTimeInterval: 0.1)
                return .json(#"{"access":"access-2","refresh":"refresh-2"}"#)
            }
            return .json("{}", status: 404)
        }

        await manager.save(tokens: TokenPair(access: "access-1", refresh: "refresh-1"))
        async let first = manager.refreshTokens()
        async let second = manager.refreshTokens()
        let (a, b) = try await (first, second)
        XCTAssertEqual(a, TokenPair(access: "access-2", refresh: "refresh-2"))
        XCTAssertEqual(b, a)
        XCTAssertEqual(recorder.requests.count, 1)

        let firstBody = try XCTUnwrap(recorder.requests.first?.body)
        let firstJSON = try XCTUnwrap(JSONSerialization.jsonObject(with: firstBody) as? [String: Any])
        XCTAssertEqual(firstJSON["refresh"] as? String, "refresh-1")

        _ = try await manager.refreshTokens()
        XCTAssertEqual(recorder.requests.count, 2)
        let secondBody = try XCTUnwrap(recorder.requests.last?.body)
        let secondJSON = try XCTUnwrap(JSONSerialization.jsonObject(with: secondBody) as? [String: Any])
        XCTAssertEqual(secondJSON["refresh"] as? String, "refresh-2")
        await manager.clear()
    }

    func testRestoreSessionLoadsMeWithStoredAccess() async throws {
        let store = testStore()
        let manager = makeManager(store: store)

        NetMockURLProtocol.install { request in
            if request.url?.path == "/api/v1/organization/me" {
                XCTAssertEqual(request.value(forHTTPHeaderField: "Authorization"), "Bearer access-1")
                return .json(#"{"id":7,"username":"tester","real_name":"测试律师","is_admin":false,"is_active":true}"#)
            }
            return .json("{}", status: 404)
        }

        await manager.save(tokens: TokenPair(access: "access-1", refresh: "refresh-1"))
        let user = await manager.restoreSession()
        XCTAssertEqual(user?.username, "tester")
        XCTAssertEqual(user?.realName, "测试律师")
        XCTAssertEqual(user?.id, 7)
        await manager.clear()
    }
}
