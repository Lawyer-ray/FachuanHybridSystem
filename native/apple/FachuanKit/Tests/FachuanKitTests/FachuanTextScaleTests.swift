import SwiftUI
import XCTest
@testable import FachuanKitUI

/// 字号体系 B0 地基：8 档令牌 × 应用内单一乘数（`fachuan.textScale` 默认 1.0，0.9–1.6 / 步进 0.1）。
final class FachuanTextScaleTests: XCTestCase {
    func testConstantsAndEightTypeTokens() {
        XCTAssertEqual(FachuanTextScale.defaultValue, 1.0)
        XCTAssertEqual(FachuanTextScale.range, 0.9...1.6)
        XCTAssertEqual(FachuanTextScale.clampRange, 0.85...1.65)
        XCTAssertEqual(FachuanTextScale.step, 0.1)
        // 8 档封闭集合，B0 不改基值。
        let styles: [FachuanTypeStyle] = [.micro, .meta, .small, .body, .lead, .title, .display, .hero]
        XCTAssertEqual(styles.map(\.baseSize), [10, 11, 12, 13, 14, 18, 21, 26])
        XCTAssertEqual(FachuanTextScale.percent(FachuanTextScale.defaultValue), 100)
        XCTAssertTrue(FachuanTextScale.isDefault(1.0))
        XCTAssertFalse(FachuanTextScale.isDefault(1.1))
    }

    func testClampAndBounds() {
        XCTAssertEqual(FachuanTextScale.clamped(0.5), 0.85)
        XCTAssertEqual(FachuanTextScale.clamped(2.0), 1.65)
        XCTAssertEqual(FachuanTextScale.clamped(.nan), 1.0)
        XCTAssertEqual(FachuanTextScale.clamped(.infinity), 1.0)
        XCTAssertEqual(FachuanTextScale.clamped(1.0), 1.0)
        XCTAssertEqual(FachuanTextScale.clamped(1.6), 1.6)
    }

    func testSteppedSnapsToGridAndClamps() {
        XCTAssertEqual(FachuanTextScale.stepped(1.0, by: 0.1), 1.1, accuracy: 1e-9)
        XCTAssertEqual(FachuanTextScale.stepped(1.6, by: 0.1), 1.6, accuracy: 1e-9)
        XCTAssertEqual(FachuanTextScale.stepped(0.9, by: -0.1), 0.9, accuracy: 1e-9)
        XCTAssertEqual(FachuanTextScale.stepped(1.23, by: 0.1), 1.3, accuracy: 1e-9)
        XCTAssertEqual(FachuanTextScale.stepped(1.0, by: -0.1), 0.9, accuracy: 1e-9)
        // 从默认值连按到上界：恰好停在 1.6（7 步）。
        var value: CGFloat = 1.0
        for _ in 0..<10 { value = FachuanTextScale.stepped(value, by: 0.1) }
        XCTAssertEqual(value, 1.6, accuracy: 1e-9)
        // 从默认值连按到下界：恰好停在 0.9。
        value = 1.0
        for _ in 0..<10 { value = FachuanTextScale.stepped(value, by: -0.1) }
        XCTAssertEqual(value, 0.9, accuracy: 1e-9)
    }

    func testEnvironmentKeyDefaultsToOneAndRoundTrips() {
        var values = EnvironmentValues()
        XCTAssertEqual(values.fachuanTextScale, 1.0)
        values.fachuanTextScale = 1.4
        XCTAssertEqual(values.fachuanTextScale, 1.4)
    }

    func testClampedEnvironmentScaleIsAlwaysFinite() {
        // 注入修饰器内部同样走 clamp（防 NaN / 越界持久化值）。
        XCTAssertEqual(FachuanTextScale.clamped(CGFloat.nan), 1.0)
        XCTAssertEqual(FachuanTextScale.clamped(9), 1.65)
    }
}
