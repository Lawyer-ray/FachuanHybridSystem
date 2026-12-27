import Foundation
import SwiftUI
import XCTest
@testable import FachuanKitUI

#if os(macOS)
import AppKit
#endif

/// QUALITY §5 P1：`fachuanDynamic` 在高对比度（Increase Contrast / `accessibilityHighContrast*`）下
/// 之前返回与普通模式完全相同的色值（`bestMatch(from: [.darkAqua, .aqua])` 只区分深浅）。
/// 本文件钉住四件事：
/// 1) `FachuanHexPair.hex(isDark:isHighContrast:)` 四象限选择与普通 light/dark 字节不变；
/// 2) 高对比 hex 对全部 7 个表面达到 WCAG 目标（文本 ≥ 7:1、描边 ≥ 3:1、状态色 ≥ 3:1、状态小字 ≥ 7:1）；
/// 3) `FachuanContrastDecision` 纯函数（macOS bestMatch/名字/系统开关，iOS trait）；
/// 4) macOS 上用 `NSAppearance` 子类模拟高对比外观，解析 `FachuanColor` 动态色验证与普通模式不同且对比更高。
final class MacR1HighContrastTests: XCTestCase {
    private let aaaThreshold = 7.0
    private let aaThreshold = WCAGContrast.textThreshold        // 4.5
    private let nonTextThreshold = WCAGContrast.nonTextThreshold // 3.0

    /// 高对比模式不覆盖表面，沿用普通 light/dark 表面值；文本/描边增强后要对全部 7 个表面过检。
    private struct Surface {
        let name: String
        let pair: FachuanHexPair
    }

    private let surfaces: [Surface] = [
        Surface(name: "background", pair: FachuanPalette.background),
        Surface(name: "card", pair: FachuanPalette.card),
        Surface(name: "muted", pair: FachuanPalette.muted),
        Surface(name: "sidebar", pair: FachuanPalette.sidebar),
        Surface(name: "sidebarHover", pair: FachuanPalette.sidebarHover),
        Surface(name: "sidebarActive", pair: FachuanPalette.sidebarActive),
        Surface(name: "userBubble", pair: FachuanPalette.userBubble),
    ]

    private func lightSurfaceHex(_ s: Surface) -> UInt32 { s.pair.hex(isDark: false, isHighContrast: false) }
    private func darkSurfaceHex(_ s: Surface) -> UInt32 { s.pair.hex(isDark: true, isHighContrast: false) }

    private func assertContrastOnAllSurfaces(
        _ name: String,
        light: UInt32,
        dark: UInt32,
        threshold: Double,
        file: StaticString = #filePath,
        line: UInt = #line
    ) {
        for surface in surfaces {
            let l = WCAGContrast.ratio(light, lightSurfaceHex(surface))
            let d = WCAGContrast.ratio(dark, darkSurfaceHex(surface))
            XCTAssertGreaterThanOrEqual(
                l, threshold,
                "\(name) [hc light] on \(surface.name) = \(String(format: "%.2f", l)) < \(threshold)",
                file: file, line: line
            )
            XCTAssertGreaterThanOrEqual(
                d, threshold,
                "\(name) [hc dark] on \(surface.name) = \(String(format: "%.2f", d)) < \(threshold)",
                file: file, line: line
            )
        }
    }

    private func assertHighContrastOverrides(
        _ name: String,
        _ pair: FachuanHexPair,
        file: StaticString = #filePath,
        line: UInt = #line
    ) {
        XCTAssertNotNil(pair.highContrastLight, "\(name) 应提供 highContrastLight", file: file, line: line)
        XCTAssertNotNil(pair.highContrastDark, "\(name) 应提供 highContrastDark", file: file, line: line)
    }

    // MARK: - 1. FachuanHexPair 四象限与普通模式字节不变

