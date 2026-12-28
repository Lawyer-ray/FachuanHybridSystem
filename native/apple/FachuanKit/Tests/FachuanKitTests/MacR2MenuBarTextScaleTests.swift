import Foundation
import SwiftUI
import XCTest
@testable import FachuanKit
@testable import FachuanKitUI

/// QUALITY §5 P2 / BENCHMARK NOW-7：菜单栏工作台 155 处静态 `.font(.system(size:))` 必须响应「设置 → 界面字号」
/// (`fachuanTextScale`)。本文件钉住三件事：
/// 1) 纯函数 `MenuBarFontMetrics.scaledSize(baseSize:textScale:)`：1.0 原样返回（11.5/12.5/10.5 半值绝不取整），
///    0.9–1.6 按 `FachuanType.scaledSize` 的 `(base * scale).rounded()` 等比缩放，NaN/越界走 `FachuanTextScale.clamped`；
/// 2) 源码守卫：`MenuBar/**/*.swift` 不得再出现静态 `.font(.system(size:`，全部走统一入口 `.menuBarFont(`（≥ 150 处）；
/// 3) AppKit 文本视图（`MenuBarPlainTextEditor`）的 `resolvedFontSize` 与非 View 字号路径同源。
final class MacR2MenuBarTextScaleTests: XCTestCase {
    // MARK: - 1. 纯函数：scaledSize

    func testDefaultScaleOneReturnsBaseSizeUnchanged() {
        // 1.0 必须原样返回，保住 11.5 / 12.5 / 10.5 / 9.5 等半值基准的既有视觉。
        let bases: [CGFloat] = [9, 9.5, 10, 10.5, 11, 11.5, 12, 12.5, 13, 14, 14.5, 18, 22, 26]
        for base in bases {
            XCTAssertEqual(
                MenuBarFontMetrics.scaledSize(baseSize: base, textScale: 1.0),
                base,
                "\(base)pt 在 1.0 时不得取整或漂移"
            )
            XCTAssertEqual(
                MenuBarFontMetrics.scaledSize(baseSize: base),
                base,
                "默认参数等价于 1.0"
            )
        }
        // 显式钉住半值（round(11.5) = 12 是陷阱，1.0 时绝不能走 round）。
        XCTAssertEqual(MenuBarFontMetrics.scaledSize(baseSize: 11.5, textScale: 1.0), 11.5)
        XCTAssertEqual(MenuBarFontMetrics.scaledSize(baseSize: 12.5, textScale: 1.0), 12.5)
        XCTAssertEqual(MenuBarFontMetrics.scaledSize(baseSize: 10.5, textScale: 1.0), 10.5)
    }

    func testScalingMatchesSpecExamples() {
        // 0.9–1.6 等比缩放后取整（与 FachuanType.scaledSize 同口径）。
        XCTAssertEqual(MenuBarFontMetrics.scaledSize(baseSize: 11, textScale: 1.6), 18) // 17.6 → 18
        XCTAssertEqual(MenuBarFontMetrics.scaledSize(baseSize: 11, textScale: 0.9), 10) // 9.9 → 10
        XCTAssertEqual(MenuBarFontMetrics.scaledSize(baseSize: 11, textScale: 1.4), 15) // 15.4 → 15
        XCTAssertEqual(MenuBarFontMetrics.scaledSize(baseSize: 11, textScale: 1.2), 13) // 13.2 → 13
        XCTAssertEqual(MenuBarFontMetrics.scaledSize(baseSize: 11.5, textScale: 1.6), 18) // 18.4 → 18
        XCTAssertEqual(MenuBarFontMetrics.scaledSize(baseSize: 12.5, textScale: 1.6), 20) // 20.0 → 20
        XCTAssertEqual(MenuBarFontMetrics.scaledSize(baseSize: 12.5, textScale: 0.9), 11) // 11.25 → 11
        XCTAssertEqual(MenuBarFontMetrics.scaledSize(baseSize: 26, textScale: 1.6), 33) // 标题阻尼：26 + (41.6-26)*0.42 = 32.55 → 33
        XCTAssertEqual(MenuBarFontMetrics.scaledSize(baseSize: 10, textScale: 0.9), 9) // 9.0 → 9
        XCTAssertEqual(MenuBarFontMetrics.scaledSize(baseSize: 9, textScale: 0.9), 8) // 8.1 → 8（仍 > 0）
        XCTAssertEqual(MenuBarFontMetrics.scaledSize(baseSize: 10.5, textScale: 1.6), 17) // 16.8 → 17
        XCTAssertEqual(MenuBarFontMetrics.scaledSize(baseSize: 22, textScale: 1.6), 28) // 标题阻尼：22 + (35.2-22)*0.42 = 27.54 → 28
    }

