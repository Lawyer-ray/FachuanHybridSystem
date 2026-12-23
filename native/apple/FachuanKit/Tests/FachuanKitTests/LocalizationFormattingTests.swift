import XCTest
import Foundation
@testable import FachuanKitUI

/// 固定 locale / 时区锁住展示层 `Date.FormatStyle` 的契约：
/// 解析仍走 `en_US_POSIX`，展示随 locale（中文 24 小时制、英文 12 小时制，日期格式随 locale）。
final class LocalizationFormattingTests: XCTestCase {
    private let shanghai = TimeZone(identifier: "Asia/Shanghai")!
    private let zh = Locale(identifier: "zh_CN")
    private let en = Locale(identifier: "en_US")
    /// 2025-12-23 15:04:05 +08:00
    private let reference = Date(timeIntervalSince1970: 1_766_473_445)

    private func iso(_ date: Date) -> String {
        let formatter = ISO8601DateFormatter()
        formatter.timeZone = shanghai
        formatter.formatOptions = [.withInternetDateTime]
        return formatter.string(from: date)
    }

    // MARK: - fachuanShortDate

    func testShortDateTodayShowsTimeOnly() {
        let raw = iso(reference)
        let zhOut = fachuanShortDate(raw, now: reference, locale: zh, timeZone: shanghai)
        XCTAssertEqual(zhOut, "15:04")
        XCTAssertFalse(zhOut.contains("12月"), zhOut)

        let enOut = fachuanShortDate(raw, now: reference, locale: en, timeZone: shanghai)
        XCTAssertTrue(enOut.contains("3:04"), enOut)
        XCTAssertTrue(enOut.contains("PM"), enOut)
        XCTAssertNotEqual(zhOut, enOut)
    }

    func testShortDateSameYearShowsMonthAndDay() {
        let date = reference.addingTimeInterval(-30 * 86_400) // 2025-11-23 15:04:05 +08:00
        let raw = iso(date)

        let zhOut = fachuanShortDate(raw, now: reference, locale: zh, timeZone: shanghai)
        XCTAssertTrue(zhOut.contains("11月"), zhOut)
        XCTAssertTrue(zhOut.contains("23"), zhOut)
        XCTAssertFalse(zhOut.contains("2025"), zhOut)
        XCTAssertFalse(zhOut.contains("年"), zhOut)

        let enOut = fachuanShortDate(raw, now: reference, locale: en, timeZone: shanghai)
        XCTAssertTrue(enOut.contains("Nov"), enOut)
        XCTAssertTrue(enOut.contains("23"), enOut)
        XCTAssertFalse(enOut.contains("2025"), enOut)
        XCTAssertNotEqual(zhOut, enOut)
    }

    func testShortDatePreviousYearIncludesYear() {
        // 2023-11-15 06:13:20 +08:00
        let date = Date(timeIntervalSince1970: 1_700_000_000)
        let raw = iso(date)

        let zhOut = fachuanShortDate(raw, now: reference, locale: zh, timeZone: shanghai)
        XCTAssertTrue(zhOut.contains("2023年"), zhOut)
        XCTAssertTrue(zhOut.contains("11月"), zhOut)
        XCTAssertTrue(zhOut.contains("15日"), zhOut)

        let enOut = fachuanShortDate(raw, now: reference, locale: en, timeZone: shanghai)
        XCTAssertTrue(enOut.contains("2023"), enOut)
        XCTAssertTrue(enOut.contains("Nov"), enOut)
        XCTAssertTrue(enOut.contains("15"), enOut)
        XCTAssertNotEqual(zhOut, enOut)
    }

    func testShortDateSameDayBoundaryUsesInjectedTimeZone() {
        // now = 2025-12-23 23:30 +08:00
        let now = reference.addingTimeInterval(8 * 3600 + 25 * 60 + 55)
        let sameDay = iso(Date(timeIntervalSince1970: 1_766_421_000)) // 2025-12-23 00:30:00 +08:00
        let previousDay = iso(Date(timeIntervalSince1970: 1_766_385_000)) // 2025-12-22 14:30:00 +08:00

        XCTAssertEqual(fachuanShortDate(sameDay, now: now, locale: zh, timeZone: shanghai), "00:30")
        let previous = fachuanShortDate(previousDay, now: now, locale: zh, timeZone: shanghai)
        XCTAssertTrue(previous.contains("12月"), previous)
        XCTAssertTrue(previous.contains("22"), previous)
    }

    func testShortDateKeepsEnUSPOSIXParsing() {
        // 无时区后缀的串按历史行为用 GMT 0 解析：15:04:05Z → 上海 23:04
        let out = fachuanShortDate(
            "2025-12-23 15:04:05",
            now: reference,
            locale: zh,
            timeZone: shanghai
        )
        XCTAssertEqual(out, "23:04")
    }

    func testShortDateUnparseableFallsBackToTrimmedRaw() {
        XCTAssertEqual(fachuanShortDate("", now: reference, locale: zh, timeZone: shanghai), "")
        XCTAssertEqual(fachuanShortDate("  abc  ", now: reference, locale: zh, timeZone: shanghai), "abc")
        let long = "0123456789abcdefghij"
        XCTAssertEqual(
            fachuanShortDate(long, now: reference, locale: zh, timeZone: shanghai),
            String(long.prefix(16))
        )
    }

    // MARK: - fachuanClock

    func testClockUsesLocaleAwareHourCycle() {
        XCTAssertEqual(fachuanClock(reference, locale: zh, timeZone: shanghai), "15:04")
        let enOut = fachuanClock(reference, locale: en, timeZone: shanghai)
        XCTAssertTrue(enOut.contains("3:04"), enOut)
        XCTAssertTrue(enOut.contains("PM"), enOut)
        XCTAssertEqual(fachuanClock(nil, locale: zh, timeZone: shanghai), "")
    }
}
