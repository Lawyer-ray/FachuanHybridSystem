import Foundation
import SwiftUI
import XCTest
@testable import FachuanKit
@testable import FachuanKitUI

#if os(macOS)
import AppKit
#endif

/// R2-009（P3）：字号 160% 时底栏右侧「Agent | 模型 / 思考」内联选择器簇必须按倍率放大。
///
/// 根因：macOS `.menuStyle(.borderlessButton)` 的 `Menu` label 忽略通过 `ViewModifier`
/// （`.fachuanFont(.meta)`）施加的字体，导致 1.0 → 1.6 测得宽度完全不变；改为在
/// `ComposerInlineMenuLabel` 自身读环境倍率并直接给 `Text` 设 `.font(.system(size:))`，
/// 同时缩放行高 / `maxTextWidth` / 水平内边距。
final class MacR2ComposerToolbarScaleTests: XCTestCase {
    private static let appleRoot: URL = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent() // FachuanKitTests
        .deletingLastPathComponent() // Tests
        .deletingLastPathComponent() // FachuanKit
        .deletingLastPathComponent() // apple

    private func source(_ relativePath: String) throws -> String {
        try String(contentsOf: Self.appleRoot.appendingPathComponent(relativePath), encoding: .utf8)
    }

    // MARK: - 1. 纯函数口径（与 FachuanScaledFontModifier 一致）

    func testResolvedDesignScaleClampsAndHandlesNonFinite() {
        XCTAssertEqual(ComposerInlineMenuMetrics.resolvedDesignScale(1.0), 1.0)
        XCTAssertEqual(ComposerInlineMenuMetrics.resolvedDesignScale(1.6), 1.6)
        XCTAssertEqual(ComposerInlineMenuMetrics.resolvedDesignScale(0.9), 0.9)
        XCTAssertEqual(ComposerInlineMenuMetrics.resolvedDesignScale(.nan), 1.0)
        XCTAssertEqual(ComposerInlineMenuMetrics.resolvedDesignScale(.infinity), 1.0)
        XCTAssertEqual(ComposerInlineMenuMetrics.resolvedDesignScale(9), 1.65)
        XCTAssertEqual(ComposerInlineMenuMetrics.resolvedDesignScale(0.1), 0.85)
    }

    func testResolvedFontSizeMatchesFachuanScaledFontModifier() {
        // meta 基准 11pt：1.0 保持 11；1.6 → round(17.6)=18。
        XCTAssertEqual(ComposerInlineMenuMetrics.resolvedFontSize(scaledMetaSize: 11, textScale: 1.0), 11)
        XCTAssertEqual(ComposerInlineMenuMetrics.resolvedFontSize(scaledMetaSize: 11, textScale: 1.6), 18)
        XCTAssertEqual(ComposerInlineMenuMetrics.resolvedFontSize(scaledMetaSize: 11, textScale: 1.4), 15)
        XCTAssertEqual(ComposerInlineMenuMetrics.resolvedFontSize(scaledMetaSize: 11, textScale: .nan), 11)
        // 与主题修饰器对 1.0–1.6 的口径一致（clamp 后再取整）。
        for scale in [CGFloat(0.9), 1.0, 1.1, 1.2, 1.4, 1.6] {
            let applied = FachuanTextScale.clamped(scale)
            let expected = (11 * applied).rounded()
            XCTAssertEqual(
                ComposerInlineMenuMetrics.resolvedFontSize(scaledMetaSize: 11, textScale: scale),
                expected
            )
        }
    }

    func testDimensionsAndMaxWidthScaleProportionally() {
        XCTAssertEqual(ComposerInlineMenuMetrics.scaledDimension(26, textScale: 1.0), 26)
        XCTAssertEqual(ComposerInlineMenuMetrics.scaledDimension(26, textScale: 1.6), 41.6, accuracy: 1e-9)
        XCTAssertEqual(ComposerInlineMenuMetrics.scaledDimension(22, textScale: 1.6), 35.2, accuracy: 1e-9)
        XCTAssertEqual(ComposerInlineMenuMetrics.resolvedMaxTextWidth(140, textScale: 1.0), 140)
        XCTAssertEqual(ComposerInlineMenuMetrics.resolvedMaxTextWidth(140, textScale: 1.6), 224)
        XCTAssertEqual(ComposerInlineMenuMetrics.resolvedMaxTextWidth(88, textScale: 1.6) ?? .nan, 140.8, accuracy: 1e-9)
        XCTAssertEqual(ComposerInlineMenuMetrics.resolvedMaxTextWidth(52, textScale: 1.6) ?? .nan, 83.2, accuracy: 1e-9)
        XCTAssertNil(ComposerInlineMenuMetrics.resolvedMaxTextWidth(nil, textScale: 1.6))
        // 1.6 倍率下字号与尺寸都严格大于 1.0。
        XCTAssertGreaterThan(
            ComposerInlineMenuMetrics.resolvedFontSize(scaledMetaSize: 11, textScale: 1.6),
            ComposerInlineMenuMetrics.resolvedFontSize(scaledMetaSize: 11, textScale: 1.0)
        )
        XCTAssertGreaterThan(
            ComposerInlineMenuMetrics.scaledDimension(26, textScale: 1.6),
            ComposerInlineMenuMetrics.scaledDimension(26, textScale: 1.0)
        )
    }

