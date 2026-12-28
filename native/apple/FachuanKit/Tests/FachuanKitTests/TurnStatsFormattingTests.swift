import Foundation
import XCTest
@testable import FachuanKit

/// 本轮输出统计格式化与账本：逐条移植 Web
/// - `frontend/src/features/copilot/domain/tokens.test.ts`（estimateTokens / tokensPerSecond）
/// - `frontend/src/features/copilot/domain/usage.test.ts`（人读格式 / 耗时 / 速度口径）
/// - `frontend/src/features/copilot/components/TurnStatsView.dom.test.tsx`（两态文案）
/// 另加 `TurnStatsLedger` / `SessionRun` 流式收尾的集成行为。
final class TurnStatsFormattingTests: XCTestCase {
    // MARK: - estimateTokens（对齐 tokens.test.ts）

    func testEstimateTokensCJKAround07PerCharAndASCIIFourPerToken() {
        XCTAssertEqual(TurnStatsFormatting.estimateTokens("你好"), 1)
        XCTAssertEqual(TurnStatsFormatting.estimateTokens("abcdefgh"), 2)
        XCTAssertEqual(TurnStatsFormatting.estimateTokens("你好abcdefgh"), 3)
        XCTAssertEqual(TurnStatsFormatting.estimateTokens(""), 0)
    }

    func testEstimateTokensCoversCJKAndFullWidthPunctuationRanges() {
        // U+3000–303F（CJK 标点）与 U+FF00–FFEF（全角）与汉字同按 0.7 计。
        XCTAssertEqual(TurnStatsFormatting.estimateTokens("，。"), 1, "2 × 0.7 = 1.4 → 1")
        XCTAssertEqual(TurnStatsFormatting.estimateTokens("（）"), 1)
        XCTAssertEqual(TurnStatsFormatting.estimateTokens("，。！？（）"), 4, "6 × 0.7 = 4.2 → 4")
    }

    // MARK: - tokensPerSecond（对齐 tokens.test.ts）

    func testTokensPerSecondIsSlopeInSlidingWindow() {
        let now = 10_000.0
        let samples = [
            TurnStatsSample(atMs: now - 3000, tokens: 0),
            TurnStatsSample(atMs: now - 2000, tokens: 10),
            TurnStatsSample(atMs: now - 1000, tokens: 20),
            TurnStatsSample(atMs: now, tokens: 30),
        ]
        // 窗口起点取第一个 >= now-2000 的采样（10 tokens），2 秒 +20 → 10 tok/s
        XCTAssertEqual(TurnStatsFormatting.tokensPerSecond(samples: samples, nowMs: now), 10, accuracy: 0.00001)
    }

    func testTokensPerSecondReturnsZeroWhenSamplesInsufficientOrClockRewound() {
        let now = Date().timeIntervalSince1970 * 1000
        XCTAssertEqual(TurnStatsFormatting.tokensPerSecond(samples: [], nowMs: now), 0)
        XCTAssertEqual(TurnStatsFormatting.tokensPerSecond(
            samples: [TurnStatsSample(atMs: 1000, tokens: 5)], nowMs: now), 0)
        // now 早于最后一个采样（时钟回拨）时不出负数
        XCTAssertEqual(TurnStatsFormatting.tokensPerSecond(
            samples: [TurnStatsSample(atMs: 1000, tokens: 5), TurnStatsSample(atMs: 2000, tokens: 10)],
            nowMs: 500), 0)
    }

    func testTokensPerSecondZeroWhenOnlyLastSampleInsideWindow() {
        let samples = [
            TurnStatsSample(atMs: 1000, tokens: 1),
            TurnStatsSample(atMs: 5000, tokens: 9),
        ]
        // now=6000，窗口起点 4000 → 只剩最后一个采样（5000）→ 0
        XCTAssertEqual(TurnStatsFormatting.tokensPerSecond(samples: samples, nowMs: 6000), 0)
    }

    // MARK: - 4 秒采样窗口（对齐 lane-stats.test.ts · withDeltaSample）

