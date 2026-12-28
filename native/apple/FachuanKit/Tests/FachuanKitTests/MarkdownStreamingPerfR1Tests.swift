import Foundation
import XCTest
@testable import FachuanKit
@testable import FachuanKitUI
#if os(macOS)
import AppKit
#endif

/// 流式 Markdown 热路径回归（macOS 质量审查 R1 · P0-1/P0-2/P0-3）：
/// - `MarkdownRenderCache.snapshot` 流式增量命中走 UTF-8 字节前缀（`memcmp`），不再每帧全文 `==`；
/// - 增量返回的快照直接复用内部 `[MarkdownParsedBlock]` 且 `version` 与全文 FNV-1a 一致；
/// - `MarkdownParsedBlock.contentHash` / `EquatableMarkdownBlockView.==` 语义；
/// - `SelectableMarkdownView` 首次同步与跨回收不重复 `setAttributedString`。
final class MarkdownStreamingPerfR1Tests: XCTestCase {

    // MARK: - 1. 流式增量命中 + 与全量 parse 行为等价

    func testStreamingIncrementalSnapshotsMatchOneShotParseAndStayOnIncrementalPath() {
        let cache = MarkdownRenderCache(capacity: 8)
        let pieces = [
            "# 结论\n",
            "\n第一段：**原告：**张三 [K1] 主张违约金。\n",
            "\n| 项 | 情况 |\n",
            "|---|---|\n",
            "| 名称 | 示例委托 |\n",
            "| 收费 | 前期 5 万 + 回款 8% |\n",
            "\n- 第一项\n",
            "- 第二项\n",
            "\n```swift\n",
            "let a = 1\n",
            "let b = 2\n",
            "```\n",
            "\n> 注意：仅为示例。\n",
            "\n1. 先核对台账\n",
            "2. 再发催告函\n",
            "\n$$\n",
            "x^2 + y^2 = z^2\n",
            "$$\n",
            "\n---\n",
            "\n收尾段（流式追加）。"
        ]

        var accumulated = ""
        var frameCount = 0
        for piece in pieces {
            accumulated += piece
            frameCount += 1
            let snapshot = cache.snapshot(for: "stream-1", text: accumulated, streaming: true)
            let expected = MarkdownParser.parse(accumulated, streaming: true)
            XCTAssertEqual(
                snapshot.blocks.map(\.block),
                expected,
                "第 \(frameCount) 帧增量结果必须与无缓存全量 parse 一致：\(accumulated.debugDescription)"
            )
            XCTAssertEqual(
                snapshot.version,
                MarkdownRenderCache.contentVersion(accumulated),
                "增量续算的 FNV-1a 版本号必须等于全文 hash"
            )
        }

        let stats = cache.statistics
        XCTAssertEqual(stats.fullParseCount, 1, "仅首帧全量 parse，后续帧全部应走增量命中")
        XCTAssertEqual(stats.incrementalParseCount, frameCount - 1)

        // 同帧复读：先比缓存字节数，长度一致再精确相等 → 命中不再 parse。
        let repeated = cache.snapshot(for: "stream-1", text: accumulated, streaming: true)
        XCTAssertEqual(repeated.blocks.map(\.block), MarkdownParser.parse(accumulated, streaming: true))
        let afterRepeat = cache.statistics
        XCTAssertEqual(afterRepeat.hitCount, 1)
        XCTAssertEqual(afterRepeat.fullParseCount, 1)
        XCTAssertEqual(afterRepeat.incrementalParseCount, frameCount - 1)
    }

    // MARK: - 2. 非前缀编辑 / 非流式仍走精确相等与全量校正

