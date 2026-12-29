import Foundation
import XCTest
@testable import FachuanKit
@testable import FachuanKitUI
#if os(macOS)
import AppKit
#endif

/// MAC-07 流式→静态统一 TextKit 2 管线回归：
/// - 120 段中文合同审查流式推进到 done，闭合段落高度差严格 0.0pt；
/// - 追加尾块 / 尾块闭合并入 TextKit 容器 / 重建时 `selectedRange` 不丢失；
/// - >4,000 字符切换非连续视口布局；空/单块/全闭合边界；原文不丢字不重复。
final class StreamingLayoutStabilityTests: XCTestCase {
    private func sampleBlock(_ index: Int) -> MarkdownBlock {
        .paragraph("第\(index)段：示例甲公司应于约定期限内支付货款，逾期按日万分之五承担违约责任。")
    }

    // MARK: - 1. 120 段中文合同审查：done 翻转高度差 0.0pt

    func testStreaming120ChineseParagraphsHeightDeltaAtDoneIsZero() {
        let blocks = (1...120).map(sampleBlock)
        let width: CGFloat = 480
        var document = StreamingTextKitDocument()

        for count in 1...120 {
            let prefix = Array(blocks.prefix(count))
            let change = document.apply(blocks: prefix, streaming: true)
            let expected = UnifiedMarkdownHeightModel.stackedHeight(prefix, width: width, textScale: 1.0)
            XCTAssertEqual(document.stableHeight(forWidth: width, textScale: 1.0), expected, accuracy: 0.0001,
                           "第 \(count) 帧稳定高度必须等于全文块堆叠高度")
            XCTAssertEqual(document.closedBlocks.count, count - 1, "前 \(count - 1) 块已闭合进入 TextKit 容器")
            XCTAssertEqual(document.tailBlock, blocks[count - 1], "最后一块必须保持为活跃尾块")
            XCTAssertEqual(change, count == 1 ? .tailChanged : .appended(1))
        }
        XCTAssertEqual(document.rebuildCount, 0, "流式推进不得触发重建")

        let before = document.stableHeight(forWidth: width, textScale: 1.0)
        XCTAssertGreaterThan(before, 0)
        let doneChange = document.apply(blocks: blocks, streaming: false)
        XCTAssertEqual(doneChange, .appended(1), "尾块闭合必须增量并入 TextKit 容器而非重建")
        XCTAssertNil(document.tailBlock)
        XCTAssertEqual(document.closedBlocks.count, 120)
        let after = document.stableHeight(forWidth: width, textScale: 1.0)
        XCTAssertEqual(after - before, 0.0, "streaming: true → false 翻转前后闭合段落高度差必须严格 0.0pt")
        XCTAssertEqual(document.rebuildCount, 0)
    }

    // MARK: - 2. 流式追加尾部时已有选中范围不丢失

    func testSelectedRangeSurvivesStreamingTailAppends() {
        let blocks = (1...6).map(sampleBlock)
        var document = StreamingTextKitDocument()
        document.apply(blocks: Array(blocks.prefix(3)), streaming: true)
        let selection = NSRange(location: 3, length: 14)
        XCTAssertLessThanOrEqual(NSMaxRange(selection), document.closedCharacterLength)
        document.selectedRange = selection

        for count in 4...6 {
            let change = document.apply(blocks: Array(blocks.prefix(count)), streaming: true)
            XCTAssertEqual(change, .appended(1))
            XCTAssertEqual(document.selectedRange, selection, "追加尾块不得重置或丢失已有选区")
        }

        let closedSix = Array(blocks.prefix(6))
        var tail = MarkdownBlock.paragraph("尾段初稿。")
        XCTAssertEqual(document.apply(blocks: closedSix + [tail], streaming: true), .appended(1))
        XCTAssertEqual(document.selectedRange, selection)
        for step in 1...5 {
            tail = .paragraph("尾段第\(step)次续写：" + String(repeating: "补充", count: step * 3))
            let change = document.apply(blocks: closedSix + [tail], streaming: true)
            XCTAssertEqual(change, .tailChanged)
            XCTAssertEqual(document.selectedRange, selection, "尾块内容持续增长时选区必须保持不变")
        }
    }

    // MARK: - 3. 尾部闭合并入容器后选区保持