    func testTrimmedSamplesDropsOutsideWindowAndKeepsBoundary() {
        let before = [
            TurnStatsSample(atMs: 1000, tokens: 10),
            TurnStatsSample(atMs: 1999, tokens: 10),
            TurnStatsSample(atMs: 2000, tokens: 20),
            TurnStatsSample(atMs: 6000, tokens: 25),
        ]
        let next = TurnStatsFormatting.trimmedSamples(before, nowMs: 6000)
        XCTAssertEqual(next, [
            TurnStatsSample(atMs: 2000, tokens: 20),
            TurnStatsSample(atMs: 6000, tokens: 25),
        ])
    }

    func testTrimmedSamplesKeepsAllWhenAllInsideWindow() {
        let next = TurnStatsFormatting.trimmedSamples(
            [TurnStatsSample(atMs: 4000, tokens: 4), TurnStatsSample(atMs: 5000, tokens: 5)],
            nowMs: 5000
        )
        XCTAssertEqual(next.count, 2)
    }

    // MARK: - 耗时与速度口径（对齐 usage.test.ts · 耗时 / laneUsageSpeed）

    func testElapsedMsFromFirstDeltaToEndWithStreamingFallback() {
        XCTAssertEqual(TurnStatsFormatting.elapsedMs(firstDeltaMs: 1000, lastDeltaMs: 4000, doneMs: nil), 3000)
        XCTAssertEqual(TurnStatsFormatting.elapsedMs(firstDeltaMs: 1000, lastDeltaMs: 4000, doneMs: 5000), 4000)
        XCTAssertEqual(TurnStatsFormatting.elapsedMs(firstDeltaMs: nil, lastDeltaMs: 4000, doneMs: 5000), 0)
    }

    func testLaneUsageSpeedRequiresOutputAndDurationAndAtLeastTenthOfSecond() {
        XCTAssertNil(TurnStatsFormatting.laneUsageSpeed(outputTokens: nil, durationMs: 1000))
        XCTAssertNil(TurnStatsFormatting.laneUsageSpeed(outputTokens: 40, durationMs: nil))
        XCTAssertNil(TurnStatsFormatting.laneUsageSpeed(outputTokens: 40, durationMs: 50),
                     "不足 0.1s 不除，避免 3 个 token 算出 3000 tok/s")
        XCTAssertEqual(TurnStatsFormatting.laneUsageSpeed(outputTokens: 200, durationMs: 4000) ?? -1, 50, accuracy: 0.0001)
    }

    // MARK: - 人读格式（对齐 usage.test.ts · 人读格式）

    func testFormatTokenCountTiers() {
        XCTAssertEqual(TurnStatsFormatting.formatTokenCount(0), "0")
        XCTAssertEqual(TurnStatsFormatting.formatTokenCount(998), "998")
        XCTAssertEqual(TurnStatsFormatting.formatTokenCount(1234), "1.2k")
        XCTAssertEqual(TurnStatsFormatting.formatTokenCount(12_345), "12k")
        XCTAssertEqual(TurnStatsFormatting.formatTokenCount(1_234_567), "1.2M")
        XCTAssertEqual(TurnStatsFormatting.formatTokenCount(-5), "0")
        XCTAssertEqual(TurnStatsFormatting.formatTokenCount(.nan), "0")
    }

    func testFormatSpeedTiers() {
        XCTAssertEqual(TurnStatsFormatting.formatSpeed(0), "0")
        XCTAssertEqual(TurnStatsFormatting.formatSpeed(-1), "0")
        XCTAssertEqual(TurnStatsFormatting.formatSpeed(.nan), "0")
        XCTAssertEqual(TurnStatsFormatting.formatSpeed(3.456), "3.46")
        XCTAssertEqual(TurnStatsFormatting.formatSpeed(12.34), "12.3")
        XCTAssertEqual(TurnStatsFormatting.formatSpeed(123.4), "123")
    }

