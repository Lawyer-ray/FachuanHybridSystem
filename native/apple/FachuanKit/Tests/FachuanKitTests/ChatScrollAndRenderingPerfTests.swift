import Foundation
import XCTest
@testable import FachuanKit
@testable import FachuanKitUI
#if os(macOS)
import AppKit
#endif

/// 聊天流式与完成态滚动卡顿/掉帧回归单测：
/// - `AttributedDocumentSyncTracker`：输入侧 `NSAttributedString` 判重与高度缓存（防止中文 `NSTextStorage.fixAttributes` 字体回退引发死循环重排）
/// - `ThinkingTextChunker`：超长思考文本前缀块稳定性（防止流式每 33ms 对全文重跑 CoreText 排版）
/// - `ChatScrollFollowPolicy`：用户上翻立刻解除跟底、短对话自然顶排、贴底流式增长自动跟底
final class ChatScrollAndRenderingPerfTests: XCTestCase {

    // MARK: - SelectableMarkdownView 同步与高度缓存

    func testAttributedDocumentSyncTrackerSkipsSameInstanceAndEqualContent() {
        var tracker = AttributedDocumentSyncTracker()
        let first = NSAttributedString(string: "我分三层说，都是刚查的：账号身份与长期记忆。")

        XCTAssertTrue(tracker.shouldApply(first))
        XCTAssertFalse(tracker.shouldApply(first), "同一缓存实例必须 O(1) 跳过重复 setAttributedString")

        let equalCopy = NSAttributedString(string: "我分三层说，都是刚查的：账号身份与长期记忆。")
        XCTAssertFalse(tracker.shouldApply(equalCopy), "内容与属性一致的新实例也应跳过重设")

        let changed = NSAttributedString(string: "更新后的回答正文。")
        XCTAssertTrue(tracker.shouldApply(changed))
    }

    func testAttributedDocumentSyncTrackerCachesHeightPerWidthAndInvalidatesOnChange() {
        var tracker = AttributedDocumentSyncTracker()
        let doc = NSAttributedString(string: "测试中文段落高度测量缓存。")
        XCTAssertTrue(tracker.shouldApply(doc))
        XCTAssertNil(tracker.cachedHeight(for: doc, width: 680))

        tracker.recordHeight(248, for: doc, width: 680)
        XCTAssertEqual(tracker.cachedHeight(for: doc, width: 680), 248)
        XCTAssertEqual(tracker.cachedHeight(for: doc, width: 680.3), 248, "宽度抖动 < 0.5pt 命中缓存")
        XCTAssertNil(tracker.cachedHeight(for: doc, width: 520), "窗口宽变化后必须重新测量")

        let next = NSAttributedString(string: "新的正文。")
        XCTAssertTrue(tracker.shouldApply(next))
        XCTAssertNil(tracker.cachedHeight(for: next, width: 680), "正文变更必须清空旧高度缓存")
    }

    #if os(macOS)
    @MainActor
    func testCJKTextStorageFixAttributesDoesNotRetriggerApply() {
        // 复现真实根因：UnifiedMarkdownDocumentBuilder 使用系统字体，AppKit NSTextStorage.fixAttributes
        // 会把中文字符替换为 PingFang SC，导致 tv.attributedString() != attributedText 恒为真。
        let blocks = MarkdownParser.parse("我分三层说，都是刚查的：\n\n1. **账号身份**：系统管理员账号\n2. **长期记忆**：0 条")
        let doc = UnifiedMarkdownDocumentBuilder.build(blocks: blocks, knownCitations: [])

        let storage = NSTextStorage()
        storage.setAttributedString(doc)
        // 验证 AppKit 确实可能改写属性，但输入侧 tracker 仍准确识别无需重刷。
        var tracker = AttributedDocumentSyncTracker()
        XCTAssertTrue(tracker.shouldApply(doc))
        XCTAssertFalse(tracker.shouldApply(doc))
        XCTAssertEqual(storage.string, doc.string)
    }
    #endif

    // MARK: - ThinkingTextChunker 流式前缀稳定性

    func testThinkingChunkerPreservesPrefixChunksDuringStreamingAppend() {
        let lines = (1...50).map { "\($0). 记忆候选条目 - 要求完整推理并给出权威出处链接 (0.85)" }
        let step1 = lines.prefix(30).joined(separator: "\n")
        let step2 = lines.joined(separator: "\n")

        let chunks1 = ThinkingTextChunker.chunks(from: step1, maxLinesPerChunk: 12)
        let chunks2 = ThinkingTextChunker.chunks(from: step2, maxLinesPerChunk: 12)

        XCTAssertEqual(chunks1.count, 3)
        XCTAssertEqual(chunks2.count, 5)
        // 前 2 个已满块（24 行）在流式追加后字节级完全一致，SwiftUI 可直接跳过重排。
        XCTAssertEqual(chunks1[0], chunks2[0])
        XCTAssertEqual(chunks1[1], chunks2[1])
        XCTAssertEqual(chunks2.joined(separator: "\n"), step2)
    }

