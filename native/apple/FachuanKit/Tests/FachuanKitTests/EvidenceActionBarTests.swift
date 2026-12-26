import XCTest
@testable import FachuanKit
@testable import FachuanKitUI

final class EvidenceActionBarTests: XCTestCase {
    private let sampleQuote = SelectionQuote(
        kind: "contract",
        ownerId: 7,
        subpath: "1-一审/示例采购合同.pdf",
        name: "示例采购合同.pdf",
        text: "第十二条 示例条款"
    )

    @MainActor
    func testActionTitlesSharedWithEvidenceView() {
        XCTAssertEqual(EvidenceView.quoteActionTitle, "引用此段")
        XCTAssertEqual(EvidenceView.insertExcerptActionTitle, "作为文字摘录插入")
        XCTAssertEqual(EvidenceView.copyActionTitle, "复制")
        XCTAssertEqual(EvidenceView.quoteActionTitle, EvidenceActionBar.quoteActionTitle)
        XCTAssertEqual(EvidenceView.insertExcerptActionTitle, EvidenceActionBar.insertExcerptActionTitle)
        XCTAssertEqual(EvidenceView.copyActionTitle, EvidenceActionBar.copyActionTitle)
    }

    func testAvailabilityRequiresQuoteExcerptAndHandlers() {
        let all = EvidenceActionAvailability(
            quote: sampleQuote,
            excerpt: "  第十二条 示例条款 \n",
            hasQuoteHandler: true,
            hasInsertExcerptHandler: true,
            hasCopyHandler: true
        )
        XCTAssertTrue(all.canQuote)
        XCTAssertTrue(all.canInsertExcerpt)
        XCTAssertTrue(all.canCopy)

        let noQuote = EvidenceActionAvailability(
            quote: nil,
            excerpt: "第十二条 示例条款",
            hasQuoteHandler: true,
            hasInsertExcerptHandler: true,
            hasCopyHandler: true
        )
        XCTAssertFalse(noQuote.canQuote)
        XCTAssertTrue(noQuote.canInsertExcerpt)
        XCTAssertTrue(noQuote.canCopy)

        let blankExcerpt = EvidenceActionAvailability(
            quote: sampleQuote,
            excerpt: " \n\t ",
            hasQuoteHandler: true,
            hasInsertExcerptHandler: true,
            hasCopyHandler: true
        )
        XCTAssertTrue(blankExcerpt.canQuote)
        XCTAssertFalse(blankExcerpt.canInsertExcerpt)
        XCTAssertFalse(blankExcerpt.canCopy)

        let noHandlers = EvidenceActionAvailability(
            quote: sampleQuote,
            excerpt: "第十二条 示例条款",
            hasQuoteHandler: false,
            hasInsertExcerptHandler: false,
            hasCopyHandler: false
        )
        XCTAssertFalse(noHandlers.canQuote)
        XCTAssertFalse(noHandlers.canInsertExcerpt)
        XCTAssertFalse(noHandlers.canCopy)
    }

    func testRelativeDateTimeGradingWithInjectedNow() {
        let now = Date(timeIntervalSince1970: 1_797_761_100) // 2026-12-20T10:05:00Z
        let zh = Locale(identifier: "zh_CN")
        let shanghai = TimeZone(identifier: "Asia/Shanghai")!

        XCTAssertEqual(
            fachuanRelativeDateTime(now.addingTimeInterval(-30), now: now, locale: zh, timeZone: shanghai),
            "刚刚"
        )
        XCTAssertEqual(
            fachuanRelativeDateTime(now.addingTimeInterval(30), now: now, locale: zh, timeZone: shanghai),
            "刚刚"
        )

        let fiveMinutes = fachuanRelativeDateTime(now.addingTimeInterval(-300), now: now, locale: zh, timeZone: shanghai)
        XCTAssertTrue(fiveMinutes.contains("5"), "实际输出：\(fiveMinutes)")
        XCTAssertTrue(fiveMinutes.contains("分"), "实际输出：\(fiveMinutes)")

        let fiveHours = fachuanRelativeDateTime(now.addingTimeInterval(-5 * 3600), now: now, locale: zh, timeZone: shanghai)
        XCTAssertTrue(fiveHours.contains("5"), "实际输出：\(fiveHours)")
        XCTAssertTrue(fiveHours.contains("小时"), "实际输出：\(fiveHours)")

        // >=24 小时回退绝对时间（不出现「前」这类相对措辞）。
        let twoDays = fachuanRelativeDateTime(now.addingTimeInterval(-2 * 86_400), now: now, locale: zh, timeZone: shanghai)
        XCTAssertFalse(twoDays.contains("前"), "实际输出：\(twoDays)")
        XCTAssertTrue(twoDays.contains("2026"), "实际输出：\(twoDays)")

        // 明显未来时间（>60s）也回退绝对时间，不显示「N分钟后」。
        let future = fachuanRelativeDateTime(now.addingTimeInterval(300), now: now, locale: zh, timeZone: shanghai)
        XCTAssertFalse(future.contains("后"), "实际输出：\(future)")
        XCTAssertTrue(future.contains("2026"), "实际输出：\(future)")
    }

    func testRelativeDateTimeFollowsLocaleAndAbsoluteHasClock() {
        let now = Date(timeIntervalSince1970: 1_797_761_100)
        let zh = Locale(identifier: "zh_CN")
        let en = Locale(identifier: "en_US")
        let shanghai = TimeZone(identifier: "Asia/Shanghai")!

        let absoluteZh = fachuanAbsoluteDateTime(now, locale: zh, timeZone: shanghai)
        XCTAssertTrue(absoluteZh.contains("2026"), "实际输出：\(absoluteZh)")
        XCTAssertTrue(absoluteZh.contains(":"), "实际输出：\(absoluteZh)")

        let absoluteEn = fachuanAbsoluteDateTime(now, locale: en, timeZone: shanghai)
        XCTAssertTrue(absoluteEn.contains("2026"), "实际输出：\(absoluteEn)")
        XCTAssertNotEqual(absoluteZh, absoluteEn)

        let enRelative = fachuanRelativeDateTime(now.addingTimeInterval(-300), now: now, locale: en, timeZone: shanghai)
        XCTAssertNotEqual(enRelative, "刚刚")
    }
}