    func testSelectedRangeSurvivesTailClosureIntoContainer() {
        let blocks = (1...4).map(sampleBlock)
        var document = StreamingTextKitDocument()
        document.apply(blocks: Array(blocks.prefix(3)), streaming: true)
        let selection = NSRange(location: 5, length: 20)
        XCTAssertLessThanOrEqual(NSMaxRange(selection), document.closedCharacterLength)
        document.selectedRange = selection
        let closedLengthBefore = document.closedCharacterLength

        let change = document.apply(blocks: Array(blocks.prefix(3)), streaming: false)
        XCTAssertEqual(change, .appended(1), "尾块闭合只增量并入容器")
        XCTAssertNil(document.tailBlock)
        XCTAssertEqual(document.selectedRange, selection, "尾块并入后选区必须原样保持")
        XCTAssertEqual(document.closedCharacterLength,
                       closedLengthBefore + 1 + UnifiedMarkdownBlockText.rawText(of: blocks[2]).utf16.count)
        XCTAssertEqual(document.fullText, UnifiedMarkdownBlockText.joined(Array(blocks.prefix(3))))

        var direct = StreamingTextKitDocument()
        let directSelection = NSRange(location: 2, length: 6)
        direct.selectedRange = directSelection
        let first = direct.appendClosed(block: blocks[0])
        XCTAssertFalse(first.insertedSeparator)
        XCTAssertFalse(first.clearedTail)
        let second = direct.appendClosed(block: blocks[1])
        XCTAssertTrue(second.insertedSeparator)
        direct.setTail(blocks[2])
        XCTAssertEqual(direct.selectedRange, directSelection)
        let third = direct.appendClosed(block: blocks[2])
        XCTAssertTrue(third.clearedTail, "尾块闭合必须清空 tail，避免原文重复")
        XCTAssertNil(direct.tailBlock)
        XCTAssertEqual(direct.selectedRange, directSelection)
        XCTAssertEqual(direct.fullText, UnifiedMarkdownBlockText.joined([blocks[0], blocks[1], blocks[2]]))
    }

    // MARK: - 4. >4,000 字符切换非连续视口布局

    func testNonContiguousViewportLayoutSwitchesBeyond4000Characters() {
        XCTAssertEqual(UnifiedTextKit2LayoutPolicy.nonContiguousCharacterThreshold, 4000)
        XCTAssertFalse(UnifiedTextKit2LayoutPolicy.usesNonContiguousLayout(characterCount: 0))
        XCTAssertFalse(UnifiedTextKit2LayoutPolicy.usesNonContiguousLayout(characterCount: 4000))
        XCTAssertTrue(UnifiedTextKit2LayoutPolicy.usesNonContiguousLayout(characterCount: 4001))

        var document = StreamingTextKitDocument()
        document.apply(blocks: [.paragraph(String(repeating: "甲", count: 4000))], streaming: false)
        XCTAssertEqual(document.totalCharacterCount, 4000)
        XCTAssertEqual(document.layoutMode, .contiguous)

        document.apply(blocks: [.paragraph(String(repeating: "甲", count: 4001))], streaming: false)
        XCTAssertEqual(document.totalCharacterCount, 4001)
        XCTAssertEqual(document.layoutMode, .nonContiguous)

        var streaming = StreamingTextKitDocument()
        streaming.apply(
            blocks: [.paragraph(String(repeating: "乙", count: 3900)),
                     .paragraph(String(repeating: "丙", count: 150))],
            streaming: true
        )
        XCTAssertEqual(streaming.totalCharacterCount, 4051)
        XCTAssertEqual(streaming.layoutMode, .nonContiguous, "闭合前缀 + 尾块合计超阈值同样切换非连续布局")
    }

    // MARK: - 5. 空 blocks / 单 block / 全闭合流式

