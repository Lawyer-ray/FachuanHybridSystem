import Foundation
import XCTest
@testable import FachuanKit

/// macOS 质量审查 R2 · §6.3 测试空白补强（三）：`OriginPolicy` 的 Web 桥安全边界未覆盖分支。
///
/// 既有 `NetOriginPolicyTests` 已覆盖默认端口、回环别名、Access 登录跳转与基础 cookie 判定；
/// 本文件只补：大小写归一化、`::1` 回环、过期/空值/非根路径 cookie、凭据 URL 拒绝。
final class MacQualityR2OriginPolicyTests: XCTestCase {

    // MARK: - key / allowedOrigins 归一化

    func testKeyLowercasesSchemeAndHostBeforeComparingPorts() {
        XCTAssertEqual(
            OriginPolicy.key(scheme: "HTTPS", host: "APP.XLAW.TOP", port: 443),
            "https://app.xlaw.top",
            "scheme/host 大小写归一化，显式 443 折叠为默认端口"
        )
        XCTAssertEqual(
            OriginPolicy.key(scheme: "HTTP", host: "Example.Test", port: 80),
            "http://example.test"
        )
        XCTAssertEqual(
            OriginPolicy.key(scheme: "https", host: "app.xlaw.top", port: 8443),
            "https://app.xlaw.top:8443",
            "非默认端口必须保留在 key 中"
        )
        XCTAssertNil(OriginPolicy.key(scheme: "https", host: "", port: 443), "空 host 不得生成 key")
        XCTAssertNil(OriginPolicy.key(scheme: nil, host: "app.xlaw.top", port: nil))
        XCTAssertNil(OriginPolicy.key(scheme: "wss", host: "app.xlaw.top", port: nil))
        XCTAssertNil(OriginPolicy.key(scheme: "javascript", host: "app.xlaw.top", port: nil))
    }

    func testKeyOfURLNormalizesUppercaseHostAndDefaultPort() throws {
        let upper = try XCTUnwrap(URL(string: "HTTPS://APP.XLAW.TOP:443/Path"))
        let lower = try XCTUnwrap(URL(string: "https://app.xlaw.top/"))
        XCTAssertEqual(OriginPolicy.key(of: upper), "https://app.xlaw.top")
        XCTAssertEqual(OriginPolicy.key(of: upper), OriginPolicy.key(of: lower))
        XCTAssertEqual(OriginPolicy.allowedOrigins(for: upper), ["https://app.xlaw.top"])
        XCTAssertTrue(OriginPolicy.isAllowed(lower, allowed: OriginPolicy.allowedOrigins(for: upper)))
    }

    // MARK: - IPv6 回环入口

    func testLoopbackIPv6EntryAllowsIPv4AndLocalhostAliasesOnSamePort() throws {
        let web = try XCTUnwrap(URL(string: "http://[::1]:5090"))
        let allowed = OriginPolicy.allowedOrigins(for: web)
        XCTAssertTrue(OriginPolicy.isLoopback(web))
        XCTAssertTrue(allowed.contains("http://::1:5090"))
        XCTAssertTrue(OriginPolicy.isAllowed(try XCTUnwrap(URL(string: "http://127.0.0.1:5090/")), allowed: allowed))
        XCTAssertTrue(OriginPolicy.isAllowed(try XCTUnwrap(URL(string: "http://localhost:5090/")), allowed: allowed))
        XCTAssertFalse(OriginPolicy.isAllowed(try XCTUnwrap(URL(string: "http://localhost:5091/")), allowed: allowed))
        XCTAssertFalse(OriginPolicy.isAllowed(try XCTUnwrap(URL(string: "https://localhost:5090/")), allowed: allowed))
        // 非回环公网入口绝不因含 "localhost" 字样被放行。
        XCTAssertFalse(OriginPolicy.isLoopback(try XCTUnwrap(URL(string: "https://localhost.example.test/"))))
        XCTAssertFalse(OriginPolicy.isLoopback(try XCTUnwrap(URL(string: "https://app.xlaw.top/"))))
        XCTAssertFalse(OriginPolicy.isLoopback(try XCTUnwrap(URL(string: "file:///tmp/x"))))
    }

    // MARK: - Cloudflare Access cookie 边界

