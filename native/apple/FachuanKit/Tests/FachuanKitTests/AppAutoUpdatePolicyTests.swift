import XCTest
@testable import FachuanKit

/// AUDIT P3-1：`AppAutoUpdatePolicy.shouldCheck` 24h 节流边界（纯函数，离线）。
final class AppAutoUpdatePolicyTests: XCTestCase {
    private let now = Date(timeIntervalSince1970: 1_767_225_600)

    func testNeverCheckedIsDueWhenEnabled() {
        XCTAssertTrue(
            AppAutoUpdatePolicy.shouldCheck(now: now, lastCheckAt: nil, autoCheckUpdates: true),
            "从未检查（nil）且开关开启 → 允许立即检查"
        )
    }

    func testDisabledSwitchNeverChecksEvenWhenNeverChecked() {
        XCTAssertFalse(
            AppAutoUpdatePolicy.shouldCheck(now: now, lastCheckAt: nil, autoCheckUpdates: false),
            "开关关闭 → 永不自动检查（即使从未检查）"
        )
        XCTAssertFalse(
            AppAutoUpdatePolicy.shouldCheck(
                now: now,
                lastCheckAt: now.addingTimeInterval(-72 * 3600),
                autoCheckUpdates: false
            )
        )
    }

    func testThrottleBoundaries() {
        XCTAssertFalse(
            AppAutoUpdatePolicy.shouldCheck(
                now: now,
                lastCheckAt: now.addingTimeInterval(-23 * 3600),
                autoCheckUpdates: true
            ),
            "23h 未满 24h → 跳过"
        )
        XCTAssertFalse(
            AppAutoUpdatePolicy.shouldCheck(
                now: now,
                lastCheckAt: now.addingTimeInterval(-(24 * 3600) + 1),
                autoCheckUpdates: true
            ),
            "差 1 秒满 24h → 跳过"
        )
        XCTAssertTrue(
            AppAutoUpdatePolicy.shouldCheck(
                now: now,
                lastCheckAt: now.addingTimeInterval(-24 * 3600),
                autoCheckUpdates: true
            ),
            "恰好 24h → 允许检查（边界含等于）"
        )
        XCTAssertTrue(
            AppAutoUpdatePolicy.shouldCheck(
                now: now,
                lastCheckAt: now.addingTimeInterval(-25 * 3600),
                autoCheckUpdates: true
            ),
            "超过 24h → 允许检查"
        )
        XCTAssertEqual(AppAutoUpdatePolicy.minimumInterval, 24 * 60 * 60)
    }

    func testFutureLastCheckIsSkipped() {
        XCTAssertFalse(
            AppAutoUpdatePolicy.shouldCheck(
                now: now,
                lastCheckAt: now.addingTimeInterval(3600),
                autoCheckUpdates: true
            ),
            "上次检查晚于当前时间（时钟回拨）→ 保守跳过"
        )
    }

    func testInvalidNowIsSkippedAndCorruptLastCheckTreatedAsNeverChecked() {
        let nan = Date(timeIntervalSinceReferenceDate: .nan)
        let inf = Date(timeIntervalSinceReferenceDate: .infinity)
        XCTAssertFalse(
            AppAutoUpdatePolicy.shouldCheck(now: nan, lastCheckAt: nil, autoCheckUpdates: true),
            "now 非法（NaN）→ 保守跳过"
        )
        XCTAssertFalse(
            AppAutoUpdatePolicy.shouldCheck(now: inf, lastCheckAt: nil, autoCheckUpdates: true),
            "now 非法（+∞）→ 保守跳过"
        )
        XCTAssertTrue(
            AppAutoUpdatePolicy.shouldCheck(now: now, lastCheckAt: nan, autoCheckUpdates: true),
            "损坏的上次时间按从未检查处理，允许检查并覆盖"
        )
        XCTAssertTrue(
            AppAutoUpdatePolicy.shouldCheck(now: now, lastCheckAt: inf, autoCheckUpdates: true),
            "损坏的上次时间（+∞）按从未检查处理，允许检查并覆盖"
        )
    }
}
