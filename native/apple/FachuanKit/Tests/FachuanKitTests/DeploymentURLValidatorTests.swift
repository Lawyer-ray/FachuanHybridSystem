import XCTest
@testable import FachuanKit

/// `DeploymentURLValidator`：PR-8 M4 修订——非法部署地址必须给出可读错误原因，而不是静默回退默认值。
final class DeploymentURLValidatorTests: XCTestCase {
    private func issue(_ raw: String, file: StaticString = #filePath, line: UInt = #line) -> DeploymentURLIssue? {
        switch DeploymentURLValidator.validate(raw) {
        case .success:
            XCTFail("应被拒绝: \(raw)", file: file, line: line)
            return nil
        case let .failure(issue):
            return issue
        }
    }

    func testAcceptsCanonicalAndLoopbackDevelopmentURLs() throws {
        XCTAssertEqual(try DeploymentURLValidator.validate("https://app.xlaw.top/api/v1").get().absoluteString,
                       "https://app.xlaw.top/api/v1")
        XCTAssertEqual(try DeploymentURLValidator.validate("  https://staging.example.test/api/v1 \n").get().absoluteString,
                       "https://staging.example.test/api/v1")
        XCTAssertEqual(try DeploymentURLValidator.validate("http://127.0.0.1:8002/api/v1").get().absoluteString,
                       "http://127.0.0.1:8002/api/v1")
        XCTAssertEqual(try DeploymentURLValidator.validate("http://localhost:8002/api/v1").get().absoluteString,
                       "http://localhost:8002/api/v1")
        XCTAssertEqual(try DeploymentURLValidator.validate("http://[::1]:8002/api/v1").get().absoluteString,
                       "http://[::1]:8002/api/v1")
        XCTAssertEqual(try DeploymentURLValidator.validate("https://app.xlaw.top:443/api/v1").get().port, 443)
    }

    func testRejectsNonLoopbackPlainHTTPWithActionableIssue() {
        XCTAssertEqual(issue("http://192.168.1.5:8002/api/v1"), .plaintextHTTPNotAllowed)
        XCTAssertEqual(issue("http://app.xlaw.top/api/v1"), .plaintextHTTPNotAllowed)
        XCTAssertTrue(DeploymentURLIssue.plaintextHTTPNotAllowed.message.contains("https"))
    }

    func testRejectsRelativeSchemeCredentialsQueryFragmentAndBadPort() {
        XCTAssertEqual(issue("app.xlaw.top/api/v1"), .malformed)
        XCTAssertEqual(issue(""), .empty)
        XCTAssertEqual(issue("   "), .empty)
        XCTAssertEqual(issue("ftp://app.xlaw.top/api/v1"), .unsupportedScheme("ftp"))
        XCTAssertEqual(issue("file:///etc/passwd"), .unsupportedScheme("file"))
        let secretURL = ["https://", "demo-user", ":", "demo-pass", "@", "app.xlaw.top/api/v1"].joined() // pragma: allowlist secret
        XCTAssertEqual(issue(secretURL), .credentialsNotAllowed)
        XCTAssertEqual(issue("https://demo-user@app.xlaw.top/api/v1"), .credentialsNotAllowed) // privacy-allow 虚构邮箱
        XCTAssertEqual(issue("https://app.xlaw.top/api/v1?x=1"), .queryOrFragmentNotAllowed)
        XCTAssertEqual(issue("https://app.xlaw.top/api/v1#frag"), .queryOrFragmentNotAllowed)
        XCTAssertEqual(issue("https://app.xlaw.top:0/api/v1"), .invalidPort)
        XCTAssertEqual(issue("https://app.xlaw.top:99999/api/v1"), .invalidPort)
        XCTAssertEqual(issue("https://"), .missingHost)
    }

    func testIssueMessagesNeverEchoRawInput() {
        let secret = ["https://", "demo-user", ":", "demo-pass", "@", "app.xlaw.top/api/v1"].joined() // pragma: allowlist secret
        let message = issue(secret)?.message ?? ""
        XCTAssertFalse(message.contains("demo-user"))
        XCTAssertFalse(message.contains("demo-pass"))
        XCTAssertFalse(message.contains("@"))
    }

    func testValidatedURLConvenienceReturnsNilInsteadOfDefault() {
        XCTAssertNil(DeploymentURLValidator.validatedURL("http://192.168.1.5:8002/api/v1"))
        XCTAssertNil(DeploymentURLValidator.validatedURL("not a url"))
        XCTAssertEqual(DeploymentURLValidator.validatedURL("https://app.xlaw.top/api/v1")?.absoluteString,
                       "https://app.xlaw.top/api/v1")
    }