    func testHexPairSelectsFourQuadrantsAndFallsBackToNormal() {
        let pair = FachuanHexPair(light: 0x111111, dark: 0x222222, highContrastLight: 0x000000, highContrastDark: 0xFFFFFF)
        XCTAssertEqual(pair.hex(isDark: false, isHighContrast: false), 0x111111)
        XCTAssertEqual(pair.hex(isDark: true, isHighContrast: false), 0x222222)
        XCTAssertEqual(pair.hex(isDark: false, isHighContrast: true), 0x000000)
        XCTAssertEqual(pair.hex(isDark: true, isHighContrast: true), 0xFFFFFF)
        XCTAssertEqual(pair.hex(isDark: false), 0x111111, "默认 isHighContrast=false 保持普通浅色")
        XCTAssertEqual(pair.hex(isDark: true), 0x222222, "默认 isHighContrast=false 保持普通深色")

        // 未覆盖高对比的令牌在高对比下回退普通值（表面色不刺眼）。
        let plain = FachuanHexPair(light: 0xABCDEF, dark: 0x123456)
        XCTAssertEqual(plain.hex(isDark: false, isHighContrast: true), 0xABCDEF)
        XCTAssertEqual(plain.hex(isDark: true, isHighContrast: true), 0x123456)
        XCTAssertEqual(FachuanPalette.background.hex(isDark: false, isHighContrast: true), 0xFCFCFD)
        XCTAssertEqual(FachuanPalette.background.hex(isDark: true, isHighContrast: true), 0x17171B)
        XCTAssertEqual(FachuanPalette.card.hex(isDark: false, isHighContrast: true), 0xFFFFFF)
        XCTAssertEqual(FachuanPalette.card.hex(isDark: true, isHighContrast: true), 0x202026)
    }

    /// 「普通模式的颜色一个字节都不能变」：把本次改动的令牌普通 light/dark 值钉死。
    func testNormalModeHexBytesAreUnchanged() {
        let pinned: [(String, FachuanHexPair, UInt32, UInt32)] = [
            ("foreground", FachuanPalette.foreground, 0x18181B, 0xECECF0),
            ("cardForeground", FachuanPalette.cardForeground, 0x18181B, 0xECECF0),
            ("primary", FachuanPalette.primary, 0x18181B, 0xECECF0),
            ("primaryForeground", FachuanPalette.primaryForeground, 0xFFFFFF, 0x111114),
            ("mutedForeground", FachuanPalette.mutedForeground, 0x52525B, 0xA1A1AA),
            ("destructive", FachuanPalette.destructive, 0xB91C1C, 0xF87171),
            ("destructiveSolid", FachuanPalette.destructiveSolid, 0xB91C1C, 0xC53030),
            ("border", FachuanPalette.border, 0xE5E5EA, 0x363640),
            ("borderLight", FachuanPalette.borderLight, 0xF1F1F5, 0x26262D),
            ("borderStrong", FachuanPalette.borderStrong, 0x7A7A86, 0x7A7A86),
            ("statusGreen", FachuanPalette.statusGreen, 0x22C55E, 0x22C55E),
            ("statusGreenFg", FachuanPalette.statusGreenFg, 0x15803D, 0x4ADE80),
            ("statusYellow", FachuanPalette.statusYellow, 0xEAB308, 0xEAB308),
            ("statusYellowFg", FachuanPalette.statusYellowFg, 0xA16207, 0xFACC15),
            ("statusRed", FachuanPalette.statusRed, 0xEF4444, 0xEF4444),
            ("statusRedFg", FachuanPalette.statusRedFg, 0xB91C1C, 0xF87171),
            ("statusBlue", FachuanPalette.statusBlue, 0x2563EB, 0x2563EB),
            ("statusBlueFg", FachuanPalette.statusBlueFg, 0x1D4ED8, 0x60A5FA),
            ("statusPurple", FachuanPalette.statusPurple, 0x7C3AED, 0x7C3AED),
            ("statusPurpleFg", FachuanPalette.statusPurpleFg, 0x6D28D9, 0xC084FC),
        ]
        for (name, pair, light, dark) in pinned {
            XCTAssertEqual(pair.light, light, "\(name) 普通浅色字节不得变")
            XCTAssertEqual(pair.dark, dark, "\(name) 普通深色字节不得变")
        }
    }

    // MARK: - 2. 高对比 hex 的 WCAG 断言