    func testNonPrefixEditAndNonStreamingStillUseExactMatchAndFullParse() {
        let cache = MarkdownRenderCache(capacity: 4)
        let base = "第一段\n\n第二段"
        _ = cache.snapshot(for: "edit-1", text: base, streaming: true)

        // 同长度但内容不同：不得命中，也不得走增量。
        let sameLengthDifferent = "第一段\n\n第三段"
        let edited = cache.snapshot(for: "edit-1", text: sameLengthDifferent, streaming: true)
        XCTAssertEqual(edited.blocks.map(\.block), MarkdownParser.parse(sameLengthDifferent, streaming: true))
        XCTAssertEqual(cache.statistics.fullParseCount, 2)
        XCTAssertEqual(cache.statistics.incrementalParseCount, 0)

        // 前缀同但长度更短（截断/回退）：不得走增量，必须全量。
        let shorter = "第一段"
        let truncated = cache.snapshot(for: "edit-1", text: shorter, streaming: true)
        XCTAssertEqual(truncated.blocks.map(\.block), MarkdownParser.parse(shorter, streaming: true))
        XCTAssertEqual(cache.statistics.fullParseCount, 3)
        XCTAssertEqual(cache.statistics.incrementalParseCount, 0)

        // 非流式：相同文本命中（精确相等），不同文本全量。
        _ = cache.snapshot(for: "edit-1", text: shorter, streaming: false)
        XCTAssertEqual(cache.statistics.fullParseCount, 4, "streaming 状态变化需收尾全量校正")
        let hitsBefore = cache.statistics.hitCount
        let sameAgain = cache.snapshot(for: "edit-1", text: shorter, streaming: false)
        XCTAssertEqual(sameAgain.blocks.map(\.block), MarkdownParser.parse(shorter))
        XCTAssertEqual(cache.statistics.hitCount, hitsBefore + 1)
        XCTAssertEqual(sameAgain.version, MarkdownRenderCache.contentVersion(shorter))

        let nonStreamingEdit = "第一段（改）"
        let updated = cache.snapshot(for: "edit-1", text: nonStreamingEdit, streaming: false)
        XCTAssertEqual(updated.blocks.map(\.block), MarkdownParser.parse(nonStreamingEdit))
        XCTAssertEqual(cache.statistics.fullParseCount, 5)
        XCTAssertEqual(cache.statistics.incrementalParseCount, 0)
    }

    // MARK: - 3. 跨片 CRLF 的字节前缀 / 字节 suffix / 版本续算

    func testSplitCRLFBytesStayEquivalentAndHashExtendingMatchesConcatenation() {
        let cache = MarkdownRenderCache(capacity: 4)
        let pieces = [
            "## 结论\r",
            "\n第一段说明。\r",
            "\n\r\n1. 条目一\r",
            "\n2. 条目二\n3. 条目三"
        ]
        var accumulated = ""
        for piece in pieces {
            let before = accumulated
            accumulated += piece
            XCTAssertEqual(
                MarkdownStableHash.extending(MarkdownStableHash.hash(before), with: piece),
                MarkdownStableHash.hash(accumulated),
                "FNV-1a 可增量续算"
            )
            let snapshot = cache.snapshot(for: "crlf-r1", text: accumulated, streaming: true)
            XCTAssertEqual(snapshot.blocks.map(\.block), MarkdownParser.parse(accumulated, streaming: true))
            XCTAssertEqual(snapshot.version, MarkdownRenderCache.contentVersion(accumulated))
        }
        XCTAssertEqual(cache.statistics.fullParseCount, 1, "跨片 CRLF 也必须走增量分支")
        XCTAssertEqual(cache.statistics.incrementalParseCount, pieces.count - 1)
    }

    // MARK: - 4. contentHash 与 EquatableMarkdownBlockView 语义

    func testBlockContentHashEqualAndNotEqualSemantics() {
        let paragraphA = MarkdownParsedBlock(block: .paragraph("同一段文字"), startLine: 0, endLine: 2)
        let paragraphB = MarkdownParsedBlock(block: .paragraph("同一段文字"), startLine: 5, endLine: 7)
        XCTAssertEqual(paragraphA.contentHash, paragraphB.contentHash, "同内容不同行范围必须同 hash")
        XCTAssertEqual(paragraphA.contentHash, MarkdownParsedBlock.hash(.paragraph("同一段文字")))

        let paragraphChanged = MarkdownParsedBlock(block: .paragraph("同一段文字。"), startLine: 0, endLine: 2)
        XCTAssertNotEqual(paragraphA.contentHash, paragraphChanged.contentHash)

        // 块类型不同但文本相同：hash 必须不同（类型判别码参与）。
        let headingSameText = MarkdownParsedBlock(block: .heading(level: 2, text: "同一段文字"), startLine: 0, endLine: 1)
        let quoteSameText = MarkdownParsedBlock(block: .quote("同一段文字"), startLine: 0, endLine: 1)
        XCTAssertNotEqual(paragraphA.contentHash, headingSameText.contentHash)
        XCTAssertNotEqual(headingSameText.contentHash, quoteSameText.contentHash)

        // 字段边界：拼接无歧义的边界（"ab"+"c" 与 "a"+"bc" 不得碰撞）。
        let table1 = MarkdownParsedBlock(block: .table(header: ["ab"], rows: [["c"]]), startLine: 0, endLine: 2)
        let table2 = MarkdownParsedBlock(block: .table(header: ["a"], rows: [["bc"]]), startLine: 0, endLine: 2)
        XCTAssertNotEqual(table1.contentHash, table2.contentHash)
        let table3 = MarkdownParsedBlock(block: .table(header: ["ab"], rows: [["c"]]), startLine: 9, endLine: 11)
        XCTAssertEqual(table1.contentHash, table3.contentHash)

        let codeA = MarkdownParsedBlock(block: .code(language: "swift", text: "let x = 1"), startLine: 0, endLine: 3)
        let codeB = MarkdownParsedBlock(block: .code(language: "python", text: "let x = 1"), startLine: 0, endLine: 3)
        let codeC = MarkdownParsedBlock(block: .code(language: "swift", text: "let x = 1"), startLine: 4, endLine: 7)
        XCTAssertNotEqual(codeA.contentHash, codeB.contentHash)
        XCTAssertEqual(codeA.contentHash, codeC.contentHash)
        XCTAssertNotEqual(codeA.contentHash, MarkdownParsedBlock(block: .code(language: "swift", text: "let x = 2"), startLine: 0, endLine: 3).contentHash)

        let listA = MarkdownParsedBlock(block: .bullet(["a", "b"]), startLine: 0, endLine: 2)
        let listB = MarkdownParsedBlock(block: .bullet(["ab"]), startLine: 0, endLine: 1)
        let numbered = MarkdownParsedBlock(block: .numbered(["a", "b"]), startLine: 0, endLine: 2)
        XCTAssertNotEqual(listA.contentHash, listB.contentHash)
        XCTAssertNotEqual(listA.contentHash, numbered.contentHash)

        let math = MarkdownParsedBlock(block: .math("x^2"), startLine: 0, endLine: 1)
        let divider = MarkdownParsedBlock(block: .divider, startLine: 0, endLine: 1)
        XCTAssertNotEqual(math.contentHash, divider.contentHash)
    }

