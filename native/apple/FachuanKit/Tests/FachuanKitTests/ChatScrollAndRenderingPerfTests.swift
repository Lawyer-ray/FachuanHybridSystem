import Foundation
import Observation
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

    // MARK: - ChatScrollFollowPolicy.sample 120Hz 滚动零回调降噪

    func testSampleCollapsesNonStreamingMidScrollToConstantIdleValue() {
        let s1 = ChatScrollFollowPolicy.sample(
            contentHeight: 6000,
            visibleMinY: 120,
            visibleMaxY: 820,
            visibleHeight: 700,
            isStreaming: false
        )
        let s2 = ChatScrollFollowPolicy.sample(
            contentHeight: 6000,
            visibleMinY: 2800,
            visibleMaxY: 3500,
            visibleHeight: 700,
            isStreaming: false
        )
        let s3 = ChatScrollFollowPolicy.sample(
            contentHeight: 6000,
            visibleMinY: 5280,
            visibleMaxY: 5980,
            visibleHeight: 700,
            isStreaming: false
        )

        XCTAssertEqual(s1, .idle(isNearBottom: false))
        XCTAssertEqual(s1, s2, "非流式在远离底部区域滑动时采样值必须恒等，避免每帧触发 SwiftUI 回调")
        XCTAssertEqual(s3, .idle(isNearBottom: true))
    }

    func testSampleCollapsesScrolledUpStreamingToConstantFarFromBottom() {
        let s1 = ChatScrollFollowPolicy.sample(
            contentHeight: 5000,
            visibleMinY: 1200,
            visibleMaxY: 1900,
            visibleHeight: 700,
            isStreaming: true
        )
        let s2 = ChatScrollFollowPolicy.sample(
            contentHeight: 5420,
            visibleMinY: 1500,
            visibleMaxY: 2200,
            visibleHeight: 700,
            isStreaming: true
        )
        let nearMetrics = ChatScrollGeometryMetrics(
            contentHeight: 5420,
            visibleMinY: 4652,
            visibleMaxY: 5352,
            visibleHeight: 700
        )
        let s3 = ChatScrollFollowPolicy.sample(
            contentHeight: 5420,
            visibleMinY: 4651,
            visibleMaxY: 5351,
            visibleHeight: 700,
            isStreaming: true
        )

        XCTAssertEqual(s1, .streamingFarFromBottom)
        XCTAssertEqual(s1, s2, "流式期间上翻历史后，底部增长与继续上翻都必须折叠为恒等状态")
        XCTAssertEqual(s3, .streamingNear(nearMetrics), "近底流式区域按 4pt 量化去抖并保留跟随采样")
    }

    // MARK: - MarkdownRenderCache 跨回收高度缓存与 CJK 预固化

    @MainActor
    func testMarkdownRenderCacheMeasuresHeightsAcrossRecycleAndInvalidatesCleanly() {
        let cache = MarkdownRenderCache()
        let key = "session-a:msg-1"
        let doc = cache.document(for: key, version: 1, knownCitations: [], sliceIndex: 0) {
            NSAttributedString(string: "第一段中文分析与法规条文引用。")
        }

        XCTAssertNil(cache.measuredHeight(for: doc, width: 680))
        cache.recordMeasuredHeight(312.5, for: doc, width: 680)
        XCTAssertEqual(cache.measuredHeight(for: doc, width: 680), 312.5)
        XCTAssertEqual(cache.measuredHeight(for: doc, width: 680.2), 312.5, "0.5pt 量化桶内应直接命中")
        XCTAssertNil(cache.measuredHeight(for: doc, width: 520), "宽度改变必须重新测量")

        // 同一 key 内容更新（版本递增）后，旧文档高度缓存必须清理
        let updated = cache.document(for: key, version: 2, knownCitations: [], sliceIndex: 0) {
            NSAttributedString(string: "更新后的中文正文。")
        }
        XCTAssertNil(cache.measuredHeight(for: doc, width: 680))
        XCTAssertNil(cache.measuredHeight(for: updated, width: 680))

        cache.recordMeasuredHeight(120, for: updated, width: 680)
        cache.invalidate(key)
        XCTAssertNil(cache.measuredHeight(for: updated, width: 680))
    }

    #if os(macOS)
    @MainActor
    func testUnifiedMarkdownDocumentBuilderPreFixesCJKAttributes() {
        let blocks = MarkdownParser.parse("我分三层说，都是刚查的：\n\n1. **账号身份**：测试账号\n2. **长期记忆**：0 条")
        let doc = UnifiedMarkdownDocumentBuilder.build(blocks: blocks, knownCitations: [])

        // fixAttributes 预固化后，中文字符段不应保留未回退的裸系统字体
        let cjkRange = (doc.string as NSString).range(of: "我分三层说")
        XCTAssertNotEqual(cjkRange.location, NSNotFound)
        let font = doc.attribute(.font, at: cjkRange.location, effectiveRange: nil) as? NSFont
        XCTAssertNotNil(font)
        // 验证放进 NSTextStorage 后字体属性不再被 AppKit 改写
        let storage = NSTextStorage()
        storage.setAttributedString(doc)
        let afterFont = storage.attribute(.font, at: cjkRange.location, effectiveRange: nil) as? NSFont
        XCTAssertEqual(font, afterFont, "预固化后放入 NSTextStorage 不应再触发 CJK 字体回退重排")
    }
    #endif

    // MARK: - fachuanClock 分钟桶缓存

    func testFachuanClockCacheReturnsStableFormattedOutput() {
        let tz = TimeZone(secondsFromGMT: 8 * 3600)!
        let locale = Locale(identifier: "zh_CN")
        let date1 = Date(timeIntervalSince1970: 1_735_000_200) // exact minute
        let date2 = date1.addingTimeInterval(25)              // same minute
        let date3 = date1.addingTimeInterval(65)              // next minute

        let s1 = fachuanClock(date1, locale: locale, timeZone: tz)
        let s2 = fachuanClock(date2, locale: locale, timeZone: tz)
        let s3 = fachuanClock(date3, locale: locale, timeZone: tz)

        XCTAssertEqual(s1, s2, "同一分钟内的时间戳格式化结果应一致并命中缓存")
        XCTAssertNotEqual(s1, s3, "跨分钟应返回新的时钟文本")
    }

    // MARK: - StreamingMessageBuffer 滚动期间静默累积与停滚补齐

    @MainActor
    func testStreamingMessageBufferDefersUIPublicationWhileScrollingAndFlushesOnIdle() {
        let buffer = StreamingMessageBuffer()
        buffer.append(thinking: "先核查合同条款", delta: nil, publishToUI: true)
        XCTAssertEqual(buffer.thinking, "先核查合同条款")
        XCTAssertEqual(buffer.rawThinking, "先核查合同条款")
        XCTAssertFalse(buffer.thinkingDone)
        let revBeforeScroll = buffer.revision

        // 用户开始滚动：publishToUI = false，影子值立刻落入，UI 字段与 revision 保持冻结（0 次 SwiftUI 失效）
        buffer.append(thinking: nil, delta: "第一条：", publishToUI: false)
        buffer.append(thinking: nil, delta: "违约责任。", publishToUI: false)
        XCTAssertEqual(buffer.rawContent, "第一条：违约责任。")
        XCTAssertTrue(buffer.rawThinkingDone)
        XCTAssertEqual(buffer.content, "", "滚动期间不得推送 UI 字段变化")
        XCTAssertEqual(buffer.revision, revBeforeScroll)
        XCTAssertTrue(buffer.hasPendingUIUpdate)

        // 停滚后一次性发布全部累积文本
        buffer.publishPendingIfNeeded()
        XCTAssertEqual(buffer.content, "第一条：违约责任。")
        XCTAssertTrue(buffer.thinkingDone)
        XCTAssertEqual(buffer.revision, revBeforeScroll + 1)
        XCTAssertFalse(buffer.hasPendingUIUpdate)
    }

    // MARK: - SessionRun.accept 稳态流式零冗余 Observation 失效

    @MainActor
    func testSessionRunAcceptDoesNotEmitRedundantObservationOnSteadyStateDeltas() {
        let run = SessionRun(
            source: 1,
            mode: .regenerate,
            scope: .chat,
            agents: [AgentSpec(kind: "pi")],
            supportsSteering: false
        )
        var first = AgentStreamEvent(type: "delta")
        first.content = "首字"
        first.sessionId = "s-perf"
        first.runId = "run-1"
        first.agent = "pi"
        XCTAssertTrue(run.accept(first, cursor: 1, replay: false))
        XCTAssertEqual(run.phase, .streaming)

        final class CounterBox: @unchecked Sendable {
            private let lock = NSLock()
            private var value = 0
            func increment() { lock.lock(); value += 1; lock.unlock() }
            var count: Int { lock.lock(); defer { lock.unlock() }; return value }
        }
        let invalidations = CounterBox()
        withObservationTracking {
            _ = run.phase
            _ = run.isStreaming
            _ = run.receivedFrame
            _ = run.mayHaveRun
            _ = run.degraded
            _ = run.serverRuns
            _ = run.startedLanes
        } onChange: {
            invalidations.increment()
        }

        for idx in 2...25 {
            var ev = AgentStreamEvent(type: "delta")
            ev.content = "片段\(idx)"
            ev.sessionId = "s-perf"
            ev.runId = "run-1"
            ev.agent = "pi"
            XCTAssertTrue(run.accept(ev, cursor: idx, replay: false))
        }
        XCTAssertEqual(invalidations.count, 0, "稳态流式 delta 不得触发 SessionRun 的 @Observable 失效风暴")
        XCTAssertEqual(run.lastEventID, 25)
    }

    // MARK: - 近底区间鼠标滚轮上翻立即取消跟底

    func testDiscreteWheelScrollUpWithinBottomZoneCancelsFollow() {
        let prev = ChatScrollGeometryMetrics(
            contentHeight: 2000,
            visibleMinY: 1300,
            visibleMaxY: 2000,
            visibleHeight: 700
        )
        // 离散鼠标滚轮向上滚动 20pt（仍在 40pt 近底阈值内，且 isUserInteracting == false），同时底部增长 30pt
        let wheelUp = ChatScrollGeometryMetrics(
            contentHeight: 2030,
            visibleMinY: 1280,
            visibleMaxY: 1980,
            visibleHeight: 700
        )
        let decision = ChatScrollFollowPolicy.evaluate(
            previous: prev,
            current: wheelUp,
            wasAtBottom: true,
            isUserInteracting: false
        )
        XCTAssertFalse(decision.shouldFollowBottom, "用户上滚时即使仍在 40pt 近底阈值内也不得抢回底部")
        XCTAssertTrue(decision.shouldCancelFollow)
    }

    // MARK: - MarkdownRenderCache 增量行切分等价性（含跨片 CRLF）

    func testIncrementalMarkdownAppendMatchesFullParseIncludingSplitCRLF() {
        let cache = MarkdownRenderCache()
        let pieces = [
            "## 结论\r",
            "\n第一段说明。\r",
            "\n\r\n1. 条目一\r",
            "\n2. 条目二\n3. 条目三"
        ]
        var acc = ""
        var streamedBlocks: [MarkdownBlock] = []
        for piece in pieces {
            acc += piece
            streamedBlocks = cache.blocks(for: "crlf-test", text: acc, streaming: true)
        }
        let fullBlocks = MarkdownParser.parse(acc, streaming: true)
        XCTAssertEqual(streamedBlocks, fullBlocks)
    }
}