    func testFixedMatchesJavaScriptToFixedOnBinaryBoundaries() {
        // 与浏览器 Number.prototype.toFixed 对齐的边界（String(format:) 会给出不同结果）
        XCTAssertEqual(TurnStatsFormatting.fixed(12.25, 1), "12.3")
        XCTAssertEqual(TurnStatsFormatting.fixed(12.345, 1), "12.3", "12.345 在二进制里是 12.344999…")
        XCTAssertEqual(TurnStatsFormatting.fixed(100.5, 0), "101", "100.5 在 IEEE-754 里恰是 100.5，half-up → 101")
        XCTAssertEqual(TurnStatsFormatting.fixed(2.5, 0), "3")
        XCTAssertEqual(TurnStatsFormatting.fixed(1.25, 2), "1.25")
        XCTAssertEqual(TurnStatsFormatting.fixed(9.999, 2), "10.00")
        XCTAssertEqual(TurnStatsFormatting.fixed(9.95, 1), "9.9", "9.95 在二进制里是 9.949999…，JS 也给 9.9")
        XCTAssertEqual(TurnStatsFormatting.fixed(1.05, 1), "1.1")
        XCTAssertEqual(TurnStatsFormatting.fixed(-0.001, 2), "0.00", "负零归零")
    }

    func testFormatDurationTiers() {
        XCTAssertEqual(TurnStatsFormatting.formatDuration(820), "820ms")
        XCTAssertEqual(TurnStatsFormatting.formatDuration(3400), "3.4s")
        XCTAssertEqual(TurnStatsFormatting.formatDuration(59_000), "59s")
        XCTAssertEqual(TurnStatsFormatting.formatDuration(72_000), "1m12s")
        XCTAssertEqual(TurnStatsFormatting.formatDuration(0), "0s")
    }

    func testFormatShortSecondsNeverCrossesMinutes() {
        XCTAssertEqual(TurnStatsFormatting.formatShortSeconds(820), "0.8s")
        XCTAssertEqual(TurnStatsFormatting.formatShortSeconds(3000), "3.0s")
        XCTAssertEqual(TurnStatsFormatting.formatShortSeconds(59_000), "59.0s")
        // 200s 不能变成 3m20s：输入框脚下那行的口径
        XCTAssertEqual(TurnStatsFormatting.formatShortSeconds(200_000), "200s")
        // 0ms 不能显示「0.0s」那样的假精度，下限 0.1s
        XCTAssertEqual(TurnStatsFormatting.formatShortSeconds(0), "0.1s")
    }

    // MARK: - TurnStatsView 两态文案（对齐 TurnStatsView.dom.test.tsx）

    func testStreamingTextShowsApproxRateOrHidesWhenNoData() {
        XCTAssertNil(TurnStatsFormatting.streamingText(rate: 0, estimatedTokens: 0))
        XCTAssertEqual(TurnStatsFormatting.streamingText(rate: 10, estimatedTokens: 50), "≈ 10.0 tok/s")
        XCTAssertEqual(TurnStatsFormatting.streamingText(rate: 0, estimatedTokens: 50), "≈ 0 tok/s",
                       "Web 的 `rate <= 0 && estTokens === 0` 才隐藏；有估算就渲染")
    }

    func testCompletedTextExactTokensAndAverageSpeedAndDuration() {
        let text = TurnStatsFormatting.completedText(outputTokens: 150, estimated: false, durationMs: 3000)
        XCTAssertEqual(text, "150 tokens · 平均 50.0 tok/s · 3.0s")
    }

    func testCompletedTextEstimatedCarriesSingleApproxPrefix() {
        let text = TurnStatsFormatting.completedText(outputTokens: 80, estimated: true, durationMs: 2000)
        XCTAssertEqual(text, "≈ 80 tokens · 平均 40.0 tok/s · 2.0s")
        XCTAssertEqual(text.filter { $0 == "≈" }.count, 1)
    }

    func testCompletedTextUsesWholeSecondsPastHundredSeconds() {
        let text = TurnStatsFormatting.completedText(outputTokens: 10, estimated: false, durationMs: 200_000)
        XCTAssertTrue(text.contains("200s"), "实际：\(text)")
    }

