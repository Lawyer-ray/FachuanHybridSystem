import XCTest
import Foundation
@testable import FachuanKit
@testable import FachuanKitUI

final class MarkdownCacheTests: XCTestCase {
    // MARK: - 1. 缓存命中：相同文本不重算

    func testMarkdownRenderCacheSameTextHitsWithoutReparsing() {
        let cache = MarkdownRenderCache(capacity: 4)
        let text = "## 标题\n\n第一段\n\n第二段"

        let first = cache.blocks(for: "m1", text: text, streaming: true)
        let second = cache.blocks(for: "m1", text: text, streaming: true)

        XCTAssertEqual(first, second)
        let stats = cache.statistics
        XCTAssertEqual(stats.fullParseCount, 1)
        XCTAssertEqual(stats.hitCount, 1)
        XCTAssertEqual(stats.incrementalParseCount, 0)
        XCTAssertEqual(stats.entryCount, 1)
    }

    // MARK: - 2. 尾块增量：已闭合块复用，不全量重建

    func testMarkdownRenderCacheTailAppendReusesClosedBlocks() {
        let cache = MarkdownRenderCache(capacity: 4)
        let base = "## 标题\n\n第一段\n\n第二段"
        _ = cache.blocks(for: "m1", text: base, streaming: true)

        let appended = base + "继续"
        let blocks = cache.blocks(for: "m1", text: appended, streaming: true)

        XCTAssertEqual(blocks, [
            .heading(level: 2, text: "标题"),
            .paragraph("第一段"),
            .paragraph("第二段继续"),
        ])
        let stats = cache.statistics
        XCTAssertEqual(stats.fullParseCount, 1, "追加帧不应全量重建")
        XCTAssertEqual(stats.incrementalParseCount, 1)
        XCTAssertEqual(stats.lastReusedBlockCount, 2, "标题和第一段都应复用")
    }

    // MARK: - 3. 未闭合代码围栏保留重算窗口，闭合后复用

    func testMarkdownRenderCacheKeepsUnclosedFenceInReparseWindow() {
        let cache = MarkdownRenderCache(capacity: 4)

        _ = cache.blocks(for: "m1", text: "导语\n\n```swift\nlet a = 1", streaming: true)

        let frame2 = cache.blocks(
            for: "m1",
            text: "导语\n\n```swift\nlet a = 1\nlet b = 2",
            streaming: true
        )
        XCTAssertEqual(frame2, [
            .paragraph("导语"),
            .code(language: "swift", text: "let a = 1\nlet b = 2"),
        ])
        XCTAssertEqual(cache.statistics.incrementalParseCount, 1)
        XCTAssertEqual(cache.statistics.lastReusedBlockCount, 1, "围栏内必须留在重算窗口")

        let frame3Text = "导语\n\n```swift\nlet a = 1\nlet b = 2\n```\n后记"
        let frame3 = cache.blocks(for: "m1", text: frame3Text, streaming: true)
        XCTAssertEqual(frame3, [
            .paragraph("导语"),
            .code(language: "swift", text: "let a = 1\nlet b = 2"),
            .paragraph("后记"),
        ])
        XCTAssertEqual(cache.statistics.lastReusedBlockCount, 1)

        // 围栏已闭合且不再是尾块：下一帧应复用导语 + 代码块。
        let frame4 = cache.blocks(
            for: "m1",
            text: frame3Text + "，补一句",
            streaming: true
        )
        XCTAssertEqual(frame4, [
            .paragraph("导语"),
            .code(language: "swift", text: "let a = 1\nlet b = 2"),
            .paragraph("后记，补一句"),
        ])
        XCTAssertEqual(cache.statistics.lastReusedBlockCount, 2)
        XCTAssertEqual(cache.statistics.fullParseCount, 1)
    }

    // MARK: - 4. 流式表格跨帧（PIT-009）

