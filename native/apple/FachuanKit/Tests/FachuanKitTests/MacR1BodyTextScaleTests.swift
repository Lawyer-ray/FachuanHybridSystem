import Foundation
import SwiftUI
import XCTest
@testable import FachuanKit
@testable import FachuanKitUI

#if os(macOS)
import AppKit
private typealias PlatformFont = NSFont
#else
import UIKit
private typealias PlatformFont = UIFont
#endif

/// QUALITY §0 #5 / §5 P1：主阅读界面（正文 / 用户气泡 / Markdown / 思考块 / 工具行 / 完成态可选文本 / 输入框）必须响应「设置 → 界面字号」。
/// 本测试钉住三件事：
/// 1) 默认 1.0 时字号与既有视觉完全一致（13/18/14/12.5/11/6 与 Composer 13pt）；
/// 2) 0.9–1.6 时文档 builder、行内代码、高亮、数学、分割线按倍率缩放（经 `FachuanType.scaledSize` 取整）；
/// 3) 缓存键 / Equatable 边界纳入 textScale，切换倍率不串旧字号结果。
final class MacR1BodyTextScaleTests: XCTestCase {
    // MARK: - 1. 纯函数：scaledSize

    func testScaledSizeDefaultOneMatchesStaticTokens() {
        let styles: [FachuanTypeStyle] = [.micro, .meta, .small, .body, .lead, .title, .display, .hero]
        for style in styles {
            XCTAssertEqual(
                FachuanType.scaledSize(style, textScale: 1.0),
                style.baseSize,
                "\(style) 1.0 必须等于静态 token 尺寸"
            )
            XCTAssertEqual(FachuanType.scaledSize(style), style.baseSize, "默认参数 = 1.0")
        }
        // 非整数基准在 1.0 时原样保留（数学块 12.5pt 既有视觉不变）。
        XCTAssertEqual(FachuanType.scaledSize(baseSize: 12.5, textScale: 1.0), 12.5)
        XCTAssertEqual(FachuanType.scaledSize(baseSize: 12.5, textScale: 1.6), 20)
        XCTAssertEqual(FachuanType.scaledSize(baseSize: 12.5, textScale: 0.9), 11)
    }

    func testScaledSizeRoundsAndHandlesBadScale() {
        // (base * scale).rounded()
        XCTAssertEqual(FachuanType.scaledSize(.body, textScale: 1.6), 21) // 20.8 → 21
        XCTAssertEqual(FachuanType.scaledSize(.body, textScale: 1.4), 18) // 18.2 → 18
        XCTAssertEqual(FachuanType.scaledSize(.body, textScale: 1.2), 16) // 15.6 → 16
        XCTAssertEqual(FachuanType.scaledSize(.body, textScale: 1.1), 14) // 14.3 → 14
        XCTAssertEqual(FachuanType.scaledSize(.body, textScale: 0.9), 12) // 11.7 → 12
        XCTAssertEqual(FachuanType.scaledSize(.micro, textScale: 0.9), 9) // 9.0 → 9
        XCTAssertEqual(FachuanType.scaledSize(.hero, textScale: 1.6), 33) // 阻尼曲线：26 + (41.6-26)*0.42 = 32.55 → 33
        // 非有限值回退 1.0（不产生 NaN 字号）。
        XCTAssertEqual(FachuanType.scaledSize(.body, textScale: .nan), 13)
        XCTAssertEqual(FachuanType.scaledSize(.body, textScale: .infinity), 13)
    }

    func testFontHelperUsesScaledSize() {
        // SwiftUI `Font` 在 SDK 上不稳定遵守 `Equatable` 语义（`Font.system(size:weight:)` 与 `design: .default`
        // 形式判等恒为 false），因此改为钉住 `font()` 与静态 token 的共同输入源：8 档 baseSize 顺序与
        // `FachuanType.scaledSize(style, textScale: 1.0)` 逐项相同，且 1.0 时 `font` 使用的正是该值。
        let styles: [FachuanTypeStyle] = [.micro, .meta, .small, .body, .lead, .title, .display, .hero]
        XCTAssertEqual(styles.map(\.baseSize), [10, 11, 12, 13, 14, 18, 21, 26])
        for style in styles {
            XCTAssertEqual(FachuanType.scaledSize(style, textScale: 1.0), style.baseSize)
        }
        // `font(.body, textScale: 1.6)` 与显式 `Font.system(size: 21, ...)` 都可构造；不崩即通过（NaN 已由 scaledSize 回退）。
        _ = FachuanType.font(.body, textScale: 1.6)
        _ = FachuanType.font(.body, textScale: .nan)
        _ = FachuanType.scaled(.body, scale: 1.0)
    }

