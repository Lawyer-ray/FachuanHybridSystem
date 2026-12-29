import XCTest
@testable import FachuanKit

/// P0-6：错误呈现渐进披露（冷静标题 + 可选 Details + 复制），只使用虚构示例文本。
final class ErrorDisclosureTests: XCTestCase {
    // MARK: - JSON 载荷抽取（不回显 body）

    func testJSONErrorExtractsStructuredHeadlineWithoutEchoingMessage() {
        let raw = #"{"error":{"message":"服务端示例正文","type":"rate_limit_error"}}"#
        let split = ErrorDisclosure.split(raw)
        XCTAssertEqual(split.headline, "请求过于频繁，请稍后重试")
        XCTAssertEqual(split.detail, "rate_limit_error")
        XCTAssertFalse(split.headline.contains("服务端示例正文"))
        XCTAssertFalse(split.detail?.contains("服务端示例正文") ?? false)
    }

    func testJSONStatusAndCodeMapToHTTPHeadline() {
        let raw = #"{"status":503,"code":"backend_unavailable","message":"示例上游不可用"}"#
        let split = ErrorDisclosure.split(raw)
        XCTAssertEqual(split.headline, "请求失败（HTTP 503）· 服务暂时不可用，请稍后重试")
        XCTAssertEqual(split.detail, "backend_unavailable")
        XCTAssertFalse(split.headline.contains("示例上游不可用"))
    }