    func testStreamingTableFramesStayTableAndFinalPassMatchesOneShot() {
        let cache = MarkdownRenderCache(capacity: 4)

        // 缺分隔行：流式先按表格排，不闪成段落。
        let headerOnly = cache.blocks(for: "t1", text: "| 项 | 情况 |", streaming: true)
        XCTAssertEqual(headerOnly, [.table(header: ["项", "情况"], rows: [])])

        let withSeparator = cache.blocks(
            for: "t1",
            text: "| 项 | 情况 |\n|---|---|",
            streaming: true
        )
        XCTAssertEqual(withSeparator, [.table(header: ["项", "情况"], rows: [])])

        let withRow = cache.blocks(
            for: "t1",
            text: "| 项 | 情况 |\n|---|---|\n| 名称 | 示例 |",
            streaming: true
        )
        XCTAssertEqual(
            withRow,
            [.table(header: ["项", "情况"], rows: [["名称", "示例"]])]
        )
        XCTAssertEqual(cache.statistics.fullParseCount, 1)
        XCTAssertEqual(cache.statistics.incrementalParseCount, 2)

        // 从未出现分隔行：流式帧按表格排，收尾全量校正回到一次性 parse（段落）。
        let unclosed = "| 项 | 情况 |\n| 名称 | 示例 |"
        let streaming = cache.blocks(for: "t2", text: unclosed, streaming: true)
        XCTAssertEqual(
            streaming,
            [.table(header: ["项", "情况"], rows: [["名称", "示例"]])]
        )

        let finalized = cache.blocks(for: "t2", text: unclosed, streaming: false)
        let oneShot = MarkdownParser.parse(unclosed)
        XCTAssertEqual(finalized, oneShot)
        XCTAssertEqual(finalized, [.paragraph("| 项 | 情况 |\n| 名称 | 示例 |")])
    }

    // MARK: - 5. 中文标点后的加粗（PIT-008）

    func testChinesePunctuationBoldPIT008() {
        let parsed = MarkdownInline.parse("这是**原告：**张三，以及**（重点）**说明")
        let text = String(parsed.characters)

        XCTAssertEqual(text, "这是原告：张三，以及（重点）说明")
        XCTAssertFalse(text.contains("\u{E000}"), "哨兵必须剥离干净")
        let boldCount = parsed.runs.filter {
            $0.inlinePresentationIntent?.contains(.stronglyEmphasized) == true
        }.count
        XCTAssertGreaterThanOrEqual(boldCount, 2, "中文标点两侧的 ** 都必须生效")
    }

    func testInlineCodeIsNotTouchedByEmphasisSentinel() {
        let prepared = MarkdownInline.prepare("用 `**原告：**` 原样展示")
        XCTAssertFalse(prepared.contains(MarkdownInline.sentinel), "行内代码内不插哨兵")

        let parsed = MarkdownInline.parse("`**原告：**`")
        XCTAssertEqual(String(parsed.characters), "**原告：**")
        let hasBold = parsed.runs.contains {
            $0.inlinePresentationIntent?.contains(.stronglyEmphasized) == true
        }
        XCTAssertFalse(hasBold)
    }

    // MARK: - 6. 表格 TSV 导出

    func testTableTSVExport() {
        let tsv = MarkdownExport.tableTSV(
            header: ["项", "情况"],
            rows: [
                ["名称", "示例委托"],
                ["备注", "含\t制表\n换行"],
                ["单列"],
            ]
        )
        XCTAssertEqual(
            tsv,
            "项\t情况\n名称\t示例委托\n备注\t含 制表 换行\n单列\t"
        )

        let block = MarkdownBlock.table(header: ["a", "b"], rows: [["x", "y"]])
        XCTAssertEqual(MarkdownExport.tableTSV(from: block), "a\tb\nx\ty")
        XCTAssertNil(MarkdownExport.tableTSV(from: .paragraph("不是表格")))
    }

    // MARK: - 7. 代码块复制 / 语言 / 代码不链接

    func testCodeBlockLanguageCopyAndNoCitationLinks() {
        let raw = "```swift\nlet cite = \"[K1]\"\nlet bold = \"**原告：**\"\n```"
        let blocks = MarkdownParser.parse(raw)
        XCTAssertEqual(blocks, [
            .code(language: "swift", text: "let cite = \"[K1]\"\nlet bold = \"**原告：**\""),
        ])
        XCTAssertEqual(MarkdownExport.codeLanguage(from: blocks[0]), "swift")
        XCTAssertEqual(
            MarkdownExport.codeCopyText(from: blocks[0]),
            "let cite = \"[K1]\"\nlet bold = \"**原告：**\""
        )

        let codeSpan = MarkdownCitationLinker.linkCitations(
            in: MarkdownInline.parse("`[K1]`"),
            known: [1]
        )
        XCTAssertEqual(String(codeSpan.characters), "[K1]")
        XCTAssertTrue(codeSpan.runs.allSatisfy { $0.link == nil }, "行内代码不生成 citation 链接")

        let mixed = MarkdownCitationLinker.linkCitations(
            in: MarkdownInline.parse("代码 `[K1]` 正文 [K1]"),
            known: [1]
        )
        XCTAssertEqual(mixed.runs.compactMap(\.link).count, 1, "只有代码外的 [K1] 变成链接")
    }