    func testCompletedTextZeroSpeedWhenDurationBelowTenthSecond() {
        let text = TurnStatsFormatting.completedText(outputTokens: 40, estimated: false, durationMs: 50)
        // 不足 0.1s 不算速度：laneUsageSpeed 为 nil → 0（不虚构 800 tok/s）
        XCTAssertTrue(text.contains("平均 0 tok/s"), "实际：\(text)")
        XCTAssertTrue(text.contains("0.1s"), "实际：\(text)")
    }

    // MARK: - TurnRunStats 两态（按 stats 取值）

    func testRunStatsStreamingTextNeedsFirstDelta() {
        let now = Date(timeIntervalSince1970: 100)
        XCTAssertNil(TurnStatsFormatting.streamingText(for: TurnRunStats(), now: now),
                     "无首字时整段隐藏")
        let stats = TurnRunStats(
            firstDeltaAt: now.addingTimeInterval(-2),
            lastDeltaAt: now,
            estimatedTokens: 40,
            samples: [
                TurnStatsSample(atMs: 99_000, tokens: 40),
            ]
        )
        // 采样不足 2 个：退回 estimatedTokens / elapsed = 40 / 2s = 20 tok/s
        XCTAssertEqual(TurnStatsFormatting.streamingText(for: stats, now: now), "≈ 20.0 tok/s")
    }

    func testRunStatsStreamingPrefersExactOutputTokensOverEstimate() {
        let now = Date(timeIntervalSince1970: 100)
        let stats = TurnRunStats(
            firstDeltaAt: now.addingTimeInterval(-2),
            lastDeltaAt: now,
            estimatedTokens: 40,
            exactOutputTokens: 120,
            samples: [
                TurnStatsSample(atMs: 99_000, tokens: 40),
            ]
        )
        // outputTokens/elapsed = 120 / 2s = 60 tok/s（压过估算 20）
        XCTAssertEqual(TurnStatsFormatting.streamingText(for: stats, now: now), "≈ 60.0 tok/s")
    }

    func testRunStatsCompletedTextNeedsDoneAt() {
        let start = Date(timeIntervalSince1970: 10)
        var stats = TurnRunStats(firstDeltaAt: start, lastDeltaAt: start.addingTimeInterval(3), estimatedTokens: 120)
        XCTAssertNil(TurnStatsFormatting.completedText(for: stats), "无 doneAt 时隐藏")
        stats.doneAt = start.addingTimeInterval(4)
        // 耗时 4s（doneAt - firstDeltaAt）；估算 120 / 4 = 30.0 tok/s
        XCTAssertEqual(TurnStatsFormatting.completedText(for: stats),
                       "≈ 120 tokens · 平均 30.0 tok/s · 4.0s")
        stats.exactOutputTokens = 150
        XCTAssertEqual(TurnStatsFormatting.completedText(for: stats),
                       "150 tokens · 平均 37.5 tok/s · 4.0s")
    }

    // MARK: - TurnStatsLedger（内存账）