    // MARK: - V4-新-1：webURL 与 apiBaseURL 同源绑定

    private func webIssue(_ web: String, api: String?) -> DeploymentURLIssue? {
        switch DeploymentURLValidator.validateWebURL(web, apiBaseURL: api.flatMap(URL.init(string:))) {
        case .success: return nil
        case let .failure(issue): return issue
        }
    }

    func testOriginMismatchMessageIsActionableAndDoesNotEchoInput() {
        let message = DeploymentURLIssue.originMismatch.message
        XCTAssertTrue(message.contains("同源"))
        XCTAssertFalse(message.contains("http"))
        XCTAssertFalse(message.contains("evil"))
    }

    func testOriginsAreBoundRequiresSameOriginForNonLoopback() {
        XCTAssertTrue(DeploymentURLValidator.originsAreBound(
            webURL: URL(string: "https://h1.test")!,
            apiBaseURL: URL(string: "https://h1.test/api/v1")!
        ))
        XCTAssertTrue(DeploymentURLValidator.originsAreBound(
            webURL: URL(string: "https://H1.TEST:443/portal")!,
            apiBaseURL: URL(string: "https://h1.test/api/v1")!
        ), "大小写/默认端口/路径不影响同源比较")
        for web in ["https://evil.test", "https://h1.test:8443", "https://app.h1.test", "http://h1.test"] {
            XCTAssertFalse(DeploymentURLValidator.originsAreBound(
                webURL: URL(string: web)!,
                apiBaseURL: URL(string: "https://h1.test/api/v1")!
            ), "非回环不同源必须拒：\(web)")
        }
    }

    func testOriginsAreBoundAllowsLoopbackAliasesAndPortsOnSameSchemeOnly() {
        let api = URL(string: "http://127.0.0.1:8002/api/v1")!
        for web in ["http://127.0.0.1:5090", "http://localhost:5090", "http://[::1]:5090"] {
            XCTAssertTrue(DeploymentURLValidator.originsAreBound(
                webURL: URL(string: web)!, apiBaseURL: api
            ), "回环开发组合应放行：\(web)")
        }
        XCTAssertFalse(DeploymentURLValidator.originsAreBound(
            webURL: URL(string: "http://127.0.0.1:5090")!,
            apiBaseURL: URL(string: "https://127.0.0.1:8002/api/v1")!
        ), "回环也不允许 https→http 降级（scheme 不同）")
        XCTAssertFalse(DeploymentURLValidator.originsAreBound(
            webURL: URL(string: "http://127.0.0.1:5090")!,
            apiBaseURL: URL(string: "https://h1.test/api/v1")!
        ), "一方回环一方公网不得互通")
        XCTAssertFalse(DeploymentURLValidator.originsAreBound(
            webURL: URL(string: "https://evil.test")!,
            apiBaseURL: URL(string: "https://h1.test/api/v1")!
        ))
    }

    func testValidateWebURLSurfacesMismatchAndFailsClosedWithoutAPI() {
        XCTAssertEqual(webIssue("https://evil.test", api: "https://h1.test/api/v1"), .originMismatch)
        XCTAssertEqual(webIssue("https://evil.test", api: nil), .originMismatch, "缺少合法 API 地址时必须 fail-closed")
        XCTAssertEqual(webIssue("https://evil.test?x=1", api: "https://h1.test/api/v1"), .queryOrFragmentNotAllowed,
                       "格式错误优先于同源错误报告")
        XCTAssertEqual(webIssue("http://h1.test", api: "https://h1.test/api/v1"), .plaintextHTTPNotAllowed,
                       "同域明文降级直接报 plaintextHTTPNotAllowed")
        XCTAssertNil(webIssue("https://h1.test", api: "https://h1.test/api/v1"))
        XCTAssertNil(webIssue("http://127.0.0.1:5090", api: "http://127.0.0.1:8002/api/v1"))
        XCTAssertEqual(webIssue("http://127.0.0.1:5090", api: "https://127.0.0.1:8002/api/v1"), .originMismatch)
        XCTAssertEqual(
            try? DeploymentURLValidator.validateWebURL("https://h1.test", apiBaseURL: URL(string: "https://h1.test/api/v1"))
                .get().absoluteString,
            "https://h1.test"
        )
    }
}