    func testEmptySingleBlockAndFullyClosedStreamingCases() {
        let emptySplit = UnifiedMarkdownSegmenter.split(blocks: [], streaming: true)
        XCTAssertEqual(emptySplit.closedBlocks, [])
        XCTAssertNil(emptySplit.tailBlock)
        var empty = StreamingTextKitDocument()
        XCTAssertEqual(empty.apply(blocks: [], streaming: true), .unchanged)
        XCTAssertEqual(empty.stableHeight(forWidth: 480), 0)
        XCTAssertEqual(empty.fullText, "")
        XCTAssertEqual(empty.layoutMode, .contiguous)

        let single = sampleBlock(1)
        let singleSplit = UnifiedMarkdownSegmenter.split(blocks: [single], streaming: true)
        XCTAssertEqual(singleSplit.closedBlocks, [])
        XCTAssertEqual(singleSplit.tailBlock, single)
        var one = StreamingTextKitDocument()
        XCTAssertEqual(one.apply(blocks: [single], streaming: true), .tailChanged)
        let streamingHeight = one.stableHeight(forWidth: 480)
        XCTAssertGreaterThan(streamingHeight, 0)
        XCTAssertEqual(one.apply(blocks: [single], streaming: false), .appended(1))
        XCTAssertNil(one.tailBlock)
        XCTAssertEqual(one.stableHeight(forWidth: 480) - streamingHeight, 0.0, "单块 done 翻转也必须 0pt")
        XCTAssertEqual(one.fullText, UnifiedMarkdownBlockText.rawText(of: single))

        let blocks = (1...5).map(sampleBlock)
        let closedSplit = UnifiedMarkdownSegmenter.split(blocks: blocks, streaming: false)
        XCTAssertEqual(closedSplit.closedBlocks, blocks)
        XCTAssertNil(closedSplit.tailBlock)
        var closedDoc = StreamingTextKitDocument()
        XCTAssertEqual(closedDoc.apply(blocks: blocks, streaming: false), .appended(5))
        XCTAssertNil(closedDoc.tailBlock)
        XCTAssertEqual(closedDoc.stableHeight(forWidth: 480),
                       UnifiedMarkdownHeightModel.stackedHeight(blocks, width: 480, textScale: 1.0))
        XCTAssertEqual(closedDoc.fullText, UnifiedMarkdownBlockText.joined(blocks))
    }

    // MARK: - 6. 原文不变（不丢字、不重复）

    func testOriginalTextIsPreservedWithoutLossOrDuplicationWhileStreaming() {
        let headerBlocks: [MarkdownBlock] = [
            .heading(level: 2, text: "一、合同审查结论"),
            .paragraph("示例甲公司应于约定期限内支付首期货款。"),
            .bullet(["核对交付清单", "核对验收单"]),
            .quote("依据合同第 12 条。"),
        ]
        let tailSource = "示例甲公司逾期支付的，应按合同约定承担违约责任。"
        var document = StreamingTextKitDocument()

        for index in headerBlocks.indices {
            let frame = Array(headerBlocks.prefix(index + 1))
            document.apply(blocks: frame, streaming: true)
            XCTAssertEqual(document.fullText, UnifiedMarkdownBlockText.joined(frame), "结构化块流式不得丢字或重复")
        }
        for length in 1...tailSource.count {
            let frame = headerBlocks + [.paragraph(String(tailSource.prefix(length)))]
            document.apply(blocks: frame, streaming: true)
            XCTAssertEqual(document.fullText, UnifiedMarkdownBlockText.joined(frame), "尾块第 \(length) 字不得丢字/重复")
        }
        let finalBlocks = headerBlocks + [.paragraph(tailSource)]
        let doneChange = document.apply(blocks: finalBlocks, streaming: false)
        XCTAssertEqual(doneChange, .appended(1))
        XCTAssertEqual(document.fullText, UnifiedMarkdownBlockText.joined(finalBlocks))
        XCTAssertEqual(document.fullText.components(separatedBy: tailSource).count - 1, 1, "尾段原文只能出现一次")
        XCTAssertEqual(document.closedBlocks, finalBlocks)
        XCTAssertNil(document.tailBlock)
        XCTAssertEqual(document.appendCount, finalBlocks.count)
        XCTAssertEqual(document.rebuildCount, 0)
    }

    // MARK: - 7. 真实 TextKit 2 视图：增量 append、选区保持、>4000 视口切换