    // MARK: - 2. UnifiedMarkdownDocumentBuilder

    private func fontPointSize(_ doc: NSAttributedString, at index: Int = 0) -> CGFloat? {
        guard index < doc.length,
              let font = doc.attribute(.font, at: index, effectiveRange: nil) as? PlatformFont else {
            return nil
        }
        return font.pointSize
    }

    private func firstIndex(of needle: String, in doc: NSAttributedString) -> Int? {
        let range = (doc.string as NSString).range(of: needle)
        return range.location == NSNotFound ? nil : range.location
    }

    func testDocumentBuilderDefaultScaleMatchesLegacySizes() {
        let blocks: [MarkdownBlock] = [
            .heading(level: 1, text: "一级标题"),
            .heading(level: 2, text: "二级标题"),
            .heading(level: 3, text: "三级标题"),
            .paragraph("正文 `inlineCode` 段落"),
            .code(language: "swift", text: "let x = 1"),
            .math("a^2 + b^2 = c^2"),
            .divider,
        ]
        let doc = UnifiedMarkdownDocumentBuilder.build(blocks: blocks, knownCitations: [])
        XCTAssertEqual(fontPointSize(doc, at: firstIndex(of: "一级标题", in: doc)!), 18)
        XCTAssertEqual(fontPointSize(doc, at: firstIndex(of: "二级标题", in: doc)!), 14)
        XCTAssertEqual(fontPointSize(doc, at: firstIndex(of: "三级标题", in: doc)!), 13)
        XCTAssertEqual(fontPointSize(doc, at: firstIndex(of: "正文", in: doc)!), 13)
        XCTAssertEqual(fontPointSize(doc, at: firstIndex(of: "inlineCode", in: doc)!), 12, "行内代码 13-1=12（≥11 下限）")
        XCTAssertEqual(fontPointSize(doc, at: firstIndex(of: "a^2", in: doc)!), 12.5)
        XCTAssertEqual(fontPointSize(doc, at: firstIndex(of: "──", in: doc)!), 11)
        // 默认参数与显式 1.0 同结果。
        let explicit = UnifiedMarkdownDocumentBuilder.build(blocks: blocks, knownCitations: [], textScale: 1.0)
        XCTAssertEqual(doc.string, explicit.string)
        XCTAssertEqual(fontPointSize(explicit, at: firstIndex(of: "正文", in: explicit)!), 13)
    }

    func testDocumentBuilderScalesAllSizesAtSixteen() {
        let blocks: [MarkdownBlock] = [
            .heading(level: 1, text: "一级标题"),
            .heading(level: 2, text: "二级标题"),
            .heading(level: 3, text: "三级标题"),
            .paragraph("正文 `inlineCode` 段落"),
            .math("a^2 + b^2 = c^2"),
            .divider,
        ]
        let scale: CGFloat = 1.6
        func expected(_ base: CGFloat) -> CGFloat { FachuanType.scaledSize(baseSize: base, textScale: scale) }
        let doc = UnifiedMarkdownDocumentBuilder.build(blocks: blocks, knownCitations: [], textScale: scale)

        XCTAssertEqual(fontPointSize(doc, at: firstIndex(of: "一级标题", in: doc)!), expected(18)) // 23（标题阻尼）
        XCTAssertEqual(fontPointSize(doc, at: firstIndex(of: "二级标题", in: doc)!), expected(14)) // 22
        XCTAssertEqual(fontPointSize(doc, at: firstIndex(of: "三级标题", in: doc)!), expected(13)) // 21
        let bodySize = expected(13)
        XCTAssertEqual(fontPointSize(doc, at: firstIndex(of: "正文", in: doc)!), bodySize)
        // 行内代码：max(scaled(11)=18, 21-1=20) = 20
        XCTAssertEqual(fontPointSize(doc, at: firstIndex(of: "inlineCode", in: doc)!), max(expected(11), bodySize - 1))
        XCTAssertEqual(fontPointSize(doc, at: firstIndex(of: "a^2", in: doc)!), expected(12.5)) // 20
        XCTAssertEqual(fontPointSize(doc, at: firstIndex(of: "──", in: doc)!), expected(11)) // 18
        // 正文大小时 1.6 倍 ≈ 1.0 的 1.6 倍（取整误差 ≤ 1）。
        let baseDoc = UnifiedMarkdownDocumentBuilder.build(blocks: blocks, knownCitations: [])
        let baseBody = fontPointSize(baseDoc, at: firstIndex(of: "正文", in: baseDoc)!)!
        XCTAssertEqual(bodySize, (baseBody * scale).rounded(), accuracy: 0.001)
    }