    func testJSONOverloadedErrorMapsToBusyHeadline() {
        let split = ErrorDisclosure.split(#"{"error":{"type":"overloaded_error","message":"示例"}}"#)
        XCTAssertEqual(split.headline, "模型服务暂时繁忙，请稍后重试")
        XCTAssertEqual(split.detail, "overloaded_error")
    }

    func testJSONWithBracesInStringDoesNotCrashOrEcho() {
        let split = ErrorDisclosure.split(#"前缀 {"error":{"message":"示例 {含括号} 正文","code":"bad_request"}} 后缀"#)
        XCTAssertEqual(split.headline, "服务器返回了错误，请稍后重试")
        XCTAssertEqual(split.detail, "bad_request")
        XCTAssertFalse(split.headline.contains("含括号"))
    }

    func testNestedAndMalformedJSONDoNotCrash() {
        let nested = ErrorDisclosure.split(#"oops {"error":{"message":"示例嵌套"}}"#)
        XCTAssertEqual(nested.headline, "服务器返回了错误，请稍后重试")
        XCTAssertNil(nested.detail)

        let malformed = ErrorDisclosure.split(#"{"error": {"message": "示例未闭合"#)
        XCTAssertFalse(malformed.headline.isEmpty)
        XCTAssertLessThanOrEqual(malformed.headline.count, ErrorDisclosure.headlineCap)
    }

    // MARK: - 常见错误文本映射

    func testHTTPStatusTextsMapToSuggestionAndNilDetail() {
        let cases: [(String, String)] = [
            ("HTTP 401", "请求失败（HTTP 401）· 登录已过期，请重新登录"),
            ("HTTP 403", "请求失败（HTTP 403）· 没有权限执行此操作"),
            ("HTTP 404", "请求失败（HTTP 404）· 请求的资源不存在"),
            ("请求失败（HTTP 429）", "请求失败（HTTP 429）· 请求过于频繁，请稍后重试"),
            ("HTTP 502", "请求失败（HTTP 502）· 服务暂时不可用，请稍后重试"),
        ]
        for (raw, expected) in cases {
            let split = ErrorDisclosure.split(raw)
            XCTAssertEqual(split.headline, expected, raw)
            XCTAssertNil(split.detail, raw)
        }
    }

    func testKnownPhrasesMapToCalmHeadlines() {
        XCTAssertEqual(ErrorDisclosure.split("rate limit exceeded").headline, "请求过于频繁，请稍后重试")
        XCTAssertEqual(ErrorDisclosure.split("overloaded").headline, "模型服务暂时繁忙，请稍后重试")
        XCTAssertEqual(ErrorDisclosure.split("The request timed out").headline, "请求超时，请稍后重试")
        XCTAssertEqual(ErrorDisclosure.split("The Internet connection appears to be offline").headline, "当前网络不可用，请检查网络连接")
        XCTAssertEqual(ErrorDisclosure.split("Connection refused").headline, "无法连接到服务器，请稍后重试")
    }

    func testURLErrorCodesClassify() {
        XCTAssertEqual(ErrorDisclosure.headline(for: URLError(.timedOut)).headline, "请求超时，请稍后重试")
        XCTAssertEqual(ErrorDisclosure.headline(for: URLError(.notConnectedToInternet)).headline, "当前网络不可用，请检查网络连接")
        XCTAssertEqual(ErrorDisclosure.headline(for: URLError(.cannotFindHost)).headline, "无法找到服务器，请检查网络或稍后重试")
        XCTAssertEqual(ErrorDisclosure.headline(for: URLError(.networkConnectionLost)).headline, "网络连接中断，请检查网络后重试")
        XCTAssertEqual(ErrorDisclosure.headline(for: URLError(.cancelled)).headline, "已取消")
    }

    // MARK: - 多行 / 超长截断

    func testMultiLineStackTraceUsesFirstLineAsHeadline() {
        let raw = "TypeError: 示例 调用失败\n    at layerA (示例.swift:1)\n    at layerB (示例.swift:2)"
        let split = ErrorDisclosure.split(raw)
        XCTAssertEqual(split.headline, "TypeError: 示例 调用失败")
        XCTAssertEqual(split.detail, raw)
    }

    func testOverlongMessageTruncatesHeadlineTo120AndDetailTo200() {
        let raw = String(repeating: "示例错误", count: 60) // 240 字
        let split = ErrorDisclosure.split(raw)
        XCTAssertEqual(split.headline.count, ErrorDisclosure.headlineCap)
        XCTAssertTrue(split.headline.hasSuffix("…"))
        XCTAssertEqual(split.detail?.count, ErrorDisclosure.detailCap)
        XCTAssertTrue(split.detail?.hasSuffix("…") ?? false)
    }

    func testEmptyAndWhitespaceConvergeToEmptyHeadline() {
        XCTAssertEqual(ErrorDisclosure.split(""), ErrorDisclosure.Split(headline: "", detail: nil))
        XCTAssertEqual(ErrorDisclosure.split("   \n\t "), ErrorDisclosure.Split(headline: "", detail: nil))
    }

    func testShortPlainMessageHasNilDetail() {
        let split = ErrorDisclosure.split("示例错误")
        XCTAssertEqual(split.headline, "示例错误")
        XCTAssertNil(split.detail)
    }

    // MARK: - FachuanAPIError 映射

    func testAPIHTTPNeverEchoesBody() {
        let body = #"{"error":{"message":"服务端敏感示例正文"},"code":"internal_error"}"#
        let split = ErrorDisclosure.headline(for: FachuanAPIError.http(status: 500, body: body))
        XCTAssertEqual(split.headline, "请求失败（HTTP 500）· 服务暂时不可用，请稍后重试")
        XCTAssertNil(split.detail)
        XCTAssertFalse(split.headline.contains("服务端敏感示例正文"))

        let shortBody = ErrorDisclosure.headline(for: FachuanAPIError.http(status: 401, body: "示例 token=xyz"))
        XCTAssertEqual(shortBody.headline, "请求失败（HTTP 401）· 登录已过期，请重新登录")
        XCTAssertNil(shortBody.detail)
        XCTAssertFalse(shortBody.headline.contains("xyz"))
    }

    func testAPINetworkKeepsOriginalMessageAsDetail() {
        let timedOut = ErrorDisclosure.headline(
            for: FachuanAPIError.network("示例：请求超时 10s", urlErrorCode: .timedOut)
        )
        XCTAssertEqual(timedOut.headline, "请求超时，请稍后重试")
        XCTAssertEqual(timedOut.detail, "示例：请求超时 10s")

        let offline = ErrorDisclosure.headline(
            for: FachuanAPIError.network("示例网络错误", urlErrorCode: .notConnectedToInternet)
        )
        XCTAssertEqual(offline.headline, "当前网络不可用，请检查网络连接")
        XCTAssertEqual(offline.detail, "示例网络错误")

        let empty = ErrorDisclosure.headline(for: FachuanAPIError.network(""))
        XCTAssertEqual(empty.headline, "网络错误，请稍后重试")
        XCTAssertNil(empty.detail)
    }

    func testAPIDecodingAndAuthStates() {
        let decoding = ErrorDisclosure.headline(for: FachuanAPIError.decoding("示例字段缺失"))
        XCTAssertEqual(decoding.headline, "解析响应失败，请稍后重试")
        XCTAssertEqual(decoding.detail, "示例字段缺失")

        XCTAssertEqual(
            ErrorDisclosure.headline(for: FachuanAPIError.unauthorized),
            ErrorDisclosure.Split(headline: "登录已过期，请重新登录", detail: nil)
        )
        XCTAssertEqual(
            ErrorDisclosure.headline(for: FachuanAPIError.accessVerificationRequired).headline,
            "请先在 Web 中完成 Cloudflare 访问验证，再返回登录。"
        )
        XCTAssertEqual(
            ErrorDisclosure.headline(for: FachuanAPIError.cancelled),
            ErrorDisclosure.Split(headline: "已取消", detail: nil)
        )
        XCTAssertEqual(
            ErrorDisclosure.headline(for: CancellationError()),
            ErrorDisclosure.Split(headline: "已取消", detail: nil)
        )
    }

    func testUnknownErrorFallsBackToSplitOfLocalizedDescription() {
        let error = NSError(domain: "示例", code: 1, userInfo: [NSLocalizedDescriptionKey: "示例 服务器错误 自定义"])
        let split = ErrorDisclosure.headline(for: error)
        XCTAssertEqual(split.headline, "示例 服务器错误 自定义")
        XCTAssertNil(split.detail)
    }

    // MARK: - Banner 装配与复制文本

    func testBannerCombinesMessageDetailAndLastErrorDetail() {
        let banner = ErrorDisclosure.banner(message: "HTTP 500", lastErrorDetail: "请等待 30 秒后重试")
        XCTAssertEqual(banner.headline, "请求失败（HTTP 500）· 服务暂时不可用，请稍后重试")
        XCTAssertEqual(banner.detail, "请等待 30 秒后重试")
        XCTAssertEqual(banner.copyText, "\(banner.headline)\n请等待 30 秒后重试")
    }

    func testBannerSafeDetailDoesNotEchoJSONBody() {
        let banner = ErrorDisclosure.banner(
            message: "示例错误",
            lastErrorDetail: #"{"status":429,"code":"rate_limited","message":"服务端敏感示例正文"}"#
        )
        XCTAssertEqual(banner.headline, "示例错误")
        XCTAssertEqual(banner.detail, "rate_limited")
        XCTAssertFalse(banner.copyText.contains("服务端敏感示例正文"))
    }

    func testBannerConvergesWhenNoDetail() {
        let banner = ErrorDisclosure.banner(message: "示例错误", lastErrorDetail: nil)
        XCTAssertEqual(banner.headline, "示例错误")
        XCTAssertNil(banner.detail)
        XCTAssertEqual(banner.copyText, "示例错误")
    }

    /// 源码守卫：错误横幅确实消费 `ErrorDisclosure.banner`，折叠详情与复制入口存在，且不再叠 `.opacity(0.85)`。
    func testErrorBannerWiresDisclosureDetailsAndCopy() throws {
        let url = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent() // FachuanKitTests
            .deletingLastPathComponent() // Tests
            .deletingLastPathComponent() // FachuanKit
            .appendingPathComponent("Sources/FachuanKitUI/BotChatView+Banners.swift")
        let source = try String(contentsOf: url, encoding: .utf8)
        XCTAssertTrue(source.contains("ErrorDisclosure.banner(message: message, lastErrorDetail: lastErrorDetail)"))
        XCTAssertTrue(source.contains("bot.error.retry"))
        XCTAssertTrue(source.contains("bot.error.details"))
        XCTAssertTrue(source.contains("bot.error.copy"))
        XCTAssertTrue(source.contains("fachuanCopy(banner.copyText)"))
        XCTAssertTrue(source.contains("showDetails"))
        XCTAssertTrue(source.contains("bot.error.headline"))
        XCTAssertFalse(source.contains(".opacity(0.85)"))
    }

    func testBannerJSONMessageWithoutCodeConvergesToNilDetail() {
        let banner = ErrorDisclosure.banner(message: #"{"message":"服务端敏感示例正文"}"#, lastErrorDetail: nil)
        XCTAssertEqual(banner.headline, "服务器返回了错误，请稍后重试")
        XCTAssertNil(banner.detail)
        XCTAssertEqual(banner.copyText, banner.headline)
        XCTAssertFalse(banner.copyText.contains("服务端敏感示例正文"))
    }
}