    #if os(macOS)
    @MainActor
    func testTextKit2RepresentableAppendsIncrementallyAndKeepsSelection() {
        let blocks = (1...4).map(sampleBlock)
        let first = UnifiedTextKit2Representable(
            blocks: Array(blocks.prefix(2)), textScale: 1.0, knownCitations: [],
            onCitationTap: nil, onQuoteSelection: { _ in }, onCopy: nil
        )
        let coordinator = first.makeCoordinator()
        let textView = UnifiedTextKit2TextView(usingTextLayoutManager: true)
        coordinator.textView = textView
        coordinator.update(in: textView)

        XCTAssertNotNil(textView.textLayoutManager, "必须使用 TextKit 2，不得回退 TextKit 1")
        XCTAssertNotNil(textView.textContentStorage)
        let expectedTwo = UnifiedMarkdownDocumentBuilder.build(
            blocks: Array(blocks.prefix(2)), knownCitations: [], textScale: 1.0
        )
        XCTAssertEqual(textView.string, expectedTwo.string)
        XCTAssertEqual(coordinator.sync.appendOperationCount, 2)
        XCTAssertEqual(coordinator.sync.rebuildOperationCount, 0)
        XCTAssertFalse(coordinator.usesNonContiguousViewport)

        let selection = NSRange(location: 2, length: 10)
        XCTAssertLessThanOrEqual(NSMaxRange(selection), (textView.string as NSString).length)
        textView.setSelectedRange(selection)

        coordinator.parent = UnifiedTextKit2Representable(
            blocks: blocks, textScale: 1.0, knownCitations: [],
            onCitationTap: nil, onQuoteSelection: { _ in }, onCopy: nil
        )
        coordinator.update(in: textView)
        let expectedFour = UnifiedMarkdownDocumentBuilder.build(blocks: blocks, knownCitations: [], textScale: 1.0)
        XCTAssertEqual(textView.string, expectedFour.string, "增量追加后全文必须与一次性构建一致，不丢字不重复")
        XCTAssertEqual(textView.selectedRange(), selection, "增量追加不得重置已有选区")
        XCTAssertEqual(coordinator.sync.appendOperationCount, 4)
        XCTAssertEqual(coordinator.sync.rebuildOperationCount, 0)
        XCTAssertNotNil(textView.textLayoutManager)

        coordinator.parent = UnifiedTextKit2Representable(
            blocks: [.paragraph(String(repeating: "甲", count: 4001))], textScale: 1.0, knownCitations: [],
            onCitationTap: nil, onQuoteSelection: nil, onCopy: nil
        )
        coordinator.update(in: textView)
        XCTAssertTrue(coordinator.usesNonContiguousViewport, ">4,000 字符必须切换非连续视口布局")
        XCTAssertNotNil(textView.textLayoutManager)

        // FIX-5：⌘F 查找高亮只写渲染属性，不改 textStorage，且命中范围覆盖关键词
        let messages = [sampleBlock(1), sampleBlock(2)]
        coordinator.parent = UnifiedTextKit2Representable(
            blocks: messages, textScale: 1.0, knownCitations: [],
            onCitationTap: nil, onQuoteSelection: nil, onCopy: nil, searchQuery: "违约"
        )
        coordinator.update(in: textView)
        let storageBefore = textView.string
        let match = SearchMatchScanner.matches(in: storageBefore, query: "违约")
        XCTAssertFalse(match.ranges.isEmpty, "示例正文应命中「违约」")
        XCTAssertEqual(textView.string, storageBefore, "查找高亮不得改动 textStorage 文本")
    }

    @MainActor
    func testSearchHighlightOnlyTouchesRenderingAttributes() {
        guard let textView = UnifiedTextKit2TextView(usingTextLayoutManager: true) as NSTextView?,
              let storage = textView.textStorage else {
            XCTFail("TextKit 2 视图缺少 textStorage")
            return
        }
        storage.append(NSAttributedString(string: "第一条 违约条款无效；第二条 违约责任成立。"))
        var state = UnifiedTextKit2SearchHighlight.State()
        XCTAssertFalse(UnifiedTextKit2SearchHighlight.apply(query: nil, to: textView, state: &state))
        XCTAssertFalse(UnifiedTextKit2SearchHighlight.apply(query: " ", to: textView, state: &state, force: true))
        let changed = UnifiedTextKit2SearchHighlight.apply(query: "违约", to: textView, state: &state)
        XCTAssertTrue(changed)
        XCTAssertEqual(textView.string, "第一条 违约条款无效；第二条 违约责任成立。")
        XCTAssertEqual(state.query, "违约")
        XCTAssertEqual(state.highlightedLength, storage.length)
        // 同一查询词、正文长度不变时二次调用短路（不重复扫描/重绘）
        XCTAssertFalse(UnifiedTextKit2SearchHighlight.apply(query: "违约", to: textView, state: &state))
        XCTAssertTrue(UnifiedTextKit2SearchHighlight.apply(query: "违约", to: textView, state: &state, force: true))
        // 清空查询词：清除高亮并复位状态
        XCTAssertTrue(UnifiedTextKit2SearchHighlight.apply(query: "  ", to: textView, state: &state))
        XCTAssertEqual(state.query, "")
        storage.append(NSAttributedString(string: "流式追加"))
        XCTAssertFalse(UnifiedTextKit2SearchHighlight.apply(query: "", to: textView, state: &state, force: true))
    }
    #endif
}