    func testHighContrastForegroundMeetsWCAGAAAOnAllSurfaces() {
        for (name, pair) in [
            ("foreground", FachuanPalette.foreground),
            ("cardForeground", FachuanPalette.cardForeground),
            ("primary", FachuanPalette.primary),
        ] {
            assertHighContrastOverrides(name, pair)
            assertContrastOnAllSurfaces(
                name,
                light: pair.hex(isDark: false, isHighContrast: true),
                dark: pair.hex(isDark: true, isHighContrast: true),
                threshold: aaaThreshold
            )
            XCTAssertEqual(pair.hex(isDark: false, isHighContrast: true), 0x000000, "\(name) hc light 应为纯黑")
            XCTAssertEqual(pair.hex(isDark: true, isHighContrast: true), 0xFFFFFF, "\(name) hc dark 应为纯白")
        }
    }

    func testHighContrastMutedForegroundMeetsWCAGAAAOnAllSurfaces() {
        let pair = FachuanPalette.mutedForeground
        assertHighContrastOverrides("mutedForeground", pair)
        assertContrastOnAllSurfaces(
            "mutedForeground",
            light: pair.hex(isDark: false, isHighContrast: true),
            dark: pair.hex(isDark: true, isHighContrast: true),
            threshold: aaaThreshold
        )
        // 普通模式最弱表面（sidebarActive）分别是 6.17 / 5.47，高对比应明显高于普通。
        let active = surfaces.first { $0.name == "sidebarActive" }!
        XCTAssertGreaterThan(
            WCAGContrast.ratio(pair.hex(isDark: false, isHighContrast: true), lightSurfaceHex(active)),
            WCAGContrast.ratio(pair.hex(isDark: false, isHighContrast: false), lightSurfaceHex(active))
        )
        XCTAssertGreaterThan(
            WCAGContrast.ratio(pair.hex(isDark: true, isHighContrast: true), darkSurfaceHex(active)),
            WCAGContrast.ratio(pair.hex(isDark: true, isHighContrast: false), darkSurfaceHex(active))
        )
    }

    func testHighContrastDestructiveMeetsWCAGAAAOnAllSurfaces() {
        let pair = FachuanPalette.destructive
        assertHighContrastOverrides("destructive", pair)
        assertContrastOnAllSurfaces(
            "destructive",
            light: pair.hex(isDark: false, isHighContrast: true),
            dark: pair.hex(isDark: true, isHighContrast: true),
            threshold: aaaThreshold
        )
    }

    func testHighContrastBordersMeetNonTextContrastOnAllSurfaces() {
        for (name, pair) in [
            ("border", FachuanPalette.border),
            ("borderLight", FachuanPalette.borderLight),
            ("borderStrong", FachuanPalette.borderStrong),
        ] {
            assertHighContrastOverrides(name, pair)
            assertContrastOnAllSurfaces(
                name,
                light: pair.hex(isDark: false, isHighContrast: true),
                dark: pair.hex(isDark: true, isHighContrast: true),
                threshold: nonTextThreshold
            )
        }
        // 高对比描边对比应高于普通模式（border 普通仅 1.0–1.5:1；borderStrong 普通最弱 3.31:1）。
        let active = surfaces.first { $0.name == "sidebarActive" }!
        for (name, pair) in [
            ("border", FachuanPalette.border),
            ("borderLight", FachuanPalette.borderLight),
            ("borderStrong", FachuanPalette.borderStrong),
        ] {
            XCTAssertGreaterThan(
                WCAGContrast.ratio(pair.hex(isDark: false, isHighContrast: true), lightSurfaceHex(active)),
                WCAGContrast.ratio(pair.hex(isDark: false, isHighContrast: false), lightSurfaceHex(active)),
                "\(name) hc light 应比普通更强"
            )
            XCTAssertGreaterThan(
                WCAGContrast.ratio(pair.hex(isDark: true, isHighContrast: true), darkSurfaceHex(active)),
                WCAGContrast.ratio(pair.hex(isDark: true, isHighContrast: false), darkSurfaceHex(active)),
                "\(name) hc dark 应比普通更强"
            )
        }
    }