    @MainActor
    func testLedgerRecordsDeltaUsageAndDoneAndLooksUpByBubbleAndDraftKey() {
        let ledger = TurnStatsLedger()
        let key = DraftKey(account: .temporary, destination: .session("s1"), scope: .chat)
        let turnID = UUID()
        let start = Date(timeIntervalSince1970: 1_000)
        ledger.register(turnID: turnID, userID: "u1", bubbleIDs: ["b1", "b2"], draftKey: key)
        XCTAssertNil(ledger.stats(forBubbleID: "b1")?.firstDeltaAt)
        XCTAssertEqual(ledger.stats(forBubbleID: "b1"), ledger.stats(forBubbleID: "b2"))
        XCTAssertEqual(ledger.stats(forUserID: "u1"), ledger.stats(forBubbleID: "b1"))

        ledger.recordDelta(turnID: turnID, chunks: ["你好", "abcdefgh"], at: start)
        ledger.recordDelta(turnID: turnID, chunks: ["你好"], at: start.addingTimeInterval(1))
        let afterDeltas = ledger.stats(forBubbleID: "b1")
        XCTAssertEqual(afterDeltas?.firstDeltaAt, start, "首字时间只落一次")
        XCTAssertEqual(afterDeltas?.lastDeltaAt, start.addingTimeInterval(1))
        XCTAssertEqual(afterDeltas?.estimatedTokens, 3 + 1, "第一次 1+2=3，第二次 1")
        XCTAssertEqual(afterDeltas?.samples.count, 2)
        XCTAssertNil(afterDeltas?.doneAt)

        ledger.recordUsage(turnID: turnID, output: 20, at: start.addingTimeInterval(1.5))
        ledger.recordUsage(turnID: turnID, output: 5, at: start.addingTimeInterval(1.6))
        XCTAssertEqual(ledger.stats(forBubbleID: "b1")?.exactOutputTokens, 25)
        XCTAssertEqual(ledger.stats(forBubbleID: "b1")?.outputTokens, 25, "精确值优先")

        ledger.recordDone(turnID: turnID, at: start.addingTimeInterval(2))
        ledger.recordDone(turnID: turnID, at: start.addingTimeInterval(9))
        XCTAssertEqual(ledger.stats(forBubbleID: "b1")?.doneAt, start.addingTimeInterval(2),
                       "doneAt 只落第一次")

        XCTAssertEqual(ledger.latestStats(for: key)?.doneAt, start.addingTimeInterval(2))
        XCTAssertNil(ledger.latestStats(for: DraftKey(account: .temporary, destination: .session("other"), scope: .chat)))
    }

    @MainActor
    func testLedgerCapsCapacityAndFiltersMappingsOnOverflow() {
        let ledger = TurnStatsLedger()
        let key = DraftKey(account: .temporary, destination: .session("s1"), scope: .chat)
        var ids: [UUID] = []
        for index in 0..<(TurnStatsLedger.capacity + 3) {
            let turnID = UUID()
            ids.append(turnID)
            ledger.register(turnID: turnID, userID: "u\(index)", bubbleIDs: ["b\(index)"], draftKey: key)
        }
        XCTAssertNil(ledger.stats(forBubbleID: "b0"), "最旧一轮的映射应随淘汰清掉")
        XCTAssertNil(ledger.stats(forUserID: "u0"))
        XCTAssertNotNil(ledger.stats(forBubbleID: "b\(ids.count - 1)"))
    }

    @MainActor
    func testLedgerUpdateDraftKeyMovesLocalDraftStatsToBoundSessionKey() {
        let ledger = TurnStatsLedger()
        let local = DraftKey(account: .temporary, destination: .local(UUID()), scope: .chat)
        let session = DraftKey(account: .temporary, destination: .session("created-1"), scope: .chat)
        let turnID = UUID()
        ledger.register(turnID: turnID, userID: "u", bubbleIDs: ["b"], draftKey: local)
        XCTAssertNotNil(ledger.latestStats(for: local))
        XCTAssertNil(ledger.latestStats(for: session))
        ledger.updateDraftKey(turnID: turnID, key: session)
        XCTAssertNil(ledger.latestStats(for: local))
        XCTAssertNotNil(ledger.latestStats(for: session))
    }

    // MARK: - SessionRun 集成：流式增量与 done 写入账本