    @MainActor
    func testEquatableMarkdownBlockViewUsesContentHashInsteadOfDeepBlockCompare() {
        let cache = MarkdownRenderCache(capacity: 4)
        let block = MarkdownBlock.code(language: "swift", text: String(repeating: "let value = 1\n", count: 80))
        let parsedA = MarkdownParsedBlock(block: block, startLine: 0, endLine: 82)
        let parsedB = MarkdownParsedBlock(block: block, startLine: 0, endLine: 82)
        let changed = MarkdownParsedBlock(block: .code(language: "swift", text: String(repeating: "let value = 2\n", count: 80)), startLine: 0, endLine: 82)

        let base = EquatableMarkdownBlockView(
            block: parsedA.block,
            contentHash: parsedA.contentHash,
            blockIndex: 0,
            knownCitations: [1],
            streaming: true,
            renderCache: cache
        )
        let same = EquatableMarkdownBlockView(
            block: parsedB.block,
            contentHash: parsedB.contentHash,
            blockIndex: 0,
            knownCitations: [1],
            streaming: true,
            renderCache: cache
        )
        let differentText = EquatableMarkdownBlockView(
            block: changed.block,
            contentHash: changed.contentHash,
            blockIndex: 0,
            knownCitations: [1],
            streaming: true,
            renderCache: cache
        )
        let differentIndex = EquatableMarkdownBlockView(
            block: parsedB.block,
            contentHash: parsedB.contentHash,
            blockIndex: 1,
            knownCitations: [1],
            streaming: true,
            renderCache: cache
        )
        let differentStreaming = EquatableMarkdownBlockView(
            block: parsedB.block,
            contentHash: parsedB.contentHash,
            blockIndex: 0,
            knownCitations: [1],
            streaming: false,
            renderCache: cache
        )
        let differentCitations = EquatableMarkdownBlockView(
            block: parsedB.block,
            contentHash: parsedB.contentHash,
            blockIndex: 0,
            knownCitations: [2],
            streaming: true,
            renderCache: cache
        )

        XCTAssertTrue(base == same, "同内容块即便行范围不同也必须相等（跳过 SwiftUI diff）")
        XCTAssertFalse(base == differentText)
        XCTAssertFalse(base == differentIndex)
        XCTAssertFalse(base == differentStreaming)
        XCTAssertFalse(base == differentCitations)

        // 语义证明：== 只依赖 contentHash（+ 轻量字段），不读取 block 的 String 关联值。
        let forgedSameHashDifferentBlock = EquatableMarkdownBlockView(
            block: changed.block,
            contentHash: parsedA.contentHash,
            blockIndex: 0,
            knownCitations: [1],
            streaming: true,
            renderCache: cache
        )
        XCTAssertTrue(base == forgedSameHashDifferentBlock, "Equatable 边界按 hash 判等，不做 String 深比")
    }