    /// borderStrong 在高对比下提升到 ≥ 6:1 档（普通 ≥ 3:1 是 SC 1.4.11 最低线）。
    func testHighContrastBorderStrongReachesSixToOneOnAllSurfaces() {
        let pair = FachuanPalette.borderStrong
        assertContrastOnAllSurfaces(
            "borderStrong(6:1)",
            light: pair.hex(isDark: false, isHighContrast: true),
            dark: pair.hex(isDark: true, isHighContrast: true),
            threshold: 6.0
        )
    }

    func testHighContrastStatusForegroundsMeetWCAGAAAOnOwnBackgroundsAndAllSurfaces() {
        let pairs: [(String, FachuanHexPair, FachuanHexPair)] = [
            ("statusGreenFg/statusGreenBg", FachuanPalette.statusGreenFg, FachuanPalette.statusGreenBg),
            ("statusYellowFg/statusYellowBg", FachuanPalette.statusYellowFg, FachuanPalette.statusYellowBg),
            ("statusRedFg/statusRedBg", FachuanPalette.statusRedFg, FachuanPalette.statusRedBg),
            ("statusBlueFg/statusBlueBg", FachuanPalette.statusBlueFg, FachuanPalette.statusBlueBg),
            ("statusPurpleFg/statusPurpleBg", FachuanPalette.statusPurpleFg, FachuanPalette.statusPurpleBg),
        ]
        for (name, fg, bg) in pairs {
            assertHighContrastOverrides(name, fg)
            assertContrastOnAllSurfaces(
                name,
                light: fg.hex(isDark: false, isHighContrast: true),
                dark: fg.hex(isDark: true, isHighContrast: true),
                threshold: aaaThreshold
            )
            let l = WCAGContrast.ratio(
                fg.hex(isDark: false, isHighContrast: true),
                bg.hex(isDark: false, isHighContrast: true)
            )
            let d = WCAGContrast.ratio(
                fg.hex(isDark: true, isHighContrast: true),
                bg.hex(isDark: true, isHighContrast: true)
            )
            XCTAssertGreaterThanOrEqual(
                l, aaaThreshold,
                "\(name) [hc light] on own bg = \(String(format: "%.2f", l)) < \(aaaThreshold)"
            )
            XCTAssertGreaterThanOrEqual(
                d, aaaThreshold,
                "\(name) [hc dark] on own bg = \(String(format: "%.2f", d)) < \(aaaThreshold)"
            )
        }
    }

    func testHighContrastStatusMainColorsMeetNonTextContrastOnAllSurfaces() {
        let mains: [(String, FachuanHexPair)] = [
            ("statusGreen", FachuanPalette.statusGreen),
            ("statusYellow", FachuanPalette.statusYellow),
            ("statusRed", FachuanPalette.statusRed),
            ("statusBlue", FachuanPalette.statusBlue),
            ("statusPurple", FachuanPalette.statusPurple),
        ]
        for (name, pair) in mains {
            assertHighContrastOverrides(name, pair)
            assertContrastOnAllSurfaces(
                name,
                light: pair.hex(isDark: false, isHighContrast: true),
                dark: pair.hex(isDark: true, isHighContrast: true),
                threshold: nonTextThreshold
            )
        }
    }

    func testHighContrastDestructiveSolidKeepsWhiteTextReadable() {
        let pair = FachuanPalette.destructiveSolid
        assertHighContrastOverrides("destructiveSolid", pair)
        let white = FachuanPalette.white.light
        let l = WCAGContrast.ratio(white, pair.hex(isDark: false, isHighContrast: true))
        let d = WCAGContrast.ratio(white, pair.hex(isDark: true, isHighContrast: true))
        XCTAssertGreaterThanOrEqual(l, aaaThreshold, "hc light 白字 ≥ 7:1，实际 \(String(format: "%.2f", l))")
        XCTAssertGreaterThanOrEqual(d, aaThreshold, "hc dark 白字 ≥ 4.5:1，实际 \(String(format: "%.2f", d))")
        // 作为实底色块，对全部深色表面 ≥ 3:1（普通深色仅 2.56:1）。
        assertContrastOnAllSurfaces(
            "destructiveSolid(fill)",
            light: pair.hex(isDark: false, isHighContrast: true),
            dark: pair.hex(isDark: true, isHighContrast: true),
            threshold: nonTextThreshold
        )
    }