    // MARK: - 8. 缓存上限与 LRU 淘汰

    func testMarkdownRenderCacheEvictsLeastRecentlyUsedAtCapacity() {
        let cache = MarkdownRenderCache(capacity: 2)
        _ = cache.blocks(for: "a", text: "A")
        _ = cache.blocks(for: "b", text: "B")
        _ = cache.blocks(for: "a", text: "A") // 命中并刷新 a 的最近使用时间

        _ = cache.blocks(for: "c", text: "C") // 淘汰最久未用的 b
        var stats = cache.statistics
        XCTAssertEqual(stats.entryCount, 2)
        XCTAssertEqual(stats.evictionCount, 1)
        XCTAssertEqual(stats.hitCount, 1)
        XCTAssertEqual(stats.fullParseCount, 3)

        _ = cache.blocks(for: "a", text: "A")
        XCTAssertEqual(cache.statistics.hitCount, 2, "a 仍在缓存")

        let before = cache.statistics.fullParseCount
        _ = cache.blocks(for: "b", text: "B")
        stats = cache.statistics
        XCTAssertEqual(stats.fullParseCount, before + 1, "b 已被淘汰，需重新 parse")
        XCTAssertEqual(stats.entryCount, 2)
    }

    // MARK: - 9. 收尾全量校正与一次性 parse 同义

    func testFinalPassMatchesOneShotParseAndThenHits() {
        let cache = MarkdownRenderCache()
        _ = cache.blocks(for: "doc", text: "## 标题\n\n| 项 | 情况 |", streaming: true)
        _ = cache.blocks(
            for: "doc",
            text: "## 标题\n\n| 项 | 情况 |\n| 名称 | 示例 |",
            streaming: true
        )

        let finalText = "## 标题\n\n| 项 | 情况 |\n| 名称 | 示例 |\n\n收尾段落"
        let finalized = cache.blocks(for: "doc", text: finalText, streaming: false)
        XCTAssertEqual(finalized, MarkdownParser.parse(finalText))
        XCTAssertEqual(finalized.first, .heading(level: 2, text: "标题"))

        let hitsBefore = cache.statistics.hitCount
        _ = cache.blocks(for: "doc", text: finalText, streaming: false)
        XCTAssertEqual(cache.statistics.hitCount, hitsBefore + 1)
    }

    // MARK: - 10. 标题目录

    func testMarkdownOutlineProvidesStableHeadingAnchors() {
        let blocks = MarkdownParser.parse("# 一\n\n正文\n\n## 二\n\n### 三")
        let headings = MarkdownOutline.headings(in: blocks)

        XCTAssertEqual(headings.map(\.title), ["一", "二", "三"])
        XCTAssertEqual(headings.map(\.level), [1, 2, 3])
        XCTAssertEqual(headings.map(\.id), ["md-heading-0", "md-heading-2", "md-heading-3"])
    }

    // MARK: - 11. 滚动模型：上翻不跳底 / 新内容提示 / 主动发送

    func testScrollModelUpScrollDoesNotJumpBottom() {
        var model = ChatScrollModel()
        XCTAssertEqual(
            model.open(sessionID: "s1", availableIDs: ["m1", "m2", "m3"]),
            [.followBottom(animated: false)],
            "初次载入贴底"
        )

        let scrollActions = model.userScrolled(
            atBottom: false,
            anchor: ChatScrollAnchor(id: "m2", offset: -40),
            availableIDs: ["m1", "m2", "m3"]
        )
        XCTAssertEqual(scrollActions, [])
        XCTAssertFalse(model.state.atBottom)

        let newContent = model.contentDidChange(availableIDs: ["m1", "m2", "m3", "m4"])
        XCTAssertEqual(newContent, [.showNewContentBadge(true)])
        XCTAssertFalse(model.state.atBottom, "上翻时新内容不能把视图拽回底部")
        XCTAssertEqual(
            model.contentDidChange(availableIDs: ["m1", "m2", "m3", "m4"]),
            [],
            "提示已显示时不重复发动作"
        )

        XCTAssertEqual(
            model.send(),
            [.followBottom(animated: true), .showNewContentBadge(false)],
            "主动发送必须贴底并收起提示"
        )
        XCTAssertTrue(model.state.atBottom)
    }

