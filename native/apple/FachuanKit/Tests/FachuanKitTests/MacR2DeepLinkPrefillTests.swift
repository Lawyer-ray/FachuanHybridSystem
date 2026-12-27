import XCTest
@testable import FachuanKit

/// NOW-5：`fachuan://new-chat?q=` 深链预填草稿（只解析、不自动发送）。
/// 安全契约：仅 `new-chat` 放行唯一参数 `q`；其它 host 的任何 query、fragment、重复/多余参数一律拒绝；
/// 解码后长度 ≤ 14,000 UTF-16，超长拒绝（不静默截断）。
final class MacR2DeepLinkPrefillTests: XCTestCase {
    private func parse(_ raw: String) throws -> FachuanDeepLink.Destination? {
        FachuanDeepLink.parse(try XCTUnwrap(URL(string: raw), raw))
    }

    func testParsesPlainAsciiAndPercentEncodedPrefill() throws {
        XCTAssertEqual(try parse("fachuan://new-chat?q=hello%20world"), .newChatPrefill("hello world"))
        XCTAssertEqual(try parse("fachuan://new-chat?q=%E5%AE%A1%E6%9F%A5%E5%90%88%E5%90%8C"), .newChatPrefill("审查合同"))
        // 大小写不敏感的 host 同样生效。
        XCTAssertEqual(try parse("fachuan://NEW-CHAT?q=abc"), .newChatPrefill("abc"))
        // 编码换行 / 引号等纯文本保留为原字符（不解释为结构）。
        XCTAssertEqual(try parse("fachuan://new-chat?q=a%0Ab"), .newChatPrefill("a\nb"))
        // `q` 里的 `/`（`%2F` 或原始 `/`）属合法纯文本；路径分隔符拒绝规则只作用于 path。
        XCTAssertEqual(try parse("fachuan://new-chat?q=%2Ftmp%2Ffile"), .newChatPrefill("/tmp/file"))
        XCTAssertEqual(try parse("fachuan://new-chat?q=/a/b"), .newChatPrefill("/a/b"))
        // 值里带 `=` 仍是单一 q 参数。
        XCTAssertEqual(try parse("fachuan://new-chat?q=a%3Db"), .newChatPrefill("a=b"))
        // 原始（未编码）之间的对照：`+` 不做表单式空格转换。
        XCTAssertEqual(try parse("fachuan://new-chat?q=a+b"), .newChatPrefill("a+b"))
    }

    func testEmptyOrMissingPrefillFallsBackToPlainNewChat() throws {
        XCTAssertEqual(try parse("fachuan://new-chat"), .newChat)
        XCTAssertEqual(try parse("fachuan://new-chat?q="), .newChat)
        // `?q`（无等号）不是合法 q 参数，拒绝。
        XCTAssertNil(try parse("fachuan://new-chat?q"))
        // 冒号后仅一个 `?` 属于空 query，等同普通 new-chat。
        XCTAssertEqual(try parse("fachuan://new-chat?"), .newChat)
    }

    func testRejectsExtraOrDuplicateParametersAndOtherHostsQuery() throws {
        let rejected = [
            "fachuan://new-chat?a=1",
            "fachuan://new-chat?q=a&b=1",
            "fachuan://new-chat?q=a&q=b",
            "fachuan://new-chat?q=a&&b",
            "fachuan://new-chat?q=a&",
            "fachuan://new-chat?Q=upper",
            "fachuan://new-chat?q=abc#frag",
            "fachuan://new-chat/extra?q=abc",
            "fachuan://session/sess-01?q=1",
            "fachuan://case/2?q=1",
            "fachuan://web/cases/2?q=1",
            "fachuan://task-center?q=1",
            "fachuan://share-intake/batch-01?q=1",
        ]
        for raw in rejected {
            XCTAssertNil(try parse(raw), raw)
        }
    }

    func testEnforcesPrefillLengthLimitWithoutTruncating() throws {
        let max = FachuanDeepLink.maxPrefillLength
        XCTAssertEqual(max, 14_000)
        let atLimit = String(repeating: "a", count: max)
        XCTAssertEqual(try parse("fachuan://new-chat?q=\(atLimit)"), .newChatPrefill(atLimit))
        let overLimit = String(repeating: "a", count: max + 1)
        XCTAssertNil(try parse("fachuan://new-chat?q=\(overLimit)"), "超长深链整条拒绝，不静默截断")
        // 多字节字符按解码后的 UTF-16 码元计数：14,001 个汉字（各 1 UTF-16 码元）同样拒绝。
        let overCJK = String(repeating: "审", count: max + 1)
        XCTAssertNil(try parse("fachuan://new-chat?q=\(overCJK)"))
        // 百分号编码后的长度上限也拦住超长 query（不需要先解码）。
        let hugeEncoded = String(repeating: "%E5%AE%A1", count: max + 5)
        XCTAssertNil(try parse("fachuan://new-chat?q=\(hugeEncoded)"))
    }

    func testPrefillOverflowDoesNotLeakAsPlainNewChat() throws {
        let over = String(repeating: "b", count: FachuanDeepLink.maxPrefillLength + 1)
        XCTAssertNotEqual(try parse("fachuan://new-chat?q=\(over)"), .newChat)
        XCTAssertNotEqual(try parse("fachuan://new-chat?q=\(over)"), .newChatPrefill(String(over.prefix(FachuanDeepLink.maxPrefillLength))))
    }
}
