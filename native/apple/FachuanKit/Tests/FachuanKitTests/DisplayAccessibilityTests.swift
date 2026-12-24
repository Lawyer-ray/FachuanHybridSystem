import XCTest
@testable import FachuanKitUI
#if os(macOS)
import AppKit
#endif

/// W23-02 Wave 2：系统外观 / Reduce Transparency / Increase Contrast 的纯值门禁。
final class DisplayAccessibilityTests: XCTestCase {
    func testDefaultsAreAllOff() {
        let options = DisplayAccessibilityOptions()
        XCTAssertFalse(options.increaseContrast)
        XCTAssertFalse(options.reduceTransparency)
        XCTAssertFalse(options.differentiateWithoutColor)
    }

    func testDefaultChromeUsesMaterialAndRegularBorder() {
        let plan = FachuanMaterial.panelChrome(reduceTransparency: false, increaseContrast: false)
        XCTAssertTrue(plan.usesMaterial)
        XCTAssertEqual(plan.borderWidth, 1)
        XCTAssertEqual(plan.borderOpacity, 0.8, accuracy: 0.0001)
        XCTAssertFalse(plan.usesStrongBorder)
    }

    /// Reduce Transparency：浮窗必须退回不透明实色，不能让 `.ultraThinMaterial` 继续透底。
    func testReduceTransparencyForcesOpaqueChrome() {
        let plan = FachuanMaterial.panelChrome(reduceTransparency: true, increaseContrast: false)
        XCTAssertFalse(plan.usesMaterial)
        XCTAssertEqual(plan.borderWidth, 1)
    }

    /// Increase Contrast：描边加粗到 1.5pt、去 alpha 并切到过检的 borderStrong。
    func testIncreaseContrastThickensAndStrengthensBorder() {
        let plan = FachuanMaterial.panelChrome(reduceTransparency: false, increaseContrast: true)
        XCTAssertTrue(plan.usesMaterial)
        XCTAssertEqual(plan.borderWidth, 1.5)
        XCTAssertEqual(plan.borderOpacity, 1.0, accuracy: 0.0001)
        XCTAssertTrue(plan.usesStrongBorder)
    }

    func testBothAccessibilityFlagsTogether() {
        let plan = FachuanMaterial.panelChrome(reduceTransparency: true, increaseContrast: true)
        XCTAssertFalse(plan.usesMaterial)
        XCTAssertEqual(plan.borderWidth, 1.5)
        XCTAssertTrue(plan.usesStrongBorder)
    }

    #if os(macOS)
    /// 手动浅/深覆盖保留高对比外观变体；system 永远返回 nil（跟随系统）。
    func testAppearanceNameMappingKeepsHighContrastVariants() {
        XCTAssertEqual(FachuanSystemAppearance.name(for: "light", increaseContrast: false), .aqua)
        XCTAssertEqual(
            FachuanSystemAppearance.name(for: "light", increaseContrast: true),
            .accessibilityHighContrastAqua
        )
        XCTAssertEqual(FachuanSystemAppearance.name(for: "dark", increaseContrast: false), .darkAqua)
        XCTAssertEqual(
            FachuanSystemAppearance.name(for: "dark", increaseContrast: true),
            .accessibilityHighContrastDarkAqua
        )
        XCTAssertNil(FachuanSystemAppearance.name(for: "system", increaseContrast: false))
        XCTAssertNil(FachuanSystemAppearance.name(for: "system", increaseContrast: true))
    }

    /// 系统强调色解析不假设 sRGB 色空间，结果必须可转成 sRGB。
    func testSystemAccentResolvesToSRGB() {
        let color = FachuanSystemAccent.resolvedColor(for: NSAppearance(named: .aqua))
        XCTAssertNotNil(color.usingColorSpace(.sRGB))
    }
    #endif
}
