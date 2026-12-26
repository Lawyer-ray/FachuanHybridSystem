import SwiftUI
import XCTest
@testable import FachuanKit
@testable import FachuanKitUI

/// 菜单栏工作台对比度门禁（WCAG 2.1 SC 1.4.3 AA）：`MenuBarPalette` 是渲染真源，
/// 断言 10–11pt 小字令牌 `fgSubtle` / `fgMuted` / `accentText` 对主要表面 ≥ 4.5。
/// 表面取半透明填充前的基色 hex（不透明）作保守下界：亮色实际底色更浅、暗色实际底色更暗，
/// 对比度只会更高（见 `QUALITY.md` §5）。
final class MenuBarContrastTests: XCTestCase {
    private let textThreshold = WCAGContrast.textThreshold

    private struct Surface {
        let name: String
        let light: UInt32
        let dark: UInt32
    }

    private let surfaces: [Surface] = [
        Surface(name: "cardFill", light: MenuBarPalette.cardFillLight, dark: MenuBarPalette.cardFillDark),
        Surface(name: "cardFillStrong", light: MenuBarPalette.cardFillStrongLight, dark: MenuBarPalette.cardFillStrongDark),
        Surface(name: "headFill", light: MenuBarPalette.headFillLight, dark: MenuBarPalette.headFillDark),
        Surface(name: "surfaceFill", light: MenuBarPalette.surfaceFillLight, dark: MenuBarPalette.surfaceFillDark),
        Surface(name: "surfaceHover", light: MenuBarPalette.surfaceHoverLight, dark: MenuBarPalette.surfaceHoverDark),
        Surface(name: "surfaceActive", light: MenuBarPalette.surfaceActiveLight, dark: MenuBarPalette.surfaceActiveDark),
        Surface(name: "inputFill", light: MenuBarPalette.inputFillLight, dark: MenuBarPalette.inputFillDark),
    ]

    private func assertContrast(
        _ name: String,
        light: UInt32,
        dark: UInt32,
        threshold: Double? = nil,
        file: StaticString = #filePath,
        line: UInt = #line
    ) {
        let required = threshold ?? textThreshold
        for surface in surfaces {
            let l = WCAGContrast.ratio(light, surface.light)
            let d = WCAGContrast.ratio(dark, surface.dark)
            XCTAssertGreaterThanOrEqual(
                l, required,
                "\(name) on \(surface.name) [light] = \(String(format: "%.2f", l)) < \(required)",
                file: file, line: line
            )
            XCTAssertGreaterThanOrEqual(
                d, required,
                "\(name) on \(surface.name) [dark] = \(String(format: "%.2f", d)) < \(required)",
                file: file, line: line
            )
        }
    }

    func testForegroundTokensMeetWCAGAAOnAllMenuBarSurfaces() {
        assertContrast("fg", light: MenuBarPalette.fgLight, dark: MenuBarPalette.fgDark)
        assertContrast("fgMuted", light: MenuBarPalette.fgMutedLight, dark: MenuBarPalette.fgMutedDark)
    }

    /// 原亮色 #708394 对白 3.92 / 对 surfaceFill 3.43、原暗色 #728894 对 surfaceFill 3.85 / surfaceActive 2.74。
    func testSubtleTokenMeetsWCAGAAOnAllMenuBarSurfaces() {
        assertContrast("fgSubtle", light: MenuBarPalette.fgSubtleLight, dark: MenuBarPalette.fgSubtleDark)
    }

    func testAccentTextMeetsWCAGAAOnAllMenuBarSurfacesForEveryFlavor() {
        for flavor in MenuBarFlavor.allCases {
            assertContrast(
                "accentText[\(flavor.rawValue)]",
                light: MenuBarPalette.accentTextHex(for: flavor, dark: false),
                dark: MenuBarPalette.accentTextHex(for: flavor, dark: true)
            )
        }
    }

    func testAccentTextMeetsWCAGAAOnAccentSoftBackgrounds() {
        for flavor in MenuBarFlavor.allCases {
            let theme = MenuBarTheme(flavor: flavor)
            for scheme: ColorScheme in [.light, .dark] {
                let base = scheme == .dark ? MenuBarPalette.surfaceFillDark : MenuBarPalette.cardFillLight
                let background = composite(
                    foreground: theme.accentSoftHex(for: scheme),
                    over: base,
                    alpha: theme.accentSoftOpacity(for: scheme)
                )
                let foreground = MenuBarPalette.accentTextHex(for: flavor, dark: scheme == .dark)
                let ratio = WCAGContrast.ratio(foreground, background)
                XCTAssertGreaterThanOrEqual(
                    ratio, textThreshold,
                    "accentText[\(flavor.rawValue)] on accentSoft [\(scheme == .dark ? "dark" : "light")] = \(String(format: "%.2f", ratio)) < \(textThreshold)"
                )
            }
        }
    }

    /// 回归说明：旧 `fgSubtle` 两态在白/暗主要表面上确实跌破 AA，避免以后回退到同亮度区间。
    func testLegacySubtleHexesRemainDocumentedBelowAA() {
        XCTAssertLessThan(WCAGContrast.ratio(0x708394, 0xFFFFFF), textThreshold)
        XCTAssertLessThan(WCAGContrast.ratio(0x728894, MenuBarPalette.surfaceFillDark), textThreshold)
    }

    private func composite(foreground: UInt32, over background: UInt32, alpha: Double) -> UInt32 {
        func blend(_ shift: UInt32) -> UInt32 {
            let fg = Double((foreground >> shift) & 0xFF)
            let bg = Double((background >> shift) & 0xFF)
            return UInt32((fg * alpha + bg * (1 - alpha)).rounded())
        }
        return (blend(16) << 16) | (blend(8) << 8) | blend(0)
    }
}