    func testHighContrastPrimaryForegroundPairsWithPrimary() {
        // primaryForeground 不设高对比覆盖，分别与高对比 primary（纯黑/纯白）配对。
        let primary = FachuanPalette.primary
        let primaryFg = FachuanPalette.primaryForeground
        XCTAssertNil(primaryFg.highContrastLight)
        XCTAssertNil(primaryFg.highContrastDark)
        let l = WCAGContrast.ratio(
            primaryFg.hex(isDark: false, isHighContrast: true),
            primary.hex(isDark: false, isHighContrast: true)
        )
        let d = WCAGContrast.ratio(
            primaryFg.hex(isDark: true, isHighContrast: true),
            primary.hex(isDark: true, isHighContrast: true)
        )
        XCTAssertGreaterThanOrEqual(l, aaaThreshold, "primaryForeground on hc primary [light] = \(String(format: "%.2f", l))")
        XCTAssertGreaterThanOrEqual(d, aaaThreshold, "primaryForeground on hc primary [dark] = \(String(format: "%.2f", d))")
    }

    /// 每个高对比覆盖都必须严格提升对 background 与 card 的对比度（不提升就没必要覆盖）。
    func testEveryHighContrastOverrideImprovesContrastOnBackgroundAndCard() {
        let overridden: [(String, FachuanHexPair)] = [
            ("foreground", FachuanPalette.foreground),
            ("cardForeground", FachuanPalette.cardForeground),
            ("primary", FachuanPalette.primary),
            ("mutedForeground", FachuanPalette.mutedForeground),
            ("destructive", FachuanPalette.destructive),
            ("destructiveSolid", FachuanPalette.destructiveSolid),
            ("border", FachuanPalette.border),
            ("borderLight", FachuanPalette.borderLight),
            ("borderStrong", FachuanPalette.borderStrong),
            ("statusGreen", FachuanPalette.statusGreen),
            ("statusGreenFg", FachuanPalette.statusGreenFg),
            ("statusYellow", FachuanPalette.statusYellow),
            ("statusYellowFg", FachuanPalette.statusYellowFg),
            ("statusRed", FachuanPalette.statusRed),
            ("statusRedFg", FachuanPalette.statusRedFg),
            ("statusBlue", FachuanPalette.statusBlue),
            ("statusBlueFg", FachuanPalette.statusBlueFg),
            ("statusPurple", FachuanPalette.statusPurple),
            ("statusPurpleFg", FachuanPalette.statusPurpleFg),
        ]
        let bg = FachuanPalette.background
        let card = FachuanPalette.card
        for (name, pair) in overridden {
            assertHighContrastOverrides(name, pair)
            for (dark, scheme) in [(false, "light"), (true, "dark")] {
                for (surfaceName, surface) in [("background", bg), ("card", card)] {
                    let before = WCAGContrast.ratio(
                        pair.hex(isDark: dark, isHighContrast: false),
                        surface.hex(isDark: dark, isHighContrast: false)
                    )
                    let after = WCAGContrast.ratio(
                        pair.hex(isDark: dark, isHighContrast: true),
                        surface.hex(isDark: dark, isHighContrast: true)
                    )
                    XCTAssertGreaterThan(
                        after, before,
                        "\(name) [hc \(scheme)] on \(surfaceName): \(String(format: "%.2f", before)) → \(String(format: "%.2f", after)) 未提升"
                    )
                }
            }
        }
    }

    // MARK: - 3. FachuanContrastDecision 纯函数

