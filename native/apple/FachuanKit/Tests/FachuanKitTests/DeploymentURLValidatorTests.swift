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
}