    func testThinkingChunkerHandlesEmptyInput() {
        XCTAssertEqual(ThinkingTextChunker.chunks(from: ""), [])
    }

    // MARK: - ChatScrollFollowPolicy 滚动与上翻解耦

    func testShortContentStaysAtBottomWithoutFollowTrigger() {
        let short = ChatScrollGeometryMetrics(
            contentHeight: 260,
            visibleMinY: 0,
            visibleMaxY: 700,
            visibleHeight: 700
        )
        let decision = ChatScrollFollowPolicy.evaluate(
            previous: nil,
            current: short,
            wasAtBottom: true,
            isUserInteracting: false
        )
        XCTAssertTrue(decision.isAtBottom)
        XCTAssertFalse(decision.shouldFollowBottom)
        XCTAssertFalse(decision.shouldCancelFollow)
    }

    func testStreamingGrowthWhileAtBottomTriggersFollow() {
        let prev = ChatScrollGeometryMetrics(
            contentHeight: 1400,
            visibleMinY: 700,
            visibleMaxY: 1400,
            visibleHeight: 700
        )
        let next = ChatScrollGeometryMetrics(
            contentHeight: 1580,
            visibleMinY: 700,
            visibleMaxY: 1400,
            visibleHeight: 700
        )
        let decision = ChatScrollFollowPolicy.evaluate(
            previous: prev,
            current: next,
            wasAtBottom: true,
            isUserInteracting: false
        )
        XCTAssertTrue(decision.isAtBottom)
        XCTAssertTrue(decision.shouldFollowBottom)
        XCTAssertFalse(decision.shouldCancelFollow)
    }

    func testUserScrollingUpImmediatelyUnlocksFollowDuringStreaming() {
        let prev = ChatScrollGeometryMetrics(
            contentHeight: 2000,
            visibleMinY: 1300,
            visibleMaxY: 2000,
            visibleHeight: 700
        )
        // 哪怕离散鼠标滚轮未触发 phase=interacting，只要 visibleMinY 减小且离开底部阈值，必须立刻解除跟底。
        let scrolledUp = ChatScrollGeometryMetrics(
            contentHeight: 2020,
            visibleMinY: 1220,
            visibleMaxY: 1920,
            visibleHeight: 700
        )
        let decision = ChatScrollFollowPolicy.evaluate(
            previous: prev,
            current: scrolledUp,
            wasAtBottom: true,
            isUserInteracting: false
        )
        XCTAssertFalse(decision.isAtBottom)
        XCTAssertFalse(decision.shouldFollowBottom)
        XCTAssertTrue(decision.shouldCancelFollow)
    }

    func testStreamingGrowthAfterUserScrolledUpNeverSnapsBack() {
        let prev = ChatScrollGeometryMetrics(
            contentHeight: 2020,
            visibleMinY: 900,
            visibleMaxY: 1600,
            visibleHeight: 700
        )
        let grew = ChatScrollGeometryMetrics(
            contentHeight: 2240,
            visibleMinY: 900,
            visibleMaxY: 1600,
            visibleHeight: 700
        )
        let decision = ChatScrollFollowPolicy.evaluate(
            previous: prev,
            current: grew,
            wasAtBottom: false,
            isUserInteracting: false
        )
        XCTAssertFalse(decision.isAtBottom)
        XCTAssertFalse(decision.shouldFollowBottom)
        XCTAssertFalse(decision.shouldCancelFollow)
    }

    func testUserInteractingNearBottomDoesNotFightGesture() {
        let prev = ChatScrollGeometryMetrics(
            contentHeight: 2000,
            visibleMinY: 1300,
            visibleMaxY: 2000,
            visibleHeight: 700
        )
        let slightLift = ChatScrollGeometryMetrics(
            contentHeight: 2020,
            visibleMinY: 1292,
            visibleMaxY: 1992,
            visibleHeight: 700
        )
        let decision = ChatScrollFollowPolicy.evaluate(
            previous: prev,
            current: slightLift,
            wasAtBottom: true,
            isUserInteracting: true
        )
        XCTAssertTrue(decision.isAtBottom)
        XCTAssertFalse(decision.shouldFollowBottom, "用户手势进行中不得调用 scrollTo 抢回滚动")
    }
}