    func testContrastDecisionResolvesFourQuadrants() {
        XCTAssertEqual(
            FachuanContrastDecision.resolve(isDark: false, isHighContrast: false),
            FachuanContrastDecision(isDark: false, isHighContrast: false)
        )
        XCTAssertEqual(
            FachuanContrastDecision.resolve(isDark: true, isHighContrast: true),
            FachuanContrastDecision(isDark: true, isHighContrast: true)
        )
        XCTAssertEqual(
            FachuanContrastDecision.iOS(userInterfaceStyleIsDark: true, accessibilityContrastIsHigh: true),
            FachuanContrastDecision(isDark: true, isHighContrast: true)
        )
        XCTAssertEqual(
            FachuanContrastDecision.iOS(userInterfaceStyleIsDark: false, accessibilityContrastIsHigh: false),
            FachuanContrastDecision(isDark: false, isHighContrast: false)
        )
        XCTAssertEqual(
            FachuanContrastDecision.iOS(userInterfaceStyleIsDark: true, accessibilityContrastIsHigh: false),
            FachuanContrastDecision(isDark: true, isHighContrast: false)
        )
        XCTAssertEqual(
            FachuanContrastDecision.iOS(userInterfaceStyleIsDark: false, accessibilityContrastIsHigh: true),
            FachuanContrastDecision(isDark: false, isHighContrast: true)
        )
    }

    #if os(macOS)
    /// 候选顺序：高对比变体必须排在普通变体之前（否则 `bestMatch` 永远先命中普通 aqua/darkAqua）。
    func testMacOSAppearanceCandidatesPutHighContrastFirst() {
        let candidates = FachuanContrastDecision.macOSAppearanceCandidates
        let firstHC = candidates.firstIndex(of: .accessibilityHighContrastDarkAqua)!
        let firstPlain = candidates.firstIndex(of: .darkAqua)!
        XCTAssertLessThan(firstHC, firstPlain, "高对比候选应排在普通 darkAqua 之前")
        let firstHCBright = candidates.firstIndex(of: .accessibilityHighContrastAqua)!
        let firstAqua = candidates.firstIndex(of: .aqua)!
        XCTAssertLessThan(firstHCBright, firstAqua, "高对比候选应排在普通 aqua 之前")
        XCTAssertTrue(candidates.contains(.accessibilityHighContrastVibrantDark))
        XCTAssertTrue(candidates.contains(.accessibilityHighContrastVibrantLight))
    }

    func testMacOSDecisionMapsBestMatchNames() {
        let cases: [(NSAppearance.Name, NSAppearance.Name?, Bool, Bool, Bool)] = [
            // appearanceName, bestMatch, systemIncreaseContrast, expectedDark, expectedHighContrast
            (.aqua, .aqua, false, false, false),
            (.darkAqua, .darkAqua, false, true, false),
            (.accessibilityHighContrastAqua, .accessibilityHighContrastAqua, false, false, true),
            (.accessibilityHighContrastDarkAqua, .accessibilityHighContrastDarkAqua, false, true, true),
            (.accessibilityHighContrastVibrantDark, .accessibilityHighContrastVibrantDark, false, true, true),
            (.accessibilityHighContrastVibrantLight, .accessibilityHighContrastVibrantLight, false, false, true),
            // 系统开启 Increase Contrast，但 composite 外观被折叠成普通名 → 仍判高对比
            (.aqua, .aqua, true, false, true),
            (.darkAqua, .darkAqua, true, true, true),
            // bestMatch 命中高对比但 appearance.name 已折叠成普通名
            (.aqua, .accessibilityHighContrastAqua, false, false, true),
            (.darkAqua, .accessibilityHighContrastDarkAqua, false, true, true),
            // bestMatch 为 nil（原始 HC 常量名直接作为 appearance.name）时按名字兜底
            (.accessibilityHighContrastDarkAqua, nil, false, true, true),
            (.accessibilityHighContrastAqua, nil, false, false, true),
            // 普通 vibrant 变体按深浅归类
            (.vibrantDark, .darkAqua, false, true, false),
            (.vibrantLight, .aqua, false, false, false),
        ]
        for (name, match, systemHC, expectedDark, expectedHC) in cases {
            let d = FachuanContrastDecision.macOS(
                appearanceName: name,
                bestMatch: match,
                systemIncreaseContrast: systemHC
            )
            XCTAssertEqual(d.isDark, expectedDark, "appearance=\(name.rawValue) match=\(match?.rawValue ?? "nil") systemHC=\(systemHC) isDark")
            XCTAssertEqual(d.isHighContrast, expectedHC, "appearance=\(name.rawValue) match=\(match?.rawValue ?? "nil") systemHC=\(systemHC) isHighContrast")
        }
    }

    // MARK: - 4. macOS NSAppearance 动态色解析（模拟高对比外观）

