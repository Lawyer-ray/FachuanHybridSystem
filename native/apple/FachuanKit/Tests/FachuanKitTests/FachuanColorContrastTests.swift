import XCTest
@testable import FachuanKitUI

/// WCAG 2.1 对比度门禁：断言 `FachuanPalette` 的 hex 值（与 `FachuanColor` 渲染同一份，避免常量抄两份）。
/// 阈值：正文 4.5:1（SC 1.4.3 AA，仓内字号 10–14pt 全属小字）；非文本控件描边 3:1（SC 1.4.11）。
final class FachuanColorContrastTests: XCTestCase {
    private let textThreshold = WCAGContrast.textThreshold        // 4.5
    private let nonTextThreshold = WCAGContrast.nonTextThreshold  // 3.0

    /// 文本 token 可能落在的 6 个底色（亮/暗各算一遍）。
    private var textSurfaces: [(String, FachuanHexPair)] {
        [
            ("background", FachuanPalette.background),
            ("card", FachuanPalette.card),
            ("muted", FachuanPalette.muted),
            ("sidebar", FachuanPalette.sidebar),
            ("sidebarHover", FachuanPalette.sidebarHover),
            ("sidebarActive", FachuanPalette.sidebarActive),
        ]
    }

    private func assertTextPair(
        _ name: String,
        _ fg: FachuanHexPair,
        on surfaces: [(String, FachuanHexPair)],
        file: StaticString = #filePath,
        line: UInt = #line
    ) {
        for (surfaceName, bg) in surfaces {
            let l = WCAGContrast.ratio(fg.light, bg.light)
            let d = WCAGContrast.ratio(fg.dark, bg.dark)
            XCTAssertGreaterThanOrEqual(
                l, textThreshold,
                "\(name) on \(surfaceName) [light] = \(String(format: "%.2f", l)) < \(textThreshold)",
                file: file, line: line)
            XCTAssertGreaterThanOrEqual(
                d, textThreshold,
                "\(name) on \(surfaceName) [dark] = \(String(format: "%.2f", d)) < \(textThreshold)",
                file: file, line: line)
        }
    }

    // MARK: - 本次修正的 token

    /// 原 #71717A/#8C8C96 在 6 个底色上有 10/14 个状态 < 4.5；换色后应全过。
    func testMutedForegroundMeetsWCAGAAOnAllSurfaces() {
        assertTextPair("mutedForeground", FachuanPalette.mutedForeground, on: textSurfaces)
    }

    /// 原 #EF4444/#E05A5A 两态均挂；现复用 statusRedFg（red-700/red-400）。
    func testDestructiveTextMeetsWCAGAAOnAllSurfaces() {
        assertTextPair("destructive", FachuanPalette.destructive, on: textSurfaces)
    }

    /// 白字实底：改用独立 token `destructiveSolid`，不再让 destructive 一值两用。
    func testWhiteOnDestructiveSolidMeetsWCAGAA() {
        let l = WCAGContrast.ratio(FachuanPalette.white.light, FachuanPalette.destructiveSolid.light)
        let d = WCAGContrast.ratio(FachuanPalette.white.dark, FachuanPalette.destructiveSolid.dark)
        XCTAssertGreaterThanOrEqual(
            l, textThreshold,
            "white on destructiveSolid [light] = \(String(format: "%.2f", l)) < \(textThreshold)")
        XCTAssertGreaterThanOrEqual(
            d, textThreshold,
            "white on destructiveSolid [dark] = \(String(format: "%.2f", d)) < \(textThreshold)")
    }

    // MARK: - 非文本控件描边（SC 1.4.11）

    func testBorderStrongMeetsNonTextContrastOnAllSurfaces() {
        for (surfaceName, bg) in textSurfaces {
            let l = WCAGContrast.ratio(FachuanPalette.borderStrong.light, bg.light)
            let d = WCAGContrast.ratio(FachuanPalette.borderStrong.dark, bg.dark)
            XCTAssertGreaterThanOrEqual(
                l, nonTextThreshold,
                "borderStrong on \(surfaceName) [light] = \(String(format: "%.2f", l)) < \(nonTextThreshold)")
            XCTAssertGreaterThanOrEqual(
                d, nonTextThreshold,
                "borderStrong on \(surfaceName) [dark] = \(String(format: "%.2f", d)) < \(nonTextThreshold)")
        }
    }

    // MARK: - 回归护栏：既有主文字对 & 状态五色

    func testPrimaryTextPairsStillPass() {
        assertTextPair("foreground", FachuanPalette.foreground, on: textSurfaces)
        assertTextPair("cardForeground", FachuanPalette.cardForeground, on: [("card", FachuanPalette.card)])
        assertTextPair("primaryForeground", FachuanPalette.primaryForeground, on: [("primary", FachuanPalette.primary)])
    }

    func testStatusForegroundsMeetWCAGAAOnTheirBackgrounds() {
        let pairs: [(String, FachuanHexPair, FachuanHexPair)] = [
            ("statusGreenFg/statusGreenBg", FachuanPalette.statusGreenFg, FachuanPalette.statusGreenBg),
            ("statusYellowFg/statusYellowBg", FachuanPalette.statusYellowFg, FachuanPalette.statusYellowBg),
            ("statusRedFg/statusRedBg", FachuanPalette.statusRedFg, FachuanPalette.statusRedBg),
            ("statusBlueFg/statusBlueBg", FachuanPalette.statusBlueFg, FachuanPalette.statusBlueBg),
            ("statusPurpleFg/statusPurpleBg", FachuanPalette.statusPurpleFg, FachuanPalette.statusPurpleBg),
        ]
        for (name, fg, bg) in pairs {
            let l = WCAGContrast.ratio(fg.light, bg.light)
            let d = WCAGContrast.ratio(fg.dark, bg.dark)
            XCTAssertGreaterThanOrEqual(
                l, textThreshold,
                "\(name) [light] = \(String(format: "%.2f", l)) < \(textThreshold)")
            XCTAssertGreaterThanOrEqual(
                d, textThreshold,
                "\(name) [dark] = \(String(format: "%.2f", d)) < \(textThreshold)")
        }
    }
}