    @MainActor
    func testCopilotStoreStreamRecordsDeltasUsageAndDoneInLedger() async throws {
        let mock = MockCopilotAPI(
            sessions: [AgentSession(sessionId: "A", origin: "chat")],
            history: [:],
            pendingApprovals: [],
            pendingQuestions: []
        )
        let store = CopilotStore(api: mock)
        await store.selectSession("A")
        store.setDraftText("请回答问题", for: store.draftOwner)
        let task = try XCTUnwrap(store.submit(store.intent()))
        try await waitUntil { await mock.sentCalls.count == 1 }
        let bubbleID = try XCTUnwrap(store.messages.last(where: { $0.role == .assistant })?.id)
        let userID = try XCTUnwrap(store.messages.last(where: { $0.role == .user })?.id)

        await mock.yield(makeTurnStatsEvent("delta") { $0.content = "你好" })
        await mock.yield(makeTurnStatsEvent("delta") { $0.content = "abcdefgh" })
        try await waitUntil { store.messages.last(where: { $0.role == .assistant })?.content == "你好abcdefgh" }
        let mid = try XCTUnwrap(TurnStatsLedger.shared.stats(forBubbleID: bubbleID))
        XCTAssertNotNil(mid.firstDeltaAt)
        XCTAssertEqual(mid.estimatedTokens, 3)
        XCTAssertNil(mid.exactOutputTokens)
        XCTAssertNil(mid.doneAt)
        XCTAssertEqual(TurnStatsLedger.shared.stats(forUserID: userID)?.estimatedTokens, 3)

        await mock.yield(makeTurnStatsEvent("usage") {
            $0.outputTokens = 10
            $0.inputTokens = 20
            $0.cacheReadTokens = 3
            $0.cacheWriteTokens = 4
        })
        try await waitUntil { TurnStatsLedger.shared.stats(forBubbleID: bubbleID)?.exactOutputTokens == 10 }

        await mock.yield(makeTurnStatsEvent("done") { $0.messageId = 101; $0.finishReason = "ok" })
        await mock.finishStream()
        await task.value
        try await waitUntil { !store.isStreaming }

        let done = try XCTUnwrap(TurnStatsLedger.shared.stats(forBubbleID: bubbleID))
        XCTAssertNotNil(done.doneAt, "done 收尾后落结束时间")
        XCTAssertEqual(done.exactOutputTokens, 10, "只累加输出 token，不混输入侧")
        XCTAssertEqual(done.outputTokens, 10)
        XCTAssertFalse(done.isEstimated)
        XCTAssertNotNil(TurnStatsFormatting.completedText(for: done))
    }

    @MainActor
    func testCopilotStoreStreamFailureStillRecordsDoneAtRelease() async throws {
        let mock = MockCopilotAPI(
            sessions: [AgentSession(sessionId: "A", origin: "chat")],
            history: [:],
            pendingApprovals: [],
            pendingQuestions: []
        )
        let store = CopilotStore(api: mock)
        await store.selectSession("A")
        store.setDraftText("请回答问题", for: store.draftOwner)
        let task = try XCTUnwrap(store.submit(store.intent()))
        try await waitUntil { await mock.sentCalls.count == 1 }
        let bubbleID = try XCTUnwrap(store.messages.last(where: { $0.role == .assistant })?.id)

        await mock.yield(makeTurnStatsEvent("delta") { $0.content = "半截" })
        try await waitUntil { store.messages.last(where: { $0.role == .assistant })?.content == "半截" }
        await mock.finishStream(throwing: .network("断开"))
        await task.value
        try await waitUntil { !store.isStreaming }

        let stats = try XCTUnwrap(TurnStatsLedger.shared.stats(forBubbleID: bubbleID))
        XCTAssertNotNil(stats.firstDeltaAt)
        XCTAssertNotNil(stats.doneAt, "未走到 done 帧时 release 兜底落结束时间")
        XCTAssertTrue(stats.isEstimated, "无 usage 事件 → 字符估算并带 ≈")
    }

    // MARK: - Helpers

    private func makeTurnStatsEvent(_ type: String, _ configure: (inout AgentStreamEvent) -> Void = { _ in }) -> AgentStreamEvent {
        var event = AgentStreamEvent(type: type)
        configure(&event)
        return event
    }

    @MainActor
    private func waitUntil(timeout: TimeInterval = 3, _ condition: @escaping @MainActor () async -> Bool) async throws {
        let deadline = Date().addingTimeInterval(timeout)
        while Date() < deadline {
            if await condition() { return }
            try? await Task.sleep(nanoseconds: 2_000_000)
        }
        let settled = await condition()
        XCTAssertTrue(settled, "等待超时")
    }
}