    /// 未开启系统 Increase Contrast 时，`NSAppearance(named: .accessibilityHighContrastAqua)` 会被
    /// 系统折叠成 `<NSCompositeAppearance>` 且 `name` 变成普通 `NSAppearanceNameAqua`，`bestMatch`
    /// 也返回普通 aqua。因此在测试里用 `NSAppearance` 子类模拟「系统开启增强对比度时的外观」：
    /// `name` 与 `bestMatch(from:)` 固定命中高对比变体，从而驱动 `fachuanDynamic` 的 NSColor provider
    /// 走 HC 分支（`super.init()` 是 NSObject 的 init，避免 Swift `init(named:)` 对子类调用
    /// `+appearanceNamed:` 触发 unrecognized selector）。
    final class HighContrastAppearance: NSAppearance {
        private let simulatedName: NSAppearance.Name

        init(simulatedName: NSAppearance.Name) {
            self.simulatedName = simulatedName
            super.init()
        }

        required init?(coder: NSCoder) { fatalError("unused") }

        override var name: NSAppearance.Name { simulatedName }

        override func bestMatch(from appearances: [NSAppearance.Name]) -> NSAppearance.Name? {
            if appearances.contains(simulatedName) { return simulatedName }
            return super.bestMatch(from: appearances)
        }
    }

    private func highContrastAppearance(dark: Bool) -> NSAppearance {
        HighContrastAppearance(
            simulatedName: dark ? .accessibilityHighContrastDarkAqua : .accessibilityHighContrastAqua
        )
    }

    @MainActor
    private func resolvedRGB(_ color: Color, in appearance: NSAppearance) -> NSColor {
        var resolved = NSColor(srgbRed: 0, green: 0, blue: 0, alpha: 1)
        appearance.performAsCurrentDrawingAppearance {
            if let c = NSColor(color).usingColorSpace(.sRGB) {
                resolved = c
            }
        }
        return resolved
    }

    @MainActor
    private func hex(_ color: NSColor) -> UInt32 {
        let r = UInt32((color.redComponent * 255).rounded())
        let g = UInt32((color.greenComponent * 255).rounded())
        let b = UInt32((color.blueComponent * 255).rounded())
        return (r << 16) | (g << 8) | b
    }

    @MainActor
    func testDynamicColorResolvesDifferentHexUnderHighContrastLightAppearance() {
        let normal = NSAppearance(named: .aqua)!
        let hc = highContrastAppearance(dark: false)
        XCTAssertEqual(hc.bestMatch(from: FachuanContrastDecision.macOSAppearanceCandidates), .accessibilityHighContrastAqua)
        let normalFg = hex(resolvedRGB(FachuanColor.foreground, in: normal))
        let hcFg = hex(resolvedRGB(FachuanColor.foreground, in: hc))
        // 若测试机恰好打开了系统增强对比度，普通外观也会被解析成 HC 值；此时至少断言 hc 与 HC hex 一致。
        if NSWorkspace.shared.accessibilityDisplayShouldIncreaseContrast {
            XCTAssertEqual(hcFg, FachuanPalette.foreground.hex(isDark: false, isHighContrast: true))
        } else {
            XCTAssertEqual(normalFg, FachuanPalette.foreground.hex(isDark: false, isHighContrast: false))
            XCTAssertNotEqual(hcFg, normalFg, "高对比浅色前景不能与普通浅色相同")
        }
        XCTAssertEqual(hcFg, FachuanPalette.foreground.hex(isDark: false, isHighContrast: true))
        XCTAssertEqual(hcFg, 0x000000)

        let hcMuted = hex(resolvedRGB(FachuanColor.mutedForeground, in: hc))
        XCTAssertEqual(hcMuted, FachuanPalette.mutedForeground.hex(isDark: false, isHighContrast: true))
        let hcBorder = hex(resolvedRGB(FachuanColor.border, in: hc))
        XCTAssertEqual(hcBorder, FachuanPalette.border.hex(isDark: false, isHighContrast: true))
    }