    // MARK: - 5. SelectableMarkdownView：首次必同步、同实例不重复 set、高度缓存命中仍填充新视图

    #if os(macOS)
    @MainActor
    func testSelectableMarkdownCoordinatorSyncsOnceAndCacheHitStillPopulatesFreshTextView() {
        let cache = MarkdownRenderCache(capacity: 4)
        let doc = UnifiedMarkdownDocumentBuilder.build(
            blocks: MarkdownParser.parse("第一段中文分析与法规条文引用。\n\n第二段：**违约金**比例。"),
            knownCitations: []
        )

        func makeRepresentable() -> SelectableMarkdownRepresentable {
            SelectableMarkdownRepresentable(
                attributedText: doc,
                knownCitations: [],
                onCitationTap: nil,
                onQuoteSelection: nil,
                searchQuery: nil,
                maxHighlightMatches: SearchMatchScanner.defaultMaxMatches,
                renderCache: cache
            )
        }

        let first = makeRepresentable()
        let coordinator = first.makeCoordinator()
        let tv = SelectableMarkdownNSTextView()
        coordinator.textView = tv
        XCTAssertEqual(tv.string, "", "makeNSView 阶段不再冗余 setAttributedString")

        let size1 = coordinator.measureSize(for: doc, in: tv, width: 420)
        XCTAssertEqual(tv.string, doc.string, "measureSize 统一触发首次 sync，不能空白")
        XCTAssertEqual(coordinator.contentApplyCount, 1)
        XCTAssertEqual(cache.statistics.entryCount, 0, "仅高度写入，不应额外创建解析条目")

        // 同一文档实例再次测量：renderCache 命中，syncTracker 用 `===` 短路，不重复 set。
        let size2 = coordinator.measureSize(for: doc, in: tv, width: 420)
        XCTAssertEqual(coordinator.contentApplyCount, 1)
        XCTAssertEqual(size1.height, size2.height, accuracy: 0.001)
        XCTAssertTrue(coordinator.syncContentIfNeeded(doc, in: tv) == false)

        // LazyVStack 回收：新 Coordinator + 新 NSTextView，高度缓存命中但正文必须写入新视图。
        let second = makeRepresentable()
        let recycledCoordinator = second.makeCoordinator()
        let recycledTV = SelectableMarkdownNSTextView()
        recycledCoordinator.textView = recycledTV
        let size3 = recycledCoordinator.measureSize(for: doc, in: recycledTV, width: 420)
        XCTAssertEqual(recycledTV.string, doc.string, "高度命中历史缓存也必须把正文放进新建 NSTextView")
        XCTAssertEqual(recycledCoordinator.contentApplyCount, 1)
        XCTAssertEqual(size3.height, size1.height, accuracy: 0.001)

        let size4 = recycledCoordinator.measureSize(for: doc, in: recycledTV, width: 420)
        XCTAssertEqual(recycledCoordinator.contentApplyCount, 1)
        XCTAssertEqual(size3.height, size4.height, accuracy: 0.001)

        // 文档变更：必须重设并重新排版。
        let changed = UnifiedMarkdownDocumentBuilder.build(
            blocks: MarkdownParser.parse("更新后的正文，更长一些以触发高度变化。"),
            knownCitations: []
        )
        let changedRep = SelectableMarkdownRepresentable(
            attributedText: changed,
            knownCitations: [],
            onCitationTap: nil,
            onQuoteSelection: nil,
            searchQuery: nil,
            maxHighlightMatches: SearchMatchScanner.defaultMaxMatches,
            renderCache: cache
        )
        recycledCoordinator.parent = changedRep
        _ = recycledCoordinator.measureSize(for: changed, in: recycledTV, width: 420)
        XCTAssertEqual(recycledCoordinator.contentApplyCount, 2)
        XCTAssertEqual(recycledTV.string, changed.string)
    }

    @MainActor
    func testAttributedDocumentSyncTrackerLengthShortcutStillDetectsContentChange() {
        var tracker = AttributedDocumentSyncTracker()
        let a = NSAttributedString(string: "同样长度的正文甲")
        let b = NSAttributedString(string: "同样长度的正文乙")
        XCTAssertTrue(tracker.shouldApply(a))
        XCTAssertFalse(tracker.shouldApply(a))
        XCTAssertTrue(tracker.shouldApply(b), "同长度不同内容必须重新应用")
        let c = NSAttributedString(string: "短的")
        XCTAssertTrue(tracker.shouldApply(c))
        let d = NSAttributedString(string: "长一点的新正文句子")
        XCTAssertTrue(tracker.shouldApply(d))
    }
    #endif
}
