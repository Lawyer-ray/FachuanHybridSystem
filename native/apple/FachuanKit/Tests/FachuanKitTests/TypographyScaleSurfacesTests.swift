import XCTest
@testable import FachuanKitUI

/// 07-TYPOGRAPHY-SCALE-POLISH：三域分层缩放纯函数与阅读排版回归。
final class TypographyScaleSurfacesTests: XCTestCase {
    // MARK: - 1. Chrome 域阻尼与封顶

    func testChromeScaleDampingClampsAndFullUI() {
        XCTAssertEqual(FachuanChromeScale.resolved(1.0), 1.0, accuracy: 0.0001)
        XCTAssertEqual(FachuanChromeScale.resolved(0.9), 0.975, accuracy: 0.0001)
        XCTAssertEqual(FachuanChromeScale.resolved(1.4), 1.10, accuracy: 0.0001)
        XCTAssertEqual(FachuanChromeScale.resolved(1.6), 1.15, accuracy: 0.0001)
        XCTAssertEqual(FachuanChromeScale.resolved(.nan), 1.0, accuracy: 0.0001, "NaN 回退默认 1.0")
        XCTAssertEqual(FachuanChromeScale.resolved(1.4, fullUI: true), 1.4, accuracy: 0.0001)
        XCTAssertEqual(FachuanChromeScale.resolved(1.6, fullUI: true), 1.6, accuracy: 0.0001)
    }

    // MARK: - 2. Metadata 域阻尼与封顶

    func testMetadataScaleDampingClampsAndFullUI() {
        XCTAssertEqual(FachuanMetadataScale.resolved(1.0), 1.0, accuracy: 0.0001)
        XCTAssertEqual(FachuanMetadataScale.resolved(0.9), 0.985, accuracy: 0.0001)
        XCTAssertEqual(FachuanMetadataScale.resolved(1.4), 1.06, accuracy: 0.0001)
        XCTAssertEqual(FachuanMetadataScale.resolved(1.6), 1.08, accuracy: 0.0001)
        XCTAssertEqual(FachuanMetadataScale.resolved(.nan), 1.0, accuracy: 0.0001)
        XCTAssertEqual(FachuanMetadataScale.resolved(1.4, fullUI: true), 1.4, accuracy: 0.0001)
        XCTAssertEqual(FachuanMetadataScale.resolved(1.6, fullUI: true), 1.6, accuracy: 0.0001)
    }

    // MARK: - 3. 阅读排版行距/段距/列宽

    func testReadingTypographyKeepsBaselineAtOneAndExpandsAtLargeScale() {
        XCTAssertEqual(FachuanReadingTypography.lineSpacing(bodySize: 13), 4)
        XCTAssertEqual(FachuanReadingTypography.paragraphSpacing(bodySize: 13), 6)
        XCTAssertEqual(FachuanReadingTypography.readingColumnWidth(base: 780, textScale: 1.0), 780)

        let size14 = FachuanType.scaledSize(.body, textScale: 1.4)
        XCTAssertGreaterThan(size14, 13.5)
        XCTAssertGreaterThan(FachuanReadingTypography.lineSpacing(bodySize: size14), 4)
        XCTAssertGreaterThan(FachuanReadingTypography.paragraphSpacing(bodySize: size14), 6)

        let wide = FachuanReadingTypography.readingColumnWidth(base: 780, textScale: 1.4)
        XCTAssertGreaterThan(wide, 780)
        XCTAssertLessThanOrEqual(wide, 960)
        XCTAssertEqual(FachuanReadingTypography.readingColumnWidth(base: 780, textScale: 1.6), 960, "宽屏列宽封顶 960")
        XCTAssertEqual(FachuanReadingTypography.readingColumnWidth(base: 780, textScale: .nan), 780)
    }

    // MARK: - 4. 既有字号测试保护的根契约未回退

    func testChromeNeverExceedsMetadataOrContentAtLargeScale() {
        for scale in stride(from: 0.9, through: 1.6, by: 0.1) {
            let content = FachuanTextScale.clamped(scale)
            let chrome = FachuanChromeScale.resolved(scale)
            let meta = FachuanMetadataScale.resolved(scale)
            if scale >= 1.0 {
                XCTAssertLessThanOrEqual(meta, chrome + 0.0001, "≥1.0 时 metadata 不应超过 chrome @\(scale)")
                XCTAssertLessThanOrEqual(chrome, content + 0.0001, "≥1.0 时 chrome 不应超过正文 @\(scale)")
            } else {
                XCTAssertLessThanOrEqual(chrome, 1.0 + 0.0001, "<1.0 时 chrome 不应超过 1.0 @\(scale)")
                XCTAssertGreaterThanOrEqual(chrome, content - 0.0001, "<1.0 时 chrome 不应小于正文 @\(scale)")
            }
        }
    }
}
