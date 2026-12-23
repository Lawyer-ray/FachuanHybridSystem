import XCTest
import Foundation
@testable import FachuanKit
@testable import FachuanKitUI

final class FachuanRelativeTimeTests: XCTestCase {
    private let now = Date(timeIntervalSince1970: 1_797_761_100) // 2026-12-20T10:05:00Z
    private let zh = Locale(identifier: "zh_CN")
    private var shanghai: TimeZone { TimeZone(identifier: "Asia/Shanghai")! }

    func testRelativeDateDelegatesToRelativeDateTimeAtEveryThreshold() {
        let iso = ISO8601DateFormatter()
        iso.formatOptions = [.withInternetDateTime]
        let offsets: [TimeInterval] = [-59, -60, -300, -5 * 3600, -86_399, -86_400, -2 * 86_400, 59, 60, 61, 300]
        for offset in offsets {
            let date = now.addingTimeInterval(offset)
            XCTAssertEqual(
                fachuanRelativeDate(iso.string(from: date), now: now, locale: zh, timeZone: shanghai),
                fachuanRelativeDateTime(date, now: now, locale: zh, timeZone: shanghai),
                "字符串版必须与 Date 版同一阈值/同一输出，offset=\(offset)"
            )
        }
    }

    func testRelativeDateTimeUsesSingleThresholdSet() {
        XCTAssertEqual(fachuanRelativeDateTime(now.addingTimeInterval(-59), now: now, locale: zh, timeZone: shanghai), "刚刚")
        XCTAssertEqual(fachuanRelativeDateTime(now.addingTimeInterval(59), now: now, locale: zh, timeZone: shanghai), "刚刚")
        XCTAssertNotEqual(fachuanRelativeDateTime(now.addingTimeInterval(-60), now: now, locale: zh, timeZone: shanghai), "刚刚")
        let twoDays = fachuanRelativeDateTime(now.addingTimeInterval(-2 * 86_400), now: now, locale: zh, timeZone: shanghai)
        XCTAssertFalse(twoDays.contains("前"), "实际输出：\(twoDays)")
        XCTAssertTrue(twoDays.contains("2026"), "实际输出：\(twoDays)")
    }

    func testRelativeDateHandlesJustNowRelativeAndFallbacks() {
        XCTAssertEqual(
            fachuanRelativeDate("2026-12-20T10:04:50Z", now: now, locale: zh, timeZone: shanghai),
            "刚刚"
        )
        let fiveMinutes = fachuanRelativeDate("2026-12-20T10:00:00Z", now: now, locale: zh, timeZone: shanghai)
        XCTAssertTrue(fiveMinutes.contains("5"), "实际输出：\(fiveMinutes)")
        XCTAssertTrue(fiveMinutes.contains("分"), "实际输出：\(fiveMinutes)")
        let fiveHours = fachuanRelativeDate("2026-12-20T05:00:00Z", now: now, locale: zh, timeZone: shanghai)
        XCTAssertTrue(fiveHours.contains("5"), "实际输出：\(fiveHours)")
        XCTAssertTrue(fiveHours.contains("小时"), "实际输出：\(fiveHours)")
        let oldDate = fachuanRelativeDate("2025-06-15T12:00:00Z", now: now, locale: zh, timeZone: shanghai)
        XCTAssertTrue(oldDate.contains("2025"), "实际输出：\(oldDate)")
        XCTAssertFalse(oldDate.contains("前"), "实际输出：\(oldDate)")
        let future = fachuanRelativeDate("2026-12-20T10:10:00Z", now: now, locale: zh, timeZone: shanghai)
        XCTAssertTrue(future.contains("2026"), "实际输出：\(future)")
        XCTAssertFalse(future.contains("后"), "实际输出：\(future)")
        XCTAssertEqual(fachuanRelativeDate("1797761100", now: now, locale: zh, timeZone: shanghai), "刚刚")
        XCTAssertEqual(fachuanRelativeDate("", now: now), "")
        XCTAssertEqual(fachuanRelativeDate("not-a-date", now: now), "not-a-date")
        XCTAssertEqual(fachuanRelativeDate("not-a-date-but-too-long", now: now), "not-a-date-but-t")
        let absolute = fachuanAbsoluteDate("2026-12-20T10:00:00Z")
        XCTAssertEqual(absolute.count, 16)
        XCTAssertTrue(absolute.contains(":"))
        XCTAssertEqual(fachuanAbsoluteDate("not-a-date"), "not-a-date")
        XCTAssertEqual(fachuanAbsoluteDate(""), "")
    }
}