    func testNonFiniteAndOutOfRangeScaleAreClamped() {
        // NaN / 无穷大回退默认 1.0。
        XCTAssertEqual(MenuBarFontMetrics.scaledSize(baseSize: 11, textScale: .nan), 11)
        XCTAssertEqual(MenuBarFontMetrics.scaledSize(baseSize: 11.5, textScale: .nan), 11.5)
        XCTAssertEqual(MenuBarFontMetrics.scaledSize(baseSize: 11, textScale: .infinity), 11)
        XCTAssertEqual(MenuBarFontMetrics.scaledSize(baseSize: 11, textScale: -.infinity), 11)

        // 越界走 FachuanTextScale.clamped（0.85...1.65）。
        XCTAssertEqual(MenuBarFontMetrics.scaledSize(baseSize: 11, textScale: 0.5), 9) // 11 * 0.85 = 9.35 → 9
        XCTAssertEqual(MenuBarFontMetrics.scaledSize(baseSize: 11, textScale: 2.0), 18) // 11 * 1.65 = 18.15 → 18
        XCTAssertEqual(MenuBarFontMetrics.scaledSize(baseSize: 20, textScale: 2.0), 25) // 阻尼：20 + (33-20)*0.42 = 25.46 → 25

        // 每个输入都产出有限正数（不会把 NaN / 0 传给 Font.system）。
        for scale in [CGFloat.nan, .infinity, -.infinity, 0, 0.1, 0.9, 1.0, 1.6, 10] {
            let size = MenuBarFontMetrics.scaledSize(baseSize: 11, textScale: scale)
            XCTAssertTrue(size.isFinite, "scale=\(scale) 输出必须有限")
            XCTAssertGreaterThan(size, 0, "scale=\(scale) 输出必须为正")
        }
    }

    func testMetricsMatchFachuanTypeScaledSizeContract() {
        // 与全局字号工具同口径：1.0 原样、其余 (base * clampedScale).rounded()。
        for base in [CGFloat(10), 11, 11.5, 12, 12.5, 13, 14, 18, 22, 26] {
            for scale in [CGFloat(0.9), 1.0, 1.1, 1.2, 1.4, 1.6] {
                XCTAssertEqual(
                    MenuBarFontMetrics.scaledSize(baseSize: base, textScale: scale),
                    FachuanType.scaledSize(baseSize: base, textScale: scale),
                    "base=\(base) scale=\(scale) 应与 FachuanType.scaledSize 同口径"
                )
            }
        }
    }

    // MARK: - 2. AppKit 文本视图同源

    #if os(macOS)
    func testPlainTextEditorResolvedFontSizeFollowsTextScale() {
        XCTAssertEqual(MenuBarPlainTextEditor.resolvedFontSize(baseSize: 12.5, textScale: 1.0), 12.5)
        XCTAssertEqual(MenuBarPlainTextEditor.resolvedFontSize(baseSize: 12.5, textScale: 1.6), 20)
        XCTAssertEqual(MenuBarPlainTextEditor.resolvedFontSize(baseSize: 12.5, textScale: 0.9), 11)
        XCTAssertEqual(MenuBarPlainTextEditor.resolvedFontSize(baseSize: 12.5, textScale: .nan), 12.5)
    }
    #endif

    // MARK: - 3. 源码守卫：MenuBar 不再有静态字号

    private static var menuBarSourceDir: URL {
        URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent() // FachuanKitTests
            .deletingLastPathComponent() // Tests
            .deletingLastPathComponent() // FachuanKit
            .appendingPathComponent("Sources/FachuanKitUI/MenuBar", isDirectory: true)
    }

    private func menuBarSources() throws -> [(name: String, text: String)] {
        let dir = Self.menuBarSourceDir
        let files = try FileManager.default.contentsOfDirectory(at: dir, includingPropertiesForKeys: nil)
            .filter { $0.pathExtension == "swift" }
            .sorted { $0.lastPathComponent < $1.lastPathComponent }
        return try files.map { url in
            (url.lastPathComponent, try String(contentsOf: url, encoding: .utf8))
        }
    }

    func testMenuBarSourcesHaveNoStaticSystemFontSizes() throws {
        let sources = try menuBarSources()
        XCTAssertGreaterThanOrEqual(sources.count, 20, "MenuBar 源文件数量异常（\(sources.count)），源码路径可能失效")
        var violations: [String] = []
        for source in sources {
            let lines = source.text.components(separatedBy: .newlines)
            for (index, line) in lines.enumerated() where line.contains("font(.system(size:") {
                violations.append("\(source.name):\(index + 1): \(line.trimmingCharacters(in: .whitespaces))")
            }
        }
        XCTAssertTrue(
            violations.isEmpty,
            "MenuBar 仍存在不响应 fachuanTextScale 的静态字号，请改用 .menuBarFont(...)：\n" + violations.joined(separator: "\n")
        )
    }

    func testMenuBarSourcesUseUnifiedScaledFontEntry() throws {
        let sources = try menuBarSources()
        let totalCalls = sources.reduce(0) { partial, source in
            partial + source.text.components(separatedBy: ".menuBarFont(").count - 1
        }
        XCTAssertGreaterThanOrEqual(
            totalCalls, 150,
            "MenuBar 统一缩放字号入口使用数应从 155 处基线起不倒退（当前 \(totalCalls)）"
        )
        // 也不允许残留直接 `.font(FachuanType...)` / 多行 `.font(` 绕过统一入口（MenuBarTheme 里的 Font.system 实现除外）。
        var legacyLines: [String] = []
        for source in sources where source.name != "MenuBarTheme.swift" {
            let lines = source.text.components(separatedBy: .newlines)
            for (index, line) in lines.enumerated() {
                if line.contains(".font(FachuanType.") || line.contains(".font(monospaced") {
                    legacyLines.append("\(source.name):\(index + 1): \(line.trimmingCharacters(in: .whitespaces))")
                }
            }
        }
        XCTAssertTrue(legacyLines.isEmpty, "MenuBar 残留旧字号入口：\n" + legacyLines.joined(separator: "\n"))
    }
}