    private func cookie(
        name: String = "CF_Authorization",
        value: String = "demo",
        domain: String = "example.test",
        path: String = "/",
        secure: Bool = true,
        expires: Date? = nil
    ) -> HTTPCookie? {
        var properties: [HTTPCookiePropertyKey: Any] = [
            .name: name, .value: value, .path: path, .domain: domain
        ]
        if secure { properties[.secure] = "TRUE" }
        if let expires { properties[.expires] = expires }
        return HTTPCookie(properties: properties)
    }

    func testAccessCookieRequiresRootPathSecureNonEmptyAndUnexpired() throws {
        let site = try XCTUnwrap(URL(string: "https://example.test/api/v1"))

        XCTAssertFalse(
            OriginPolicy.isSiteAccessCookie(try XCTUnwrap(cookie(path: "/api")), for: site),
            "非根路径 cookie 不得视为入口会话票据"
        )
        XCTAssertFalse(
            OriginPolicy.isSiteAccessCookie(try XCTUnwrap(cookie(value: "")), for: site),
            "空值 cookie 不得视为有效票据"
        )
        XCTAssertFalse(
            OriginPolicy.isSiteAccessCookie(
                try XCTUnwrap(cookie(expires: Date(timeIntervalSinceNow: -3600))),
                for: site
            ),
            "已过期 cookie 不得视为有效票据"
        )
        XCTAssertTrue(
            OriginPolicy.isSiteAccessCookie(
                try XCTUnwrap(cookie(expires: Date(timeIntervalSinceNow: 3600))),
                for: site
            ),
            "前端带点域名且未过期、secure、根路径的 CF_Authorization 放行"
        )
        XCTAssertTrue(
            OriginPolicy.isSiteAccessCookie(try XCTUnwrap(cookie(domain: ".example.test")), for: site),
            "前导点域名的 cookie 归属归一化后匹配 API host"
        )
        XCTAssertFalse(
            OriginPolicy.isSiteAccessCookie(
                try XCTUnwrap(cookie()),
                for: try XCTUnwrap(URL(string: "http://example.test/api/v1"))
            ),
            "非 https 入口不读 Access cookie"
        )
        XCTAssertFalse(
            OriginPolicy.isSiteAccessCookie(
                try XCTUnwrap(cookie(domain: "sub.example.test")),
                for: site
            ),
            "子域 cookie 不得冒充父域入口票据"
        )
    }

    // MARK: - Access 登录跳转边界

    func testAccessLoginRejectsCredentialURLsAndNonHTTPSite() throws {
        let site = try XCTUnwrap(URL(string: "https://example.test/api/v1"))
        // 测试用占位 userinfo，不是真实凭据。
        let withCredentials = try XCTUnwrap(
            URL(string: "https://user:pass@team.cloudflareaccess.com/cdn-cgi/access/login/example.test") // pragma: allowlist secret
        )
        XCTAssertFalse(
            OriginPolicy.isAccessLogin(withCredentials, for: site),
            "带 userinfo 的 URL 不得触发 Access 登录放行"
        )

        let uppercasePath = try XCTUnwrap(
            URL(string: "https://team.cloudflareaccess.com/CDN-CGI/ACCESS/LOGIN/EXAMPLE.TEST")
        )
        XCTAssertTrue(
            OriginPolicy.isAccessLogin(uppercasePath, for: site),
            "路径大小写不敏感"
        )

        let sameLoginForHTTPEntry = try XCTUnwrap(
            URL(string: "https://team.cloudflareaccess.com/cdn-cgi/access/login/example.test")
        )
        XCTAssertFalse(
            OriginPolicy.isAccessLogin(
                sameLoginForHTTPEntry,
                for: try XCTUnwrap(URL(string: "http://example.test/api/v1"))
            ),
            "入口本身不是 https 时不放行 Cloudflare Access 跳转"
        )

        // 放行跳转不等于加入原生桥白名单。
        XCTAssertTrue(
            OriginPolicy.allowedOrigins(for: site).contains("https://example.test"),
            "白名单仍只含 Web 入口自身 origin"
        )
        XCTAssertFalse(
            OriginPolicy.isAllowed(uppercasePath, allowed: OriginPolicy.allowedOrigins(for: site))
        )
    }
}