    // MARK: - 12. 滚动模型：loadOlderHistory 头插保锚

    func testScrollModelLoadOlderHistoryKeepsAnchor() {
        var model = ChatScrollModel()
        _ = model.open(sessionID: "s1", availableIDs: ["m5", "m6"])
        _ = model.userScrolled(
            atBottom: false,
            anchor: ChatScrollAnchor(id: "m5", offset: -24),
            availableIDs: ["m5", "m6"]
        )

        let actions = model.loadOlderHistory(
            availableIDs: ["m1", "m2", "m3", "m4", "m5", "m6"],
            anchor: ChatScrollAnchor(id: "m5", offset: -24)
        )

        XCTAssertEqual(actions, [.keepAnchor(id: "m5", offset: -24)])
        XCTAssertFalse(model.state.atBottom)
        XCTAssertEqual(model.state.anchor, ChatScrollAnchor(id: "m5", offset: -24))
        XCTAssertFalse(actions.contains {
            if case .followBottom = $0 { return true }
            return false
        })
    }

    // MARK: - 13. 滚动模型：切回会话保位置

    func testScrollModelSwitchSessionRestoresSavedAnchor() {
        var model = ChatScrollModel()
        _ = model.open(sessionID: "A", availableIDs: ["a1", "a2", "a3"])
        _ = model.userScrolled(
            atBottom: false,
            anchor: ChatScrollAnchor(id: "a2", offset: -36),
            availableIDs: ["a1", "a2", "a3"]
        )

        XCTAssertEqual(
            model.open(sessionID: "B", availableIDs: ["b1", "b2"]),
            [.followBottom(animated: false)],
            "B 首次进入贴底"
        )
        _ = model.userScrolled(
            atBottom: false,
            anchor: ChatScrollAnchor(id: "b1", offset: -12),
            availableIDs: ["b1", "b2"]
        )

        let backToA = model.open(sessionID: "A", availableIDs: ["a1", "a2", "a3"])
        XCTAssertEqual(backToA, [.keepAnchor(id: "a2", offset: -36)])
        XCTAssertEqual(model.state.anchor, ChatScrollAnchor(id: "a2", offset: -36))
        XCTAssertFalse(model.state.atBottom)

        let backToB = model.open(sessionID: "B", availableIDs: ["b1", "b2"])
        XCTAssertEqual(backToB, [.keepAnchor(id: "b1", offset: -12)])
    }

    // MARK: - 14. 滚动模型：原消息被替代时选最近有效锚

    func testScrollModelReplacedMessageResolvesNearestValidAnchor() {
        var model = ChatScrollModel()
        _ = model.open(sessionID: "A", availableIDs: ["m1", "m2", "m3"])
        _ = model.userScrolled(
            atBottom: false,
            anchor: ChatScrollAnchor(id: "m2", offset: -30),
            availableIDs: ["m1", "m2", "m3"]
        )

        _ = model.open(sessionID: "B", availableIDs: ["b1"])
        let replaced = model.open(sessionID: "A", availableIDs: ["m1", "m2-new", "m3"])
        XCTAssertEqual(replaced, [.keepAnchor(id: "m2-new", offset: -30)])

        // 列表缩短：越界序号夹到最近的有效元素。
        _ = model.open(sessionID: "B", availableIDs: ["b1"])
        let shrunk = model.open(sessionID: "A", availableIDs: ["m1"])
        XCTAssertEqual(shrunk, [.keepAnchor(id: "m1", offset: -30)])
    }

    // MARK: - 15. 行内/文档/代码高亮缓存 + 查找上限（W26-07）