    @MainActor
    func testDynamicColorResolvesDifferentHexUnderHighContrastDarkAppearance() {
        let normal = NSAppearance(named: .darkAqua)!
        let hc = highContrastAppearance(dark: true)
        XCTAssertEqual(hc.bestMatch(from: FachuanContrastDecision.macOSAppearanceCandidates), .accessibilityHighContrastDarkAqua)
        let normalFg = hex(resolvedRGB(FachuanColor.foreground, in: normal))
        let hcFg = hex(resolvedRGB(FachuanColor.foreground, in: hc))
        if NSWorkspace.shared.accessibilityDisplayShouldIncreaseContrast {
            XCTAssertEqual(hcFg, FachuanPalette.foreground.hex(isDark: true, isHighContrast: true))
        } else {
            XCTAssertEqual(normalFg, FachuanPalette.foreground.hex(isDark: true, isHighContrast: false))
            XCTAssertNotEqual(hcFg, normalFg, "高对比深色前景不能与普通深色相同")
        }
        XCTAssertEqual(hcFg, FachuanPalette.foreground.hex(isDark: true, isHighContrast: true))
        XCTAssertEqual(hcFg, 0xFFFFFF)

        let hcMuted = hex(resolvedRGB(FachuanColor.mutedForeground, in: hc))
        XCTAssertEqual(hcMuted, FachuanPalette.mutedForeground.hex(isDark: true, isHighContrast: true))
        let hcBorder = hex(resolvedRGB(FachuanColor.border, in: hc))
        XCTAssertEqual(hcBorder, FachuanPalette.border.hex(isDark: true, isHighContrast: true))
    }

    @MainActor
    func testResolvedHighContrastForegroundHasHigherContrastThanNormal() {
        // 用解析后的实际 RGB 对比剥离的 card 表面，验证「增强对比度确实更高」。
        let lightCard = FachuanPalette.card.light
        let darkCard = FachuanPalette.card.dark

        let hcLight = highContrastAppearance(dark: false)
        let hcDark = highContrastAppearance(dark: true)
        let hcLightFg = hex(resolvedRGB(FachuanColor.foreground, in: hcLight))
        let hcDarkFg = hex(resolvedRGB(FachuanColor.foreground, in: hcDark))
        let normalLightFg = FachuanPalette.foreground.light
        let normalDarkFg = FachuanPalette.foreground.dark

        XCTAssertGreaterThan(
            WCAGContrast.ratio(hcLightFg, lightCard),
            WCAGContrast.ratio(normalLightFg, lightCard),
            "高对比浅色前景对 card 的对比度应更高"
        )
        XCTAssertGreaterThan(
            WCAGContrast.ratio(hcDarkFg, darkCard),
            WCAGContrast.ratio(normalDarkFg, darkCard),
            "高对比深色前景对 card 的对比度应更高"
        )
        XCTAssertGreaterThanOrEqual(WCAGContrast.ratio(hcLightFg, lightCard), aaaThreshold)
        XCTAssertGreaterThanOrEqual(WCAGContrast.ratio(hcDarkFg, darkCard), aaaThreshold)
    }

    /// 未覆盖高对比的令牌（如 background/card）在高对比外观下仍解析为普通值（不改变表面层次）。
    @MainActor
    func testDynamicSurfaceColorsStayUnchangedUnderHighContrast() {
        let hcLight = highContrastAppearance(dark: false)
        XCTAssertEqual(hex(resolvedRGB(FachuanColor.background, in: hcLight)), FachuanPalette.background.light)
        XCTAssertEqual(hex(resolvedRGB(FachuanColor.card, in: hcLight)), FachuanPalette.card.light)
        XCTAssertEqual(hex(resolvedRGB(FachuanColor.sidebar, in: hcLight)), FachuanPalette.sidebar.light)

        let hcDark = highContrastAppearance(dark: true)
        XCTAssertEqual(hex(resolvedRGB(FachuanColor.background, in: hcDark)), FachuanPalette.background.dark)
        XCTAssertEqual(hex(resolvedRGB(FachuanColor.card, in: hcDark)), FachuanPalette.card.dark)
        XCTAssertEqual(hex(resolvedRGB(FachuanColor.sidebar, in: hcDark)), FachuanPalette.sidebar.dark)
    }
    #endif
}