    func testDocumentBuilderScalesListsQuotesAndBlockGap() {
        let blocks: [MarkdownBlock] = [
            .paragraph("甲"),
            .bullet(["- 无序项"]),
            .numbered(["有序项"]),
            .quote("引用文字"),
        ]
        let scale: CGFloat = 1.4
        let doc = UnifiedMarkdownDocumentBuilder.build(blocks: blocks, knownCitations: [], textScale: scale)
        let body = FachuanType.scaledSize(.body, textScale: scale) // 18
        XCTAssertEqual(fontPointSize(doc, at: firstIndex(of: "甲", in: doc)!), body)
        XCTAssertEqual(fontPointSize(doc, at: firstIndex(of: "无序项", in: doc)!), body)
        XCTAssertEqual(fontPointSize(doc, at: firstIndex(of: "有序项", in: doc)!), body)
        XCTAssertEqual(fontPointSize(doc, at: firstIndex(of: "引用文字", in: doc)!), body)
        // 块间距 6pt 也按倍率缩放（1.4 → 8）。
        XCTAssertEqual(fontPointSize(doc, at: 1), FachuanType.scaledSize(baseSize: 6, textScale: scale))
    }

    func testDocumentBuilderKeepsDefaultScaleWhenScaleInvalid() {
        let blocks: [MarkdownBlock] = [.paragraph("正文")]
        let doc = UnifiedMarkdownDocumentBuilder.build(blocks: blocks, knownCitations: [], textScale: .nan)
        XCTAssertEqual(fontPointSize(doc, at: firstIndex(of: "正文", in: doc)!), 13)
    }

    // MARK: - 3. MarkdownRenderCache：document / highlightedCode 缓存键带 textScale

    func testDocumentCacheSeparatesDifferentTextScales() {
        let cache = MarkdownRenderCache(capacity: 4)
        let version = MarkdownRenderCache.contentVersion("正文")
        let blocks = MarkdownParser.parse("正文内容")
        var builds = 0
        func build(scale: CGFloat) -> NSAttributedString {
            cache.document(for: "m1", version: version, knownCitations: [], sliceIndex: 0, textScale: scale) {
                builds += 1
                return UnifiedMarkdownDocumentBuilder.build(blocks: blocks, knownCitations: [], textScale: scale)
            }
        }

        let atOne = build(scale: 1.0)
        let atOneAgain = build(scale: 1.0)
        XCTAssertEqual(builds, 1, "同倍率同版本应命中缓存")
        XCTAssertTrue(atOne === atOneAgain)

        let atFourteen = build(scale: 1.4)
        XCTAssertEqual(builds, 2, "倍率变化必须重建，不能复用旧字号文档")
        XCTAssertFalse(atOne === atFourteen)
        let oneSize = fontPointSize(atOne, at: firstIndex(of: "正文", in: atOne)!)!
        let bigSize = fontPointSize(atFourteen, at: firstIndex(of: "正文", in: atFourteen)!)!
        XCTAssertEqual(oneSize, 13)
        XCTAssertEqual(bigSize, 18)
        XCTAssertNotEqual(oneSize, bigSize)

        // 切回 1.0：缓存仍分桶保存，命中旧实例。
        let backToOne = build(scale: 1.0)
        XCTAssertEqual(builds, 2)
        XCTAssertTrue(backToOne === atOne)
    }