    func testInlineAttributedCacheHitsAndInvalidatesOnCitations() {
        let cache = MarkdownRenderCache(capacity: 4)
        let first = cache.inlineAttributed("**原告：**张三 [K1]", knownCitations: [1])
        let second = cache.inlineAttributed("**原告：**张三 [K1]", knownCitations: [1])
        XCTAssertEqual(String(first.characters), String(second.characters))
        XCTAssertEqual(cache.statistics.inlineParseCount, 1)
        XCTAssertEqual(cache.statistics.inlineHitCount, 1)

        _ = cache.inlineAttributed("**原告：**张三 [K1]", knownCitations: [2])
        XCTAssertEqual(cache.statistics.inlineParseCount, 2, "citation 集合变化必须重新链接")
        XCTAssertEqual(cache.statistics.inlineHitCount, 1)
    }

    func testDocumentCacheReusesBuiltAttributedString() {
        let cache = MarkdownRenderCache(capacity: 4)
        let version = MarkdownRenderCache.contentVersion("段落")
        var builds = 0
        let blocks = MarkdownParser.parse("**原告：**张三 [K1]")
        let build: () -> NSAttributedString = {
            builds += 1
            return UnifiedMarkdownDocumentBuilder.build(blocks: blocks, knownCitations: [1])
        }
        let first = cache.document(for: "m1", version: version, knownCitations: [1], sliceIndex: 0, build: build)
        let second = cache.document(for: "m1", version: version, knownCitations: [1], sliceIndex: 0, build: build)
        XCTAssertEqual(builds, 1, "同版本同 citation 应命中缓存")
        XCTAssertEqual(first.string, second.string)
        XCTAssertEqual(cache.statistics.documentBuildCount, 1)
        XCTAssertEqual(cache.statistics.documentHitCount, 1)

        _ = cache.document(for: "m1", version: version, knownCitations: [2], sliceIndex: 0, build: build)
        XCTAssertEqual(builds, 2, "citation 集合变化应重建")

        _ = cache.document(for: "m1", version: version &+ 1, knownCitations: [1], sliceIndex: 0, build: build)
        XCTAssertEqual(builds, 3, "内容版本变化应重建")

        cache.invalidate("m1")
        _ = cache.document(for: "m1", version: version, knownCitations: [1], sliceIndex: 0, build: build)
        XCTAssertEqual(builds, 4, "invalidate 应清掉文档缓存")
    }

    func testCodeHighlightCacheAndLargeCodeCap() {
        let cache = MarkdownRenderCache(capacity: 4)
        let code = "let count = 42 // note"
        let first = cache.highlightedCode(code, language: "swift")
        let second = cache.highlightedCode(code, language: "swift")
        XCTAssertEqual(String(first.characters), String(second.characters))
        XCTAssertEqual(cache.statistics.codeHighlightBuildCount, 1)
        XCTAssertEqual(cache.statistics.codeHighlightHitCount, 1)

        let huge = String(repeating: "let x = 1\n", count: 4000)
        XCTAssertGreaterThan(huge.count, MarkdownSyntaxHighlighter.maxHighlightCharacters)
        let plain = MarkdownSyntaxHighlighter.highlight(huge, language: "swift")
        XCTAssertEqual(String(plain.characters), huge)
        XCTAssertEqual(plain.runs.count, 1, "超长代码块应跳过 tokenize，只保留等宽基础样式")
    }

    func testSearchMatchScannerCapsMatchesAndStopsScanning() {
        let text = "示例 示例 示例 示例"
        let capped = SearchMatchScanner.matches(in: text, query: "示例", limit: 2)
        XCTAssertEqual(capped.ranges.count, 2)
        XCTAssertTrue(capped.isTruncated)
        XCTAssertEqual(capped.ranges.map { (text as NSString).substring(with: $0) }, ["示例", "示例"])

        let exact = SearchMatchScanner.matches(in: "Alpha beta ALPHA", query: "alpha", limit: 2)
        XCTAssertEqual(exact.ranges.count, 2)
        XCTAssertFalse(exact.isTruncated, "恰好等于上限且无更多命中时不算截断")

        let none = SearchMatchScanner.matches(in: text, query: "  ", limit: 10)
        XCTAssertTrue(none.ranges.isEmpty)
        XCTAssertFalse(none.isTruncated)
        XCTAssertTrue(SearchMatchScanner.matches(in: text, query: "不存在", limit: 10).ranges.isEmpty)
    }
}