    // MARK: - 2. 源码守卫：内联选择器不再用会被 Menu label 吞掉的 ViewModifier 字体

    func testInlineMenuLabelUsesDirectFontInsteadOfFachuanFontModifier() throws {
        let text = try source("FachuanKit/Sources/FachuanKitUI/ComposerToolbarControls.swift")
        // 只守卫 `ComposerInlineMenuLabel` 自身代码块：同文件其它视图（如尾注/用量环）的 .fachuanFont 不受影响。
        let start = try XCTUnwrap(text.range(of: "struct ComposerInlineMenuLabel"))
        let tail = String(text[start.lowerBound...])
        let end = tail.range(of: "// MARK:")?.lowerBound ?? tail.endIndex
        let block = String(tail[..<end])
        let code = block
            .split(separator: "\n")
            .filter { !$0.trimmingCharacters(in: .whitespaces).hasPrefix("//") }
            .joined(separator: "\n")
        XCTAssertFalse(
            code.contains("fachuanFont"),
            "Menu label 不能再用 .fachuanFont(...)：macOS borderlessButton 会忽略 ViewModifier 字体"
        )
        XCTAssertTrue(block.contains(".font(.system(size: labelFontSize"), "必须直接给 Text 设字号")
        XCTAssertTrue(block.contains("@Environment(\\.fachuanTextScale)"), "视图必须自行读取界面字号倍率")
        XCTAssertTrue(
            block.contains("ComposerInlineMenuMetrics.resolvedMaxTextWidth(maxTextWidth, textScale: textScale)"),
            "maxTextWidth 必须随倍率放大，否则 160% 时仍被旧上限截断"
        )
    }

    #if os(macOS)
    // MARK: - 3. AppKit fittingSize 实测（100% vs 160%）

    @MainActor
    private func fittingSize<V: View>(_ view: V, textScale: CGFloat) -> NSSize {
        let host = NSHostingView(rootView: AnyView(view.fachuanTextScale(textScale)))
        host.layoutSubtreeIfNeeded()
        return host.fittingSize
    }

    @MainActor
    func testInlineMenuLabelGrowsAtOneSixtyPercent() {
        let menu = Menu {
            Button("x") {}
        } label: {
            ComposerInlineMenuLabel(
                title: "kimi-2.6",
                isDisabled: false,
                isPrimary: true,
                maxTextWidth: 140
            )
        }
        .menuStyle(.borderlessButton)
        .menuIndicator(.hidden)
        .fixedSize()

        let size100 = fittingSize(menu, textScale: 1.0)
        let size160 = fittingSize(menu, textScale: 1.6)
        XCTAssertGreaterThan(size100.width, 0)
        XCTAssertGreaterThan(size160.width, size100.width, "160% 时文本宽度必须放大（原缺陷为 98→94 反缩）")
        XCTAssertGreaterThan(size160.height, size100.height, "160% 时行高必须放大")
        XCTAssertGreaterThanOrEqual(size160.width / size100.width, 1.35)
        XCTAssertGreaterThanOrEqual(size160.height / size100.height, 1.5)
    }

    @MainActor
    func testSubtlePillLabelAlsoGrowsAtOneSixtyPercent() {
        let menu = Menu {
            Button("x") {}
        } label: {
            ComposerInlineMenuLabel(
                title: "最大",
                isDisabled: false,
                isPrimary: true,
                isSubtlePill: true,
                maxTextWidth: 52
            )
        }
        .menuStyle(.borderlessButton)
        .menuIndicator(.hidden)
        .fixedSize()

        let size100 = fittingSize(menu, textScale: 1.0)
        let size160 = fittingSize(menu, textScale: 1.6)
        XCTAssertGreaterThan(size160.width, size100.width)
        XCTAssertGreaterThan(size160.height, size100.height)
    }
    #endif
}