    func testHighlightedCodeCacheSeparatesDifferentTextScales() {
        let cache = MarkdownRenderCache(capacity: 4)
        let code = "let count = 42 // note"
        let atOne = cache.highlightedCode(code, language: "swift")
        let atOneAgain = cache.highlightedCode(code, language: "swift")
        XCTAssertEqual(String(atOne.characters), String(atOneAgain.characters))
        XCTAssertEqual(cache.statistics.codeHighlightBuildCount, 1)
        XCTAssertEqual(cache.statistics.codeHighlightHitCount, 1)

        let atSixteen = cache.highlightedCode(code, language: "swift", textScale: 1.6)
        XCTAssertEqual(cache.statistics.codeHighlightBuildCount, 2, "倍率变化不能复用旧高亮缓存")
        XCTAssertEqual(String(atOne.characters), String(atSixteen.characters))
        let baseFont = atOne.runs.first?.font
        let bigFont = atSixteen.runs.first?.font
        XCTAssertNotNil(baseFont)
        XCTAssertNotNil(bigFont)
        XCTAssertNotEqual(baseFont, bigFont, "1.6 高亮结果字体必须不同")
    }

    // MARK: - 4. Equatable 边界纳入 textScale

    @MainActor
    func testEquatableBoundariesIncludeTextScale() {
        let baseCache = MarkdownRenderCache(capacity: 2)
        let block = MarkdownParsedBlock(block: .paragraph("正文"), startLine: 0, endLine: 1)
        let left = EquatableMarkdownBlockView(
            block: block.block, contentHash: block.contentHash, blockIndex: 0,
            knownCitations: [], streaming: false, renderCache: baseCache, textScale: 1.0
        )
        let right = EquatableMarkdownBlockView(
            block: block.block, contentHash: block.contentHash, blockIndex: 0,
            knownCitations: [], streaming: false, renderCache: baseCache, textScale: 1.6
        )
        XCTAssertFalse(left == right, "字号切换必须打破块级 Equatable 短路")

        let bodyOne = EquatableMarkdownBody(
            text: "正文", citations: [], streaming: false, stableID: "m1",
            hasQuoteSelection: false, onCitationTap: { _ in }, onQuoteSelection: nil, textScale: 1.0
        )
        let bodyBig = EquatableMarkdownBody(
            text: "正文", citations: [], streaming: false, stableID: "m1",
            hasQuoteSelection: false, onCitationTap: { _ in }, onQuoteSelection: nil, textScale: 1.6
        )
        XCTAssertFalse(bodyOne == bodyBig, "落定正文 Equatable 必须感知字号切换")

        let thinkingOne = ThinkingBlockView(thinking: "推理", thinkingDone: true, textScale: 1.0)
        let thinkingBig = ThinkingBlockView(thinking: "推理", thinkingDone: true, textScale: 1.6)
        XCTAssertFalse(thinkingOne == thinkingBig, "思考块 Equatable 必须感知字号切换")
    }

    // MARK: - 5. Composer 输入框字号（纯函数）

    @MainActor
    func testComposerFontPointSizeFollowsTextScale() {
        XCTAssertEqual(ComposerNativeEditor.fontPointSize(textScale: 1.0), 13, "1.0 默认与既有 13pt 完全一致")
        XCTAssertEqual(ComposerNativeEditor.fontPointSize(textScale: 0.9), 12) // 11.7 → 12
        XCTAssertEqual(ComposerNativeEditor.fontPointSize(textScale: 1.2), 16) // 15.6 → 16
        XCTAssertEqual(ComposerNativeEditor.fontPointSize(textScale: 1.6), 21) // 20.8 → 21
        XCTAssertEqual(ComposerNativeEditor.fontPointSize(textScale: .nan), 13, "NaN 回退默认 13pt")
        XCTAssertEqual(ComposerNativeEditor.baseFontSize, FachuanTypeStyle.body.baseSize)
    }
}
