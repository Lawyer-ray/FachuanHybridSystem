import Foundation
import XCTest
@testable import FachuanKit
@testable import FachuanKitUI

/// 批 11 补齐（对齐 Web `MessageList.tsx` / `TurnRail.tsx` / `LaneUsageChip.tsx` / `domain/usage.ts`）：
/// - 大纲显示门槛：`scrollTop > 60 && turns.length >= 4`；
/// - 当前轮高亮随滚动位置前移（最后一个越过阅读线 +80pt 的提问锚点，空集回退最后一条 user）；
/// - `TurnStatsLedger` 按 lane（agent kind）记账与查询；
/// - 分栏用量格式化（`laneUsageBadge` / `laneUsageDetail` / `laneUsageChip`）逐条对齐 Web `usage.test.ts`。
final class TurnOutlineScrollAndLaneStatsTests: XCTestCase {
    // MARK: - 显示门槛（对齐 MessageList.tsx）

    func testVisibilityRequiresScrolledUpAndAtLeastFourTurns() {
        XCTAssertFalse(TurnOutlineVisibility.shouldShow(turnsCount: 4, scrolledUp: false),
                       "未上翻不显示（Web scrollTop > 60）")
        XCTAssertFalse(TurnOutlineVisibility.shouldShow(turnsCount: 3, scrolledUp: true),
                       "少于 4 轮不显示（Web turns.length >= 4）")
        XCTAssertTrue(TurnOutlineVisibility.shouldShow(turnsCount: 4, scrolledUp: true))
        XCTAssertTrue(TurnOutlineVisibility.shouldShow(turnsCount: 12, scrolledUp: true))
    }

    func testScrolledUpThresholdIsStrictlyGreaterThanSixty() {
        XCTAssertFalse(TurnOutlineVisibility.isScrolledUp(scrollTop: 0))
        XCTAssertFalse(TurnOutlineVisibility.isScrolledUp(scrollTop: 60), "边界 60 不算上翻（Web > 60）")
        XCTAssertTrue(TurnOutlineVisibility.isScrolledUp(scrollTop: 60.5))
        XCTAssertFalse(TurnOutlineVisibility.isScrolledUp(scrollTop: .nan))
        XCTAssertFalse(TurnOutlineVisibility.isScrolledUp(scrollTop: -.infinity))
    }

    // MARK: - 当前轮选择（对齐 TurnRail 的 activePromptId 语义）

    func testActiveSelectionTakesLastReachedPromptInDocumentOrder() {
        // 可见集乱序传入，结果必须按文档顺序取最后一个到达阅读线的
        XCTAssertEqual(
            TurnOutlineActiveSelection.resolve(
                visiblePromptIds: ["u3", "u1"],
                ordered: ["u1", "u2", "u3", "u4"],
                fallback: "u4"
            ),
            "u3"
        )
    }

    func testActiveSelectionEmptyFallsBackToLastUserMessage() {
        XCTAssertEqual(
            TurnOutlineActiveSelection.resolve(visiblePromptIds: [], ordered: ["u1", "u2"], fallback: "u2"),
            "u2"
        )
        XCTAssertNil(TurnOutlineActiveSelection.resolve(visiblePromptIds: [], ordered: [], fallback: nil))
    }

    func testActiveSelectionIgnoresUnknownPromptIdsAndFallsBackWhenNoneMatch() {
        XCTAssertEqual(
            TurnOutlineActiveSelection.resolve(
                visiblePromptIds: ["ghost"],
                ordered: ["u1", "u2"],
                fallback: "u2"
            ),
            "u2"
        )
        XCTAssertEqual(
            TurnOutlineActiveSelection.resolve(
                visiblePromptIds: ["u1", "u2"],
                ordered: ["u1", "u2"],
                fallback: nil
            ),
            "u2"
        )
    }

    // MARK: - 跟踪器纯状态解析（滚动位置 + 锚点 minY）

    func testResolveStateHidesBelowThresholdAndReportsNilActive() {
        let state = TurnOutlineScrollTracker.resolveState(
            scrollTop: 60,
            promptMinY: ["u1": -500, "u2": 20],
            orderedPromptIds: ["u1", "u2", "u3", "u4"],
            fallbackPromptId: "u4"
        )
        XCTAssertFalse(state.visible)
        XCTAssertNil(state.activePromptId)
    }

    func testResolveStateMovesActiveForwardWithScrollAndUsesReadingLine() {
        let ordered = ["u1", "u2", "u3", "u4"]
        // 已上翻：u1/u2 都已在阅读线（<= 80）之上 → 当前轮是 u2
        let first = TurnOutlineScrollTracker.resolveState(
            scrollTop: 300,
            promptMinY: ["u1": -700, "u2": 60, "u3": 480, "u4": 900],
            orderedPromptIds: ordered,
            fallbackPromptId: "u4"
        )
        XCTAssertTrue(first.visible)
        XCTAssertEqual(first.activePromptId, "u2")

        // 继续上翻到第 3 轮越过阅读线 → 当前轮前移到 u3
        let second = TurnOutlineScrollTracker.resolveState(
            scrollTop: 900,
            promptMinY: ["u1": -1300, "u2": -540, "u3": 79, "u4": 600],
            orderedPromptIds: ordered,
            fallbackPromptId: "u4"
        )
        XCTAssertEqual(second.activePromptId, "u3")

        // 回到顶部附近（u1 顶到 100，还没越过 80）→ 空集回退 fallback（最后一条 user）
        let third = TurnOutlineScrollTracker.resolveState(
            scrollTop: 100,
            promptMinY: ["u1": 100, "u2": 800, "u3": 1500, "u4": 2200],
            orderedPromptIds: ordered,
            fallbackPromptId: "u4"
        )
        XCTAssertTrue(third.visible)
        XCTAssertEqual(third.activePromptId, "u4")
    }

    func testResolveStateBoundaryAtExactlyEightyCountsAsReached() {
        let state = TurnOutlineScrollTracker.resolveState(
            scrollTop: 200,
            promptMinY: ["u1": -300, "u2": 80, "u3": 200, "u4": 400],
            orderedPromptIds: ["u1", "u2", "u3", "u4"],
            fallbackPromptId: "u4"
        )
        XCTAssertEqual(state.activePromptId, "u2", "Web 判据是 top <= containerTop + 80（含边界）")
    }

    func testResolveStateFallbackWhenAnchorsNotYetMeasured() {
        let state = TurnOutlineScrollTracker.resolveState(
            scrollTop: 300,
            promptMinY: [:],
            orderedPromptIds: ["u1", "u2", "u3", "u4"],
            fallbackPromptId: "u4"
        )
        XCTAssertTrue(state.visible)
        XCTAssertEqual(state.activePromptId, "u4", "LazyVStack 尚未测量任何锚点时回退最后一条 user")
    }

    // MARK: - 跟踪器发布（合帧 + 去重）

    @MainActor
    func testTrackerPublishesCoalescedStateAndDeduplicatesEqualNotifications() async {
        let tracker = TurnOutlineScrollTracker()
        var received: [TurnOutlineScrollTracker.PublishedState] = []
        tracker.onStateChange = { received.append($0) }

        tracker.updateTurns(orderedPromptIds: ["u1", "u2", "u3", "u4"], fallbackPromptId: "u4")
        tracker.setPromptMinY(-700, promptId: "u1")
        tracker.setPromptMinY(60, promptId: "u2")
        tracker.setPromptMinY(480, promptId: "u3")
        tracker.setPromptMinY(900, promptId: "u4")
        tracker.setScrollTop(300)

        try? await Task.sleep(for: .milliseconds(40))
        XCTAssertEqual(received.last, .init(visible: true, activePromptId: "u2"))

        // 相同输入（同值写入被 guard 短路）不应重复发布
        let countBefore = received.count
        tracker.setScrollTop(300)
        tracker.setPromptMinY(60, promptId: "u2")
        try? await Task.sleep(for: .milliseconds(40))
        XCTAssertEqual(received.count, countBefore)

        // 滚回贴顶：隐藏且 active 归 nil
        tracker.setScrollTop(0)
        try? await Task.sleep(for: .milliseconds(40))
        XCTAssertEqual(received.last, .init(visible: false, activePromptId: nil))
    }

    @MainActor
    func testTrackerDropsAnchorsOutsideTurnsAndFiltersOutOfRangeValues() async {
        let tracker = TurnOutlineScrollTracker()
        tracker.updateTurns(orderedPromptIds: ["u1", "u2", "u3", "u4"], fallbackPromptId: "u4")
        tracker.setPromptMinY(.nan, promptId: "u1")
        tracker.setPromptMinY(100, promptId: "ghost")
        tracker.setScrollTop(.nan)
        try? await Task.sleep(for: .milliseconds(40))
        XCTAssertEqual(tracker.publishedState, .init(visible: false, activePromptId: nil))

        tracker.setPromptMinY(-500, promptId: "u1")
        tracker.setScrollTop(300)
        try? await Task.sleep(for: .milliseconds(40))
        XCTAssertEqual(tracker.publishedState, .init(visible: true, activePromptId: "u1"))

        // 轮次列表缩短（切到只有 2 轮的会话/窗口）：旧轮次锚点被清掉，入口隐藏
        tracker.updateTurns(orderedPromptIds: ["u1", "u2"], fallbackPromptId: "u2")
        try? await Task.sleep(for: .milliseconds(40))
        XCTAssertEqual(tracker.publishedState, .init(visible: false, activePromptId: nil))
    }

    // MARK: - TurnStatsLedger 分栏账

    @MainActor
    func testLedgerRecordsPerLaneDeltaUsageDoneAndLooksUpByBubble() {
        let ledger = TurnStatsLedger()
        let turnID = UUID()
        let start = Date(timeIntervalSince1970: 1_000)
        ledger.register(turnID: turnID, userID: "u1", bubbleIDs: ["b-pi", "b-dsh"], draftKey: nil)

        // 整轮 delta 写一次 + 分栏 delta 各写各的（与 flushPendingStreamText 实际调用口径一致）
        ledger.recordDelta(turnID: turnID, chunks: ["你好"], at: start)
        ledger.recordLaneDelta(turnID: turnID, lane: "pi", chunks: ["你好"], at: start)
        ledger.recordLaneDelta(turnID: turnID, lane: "dsh", chunks: ["abcdefgh"], at: start.addingTimeInterval(1))

        // 整轮账只收整轮写入的那一份，不被分栏写入重复累加
        XCTAssertEqual(ledger.stats(forBubbleID: "b-pi")?.estimatedTokens, 1)
        XCTAssertEqual(ledger.laneStats(forBubbleID: "b-pi", lane: "pi")?.estimatedTokens, 1)
        XCTAssertEqual(ledger.laneStats(forBubbleID: "b-dsh", lane: "dsh")?.estimatedTokens, 2)
        XCTAssertEqual(ledger.laneStats(forUserID: "u1", lane: "pi")?.firstDeltaAt, start)
        XCTAssertEqual(ledger.laneStats(forUserID: "u1", lane: "dsh")?.firstDeltaAt, start.addingTimeInterval(1))
        XCTAssertNil(ledger.laneStats(forBubbleID: "b-pi", lane: "unknown"), "没记录过的栏返回 nil")
        XCTAssertEqual(ledger.laneStats(turnID: turnID, lane: "pi")?.estimatedTokens, 1)

        ledger.recordLaneUsage(
            turnID: turnID,
            lane: "pi",
            output: 120,
            input: 300,
            cacheRead: 900,
            cacheWrite: 30,
            at: start
        )
        ledger.recordLaneUsage(turnID: turnID, lane: "pi", output: 10, input: nil, cacheRead: nil, cacheWrite: 0, at: start)
        let pi = ledger.laneStats(forBubbleID: "b-pi", lane: "pi")
        XCTAssertEqual(pi?.exactOutputTokens, 130)
        XCTAssertEqual(pi?.inputTokens, 300, "nil 桶不写 0，已有值不被 nil 覆盖")
        XCTAssertEqual(pi?.cacheReadTokens, 900)
        XCTAssertEqual(pi?.cacheWriteTokens, 30, "显式 0 不把已有值冲掉（+ max(0, 0)）")
        XCTAssertEqual(pi?.outputTokens, 130, "精确值优先")
        XCTAssertFalse(pi?.isEstimated ?? true)
        // 整轮账未被分栏 usage 重复累加
        XCTAssertNil(ledger.stats(forBubbleID: "b-pi")?.exactOutputTokens)

        ledger.recordDone(turnID: turnID, lane: "pi", at: start.addingTimeInterval(4))
        ledger.recordDone(turnID: turnID, lane: "pi", at: start.addingTimeInterval(9))
        XCTAssertEqual(ledger.laneStats(forBubbleID: "b-pi", lane: "pi")?.doneAt, start.addingTimeInterval(4),
                       "单栏 done 只落第一次")
        XCTAssertNil(ledger.stats(forBubbleID: "b-pi")?.doneAt, "单栏 done 不落整轮 doneAt")
        XCTAssertEqual(ledger.laneStats(forBubbleID: "b-pi", lane: "pi")?.durationMs, 4000)

        // 整轮 done 仍按旧语义落整轮账
        ledger.recordDone(turnID: turnID, at: start.addingTimeInterval(5))
        XCTAssertEqual(ledger.stats(forBubbleID: "b-pi")?.doneAt, start.addingTimeInterval(5))
    }

    @MainActor
    func testLedgerRecordDeltaWithLaneWritesBothWholeTurnAndLane() {
        let ledger = TurnStatsLedger()
        let turnID = UUID()
        ledger.register(turnID: turnID, userID: nil, bubbleIDs: ["b"], draftKey: nil)
        ledger.recordDelta(turnID: turnID, lane: "pi", chunks: ["你好", "abcdefgh"])
        XCTAssertEqual(ledger.stats(forBubbleID: "b")?.estimatedTokens, 3)
        XCTAssertEqual(ledger.laneStats(turnID: turnID, lane: "pi")?.estimatedTokens, 3)
    }

    @MainActor
    func testLedgerRecordUsageWithLaneAccumulatesBothLedgers() {
        let ledger = TurnStatsLedger()
        let turnID = UUID()
        ledger.register(turnID: turnID, userID: "u", bubbleIDs: ["b1", "b2"], draftKey: nil)
        ledger.recordUsage(turnID: turnID, lane: "dsh", output: 80, input: 10, cacheRead: 5, cacheWrite: 0)
        ledger.recordUsage(turnID: turnID, lane: "dsh", output: 20)
        XCTAssertEqual(ledger.stats(forBubbleID: "b1")?.exactOutputTokens, 100)
        XCTAssertEqual(ledger.laneStats(forBubbleID: "b2", lane: "dsh")?.exactOutputTokens, 100)
        XCTAssertEqual(ledger.laneStats(forBubbleID: "b2", lane: "dsh")?.inputTokens, 10)
    }

    @MainActor
    func testLedgerForgetAndOverflowDropLaneStats() {
        let ledger = TurnStatsLedger()
        let turnID = UUID()
        ledger.register(turnID: turnID, userID: "u1", bubbleIDs: ["b1"], draftKey: nil)
        ledger.recordLaneDelta(turnID: turnID, lane: "pi", chunks: ["你好"])
        XCTAssertNotNil(ledger.laneStats(forBubbleID: "b1", lane: "pi"))
        ledger.forget(turnID: turnID)
        XCTAssertNil(ledger.laneStats(forBubbleID: "b1", lane: "pi"))
        XCTAssertNil(ledger.laneStats(turnID: turnID, lane: "pi"))

        var firstTurn: UUID?
        for index in 0..<(TurnStatsLedger.capacity + 2) {
            let id = UUID()
            if index == 0 { firstTurn = id }
            ledger.register(turnID: id, userID: "u\(index)", bubbleIDs: ["b\(index)"], draftKey: nil)
            ledger.recordLaneDelta(turnID: id, lane: "pi", chunks: ["你好"])
        }
        XCTAssertNil(ledger.laneStats(turnID: firstTurn ?? UUID(), lane: "pi"), "最旧一轮的分栏账随淘汰清掉")
    }

    // MARK: - 分栏用量格式化（对齐 Web usage.ts / usage.test.ts）

    func testLaneUsageFromStatsAndTotals() {
        let stats = TurnLaneStats(
            firstDeltaAt: Date(timeIntervalSince1970: 1),
            lastDeltaAt: Date(timeIntervalSince1970: 4),
            doneAt: Date(timeIntervalSince1970: 5),
            estimatedTokens: 999,
            exactOutputTokens: 200,
            inputTokens: 50,
            cacheReadTokens: 950
        )
        let usage = TurnStatsFormatting.laneUsageFromStats(stats)
        XCTAssertEqual(usage.outputTokens, 200, "精确值优先于字符估算")
        XCTAssertEqual(usage.estimated, false)
        XCTAssertNil(usage.ttftMs, "实时路径拿不到首字耗时，不编 0")
        XCTAssertEqual(usage.durationMs, 4000, "首字 → done")
        XCTAssertEqual(TurnStatsFormatting.laneUsageTotal(usage), 1200)
        XCTAssertEqual(TurnStatsFormatting.laneUsageSpeed(usage) ?? -1, 50, accuracy: 0.0001)
        XCTAssertEqual(TurnStatsFormatting.laneUsageCacheHitRate(usage) ?? -1, 950 / 1000, accuracy: 0.00001)

        let estimatedOnly = TurnStatsFormatting.laneUsageFromStats(TurnLaneStats(
            firstDeltaAt: Date(timeIntervalSince1970: 0),
            doneAt: Date(timeIntervalSince1970: 2),
            estimatedTokens: 80
        ))
        XCTAssertEqual(estimatedOnly.estimated, true)
        XCTAssertEqual(estimatedOnly.outputTokens, 80)
    }

    func testLaneUsageSpeedMissingOrBelowTenthSecondIsNil() {
        XCTAssertNil(TurnStatsFormatting.laneUsageSpeed(LaneUsage(outputTokens: nil, durationMs: 1000)))
        XCTAssertNil(TurnStatsFormatting.laneUsageSpeed(LaneUsage(outputTokens: 40, durationMs: nil)))
        XCTAssertNil(TurnStatsFormatting.laneUsageSpeed(LaneUsage(outputTokens: 40, durationMs: 50)))
    }

    func testFormatPercentClampsAndRounds() {
        XCTAssertEqual(TurnStatsFormatting.formatPercent(0.6234), "62%")
        XCTAssertEqual(TurnStatsFormatting.formatPercent(-1), "0%")
        XCTAssertEqual(TurnStatsFormatting.formatPercent(2), "100%")
        XCTAssertEqual(TurnStatsFormatting.formatPercent(.nan), "0%")
    }

    func testLaneUsageBadgeMatchesWebFormatWithAllSegments() {
        // 240 tok / 5s = 48.0 tok/s；总量 1250 → 1.3k；命中 900/(100+900+10) = 89%
        let usage = LaneUsage(
            outputTokens: 240,
            inputTokens: 100,
            cacheReadTokens: 900,
            cacheWriteTokens: 10,
            durationMs: 5000,
            estimated: false
        )
        XCTAssertEqual(TurnStatsFormatting.laneUsageBadge(usage), "48.0 tok/s · 1.3k tok · 缓存 89%")
    }

    func testLaneUsageBadgeOmitsMissingSegmentsAndPrefixesApproxOnce() {
        XCTAssertEqual(
            TurnStatsFormatting.laneUsageBadge(LaneUsage(outputTokens: 7, estimated: false)),
            "7 tok"
        )
        // 估算值：只加一个 ≈ 盖住整行
        let estimated = LaneUsage(outputTokens: 1200, durationMs: 4000, estimated: true)
        XCTAssertEqual(TurnStatsFormatting.laneUsageBadge(estimated), "≈300 tok/s · 1.2k tok")
        XCTAssertEqual(TurnStatsFormatting.laneUsageBadge(LaneUsage()).isEmpty, true)
    }

    func testLaneUsageDetailMatchesWebWithBucketsAndDurations() {
        let full = LaneUsage(
            outputTokens: 240,
            inputTokens: 100,
            cacheReadTokens: 900,
            cacheWriteTokens: 10,
            durationMs: 5000,
            estimated: false
        )
        XCTAssertEqual(
            TurnStatsFormatting.laneUsageDetail(full, model: "claude-sonnet"),
            "模型 claude-sonnet · 输入 100 tok · 输出 240 tok · 缓存读 900 tok · 缓存写 10 tok · 总耗时 5.0s"
        )
        // 缓存写 = 0（provider 上报的真 0）→ 省略该段；没有首字就不写「首字」
        let zeroWrite = LaneUsage(
            outputTokens: 320,
            inputTokens: 1200,
            cacheReadTokens: 4800,
            cacheWriteTokens: 0,
            ttftMs: 640,
            durationMs: 8000,
            estimated: false
        )
        let detail = TurnStatsFormatting.laneUsageDetail(zeroWrite)
        XCTAssertFalse(detail.contains("缓存写"))
        XCTAssertTrue(detail.contains("首字 640ms"))
        XCTAssertTrue(detail.contains("总耗时 8.0s"))
        XCTAssertFalse(detail.contains("模型"))
        XCTAssertEqual(TurnStatsFormatting.laneUsageDetail(LaneUsage(outputTokens: 7)), "输出 7 tok")
        // 明细不出现金额
        XCTAssertFalse(detail.contains("¥"))
        XCTAssertFalse(detail.contains("元"))
    }

    func testLaneUsageChipRequiresDoneAndPositiveTotal() {
        let running = TurnLaneStats(estimatedTokens: 100)
        XCTAssertNil(TurnStatsFormatting.laneUsageChip(running),
                     "默认只展示完成态静态数字（流式期间由底部 TurnStatsFooterView 承担）")
        XCTAssertNotNil(TurnStatsFormatting.laneUsageChip(running, requireDone: false))

        let doneEmpty = TurnLaneStats(doneAt: Date())
        XCTAssertNil(TurnStatsFormatting.laneUsageChip(doneEmpty), "一个数都没有时整块不渲染")

        let done = TurnLaneStats(
            firstDeltaAt: Date(timeIntervalSince1970: 0),
            doneAt: Date(timeIntervalSince1970: 4),
            estimatedTokens: 1200
        )
        let presentation = TurnStatsFormatting.laneUsageChip(done, model: "m1")
        XCTAssertEqual(presentation?.badge, "≈300 tok/s · 1.2k tok")
        XCTAssertEqual(presentation?.detail, "模型 m1 · 输出 ≈1.2k tok · 总耗时 4.0s")
    }

    // MARK: - 多答完整集成：usage / delta / done 的 lane 路由（SessionRun 多栏）

    @MainActor
    func testCopilotStoreMultiLaneStreamRoutesPerLaneStatsByAgent() async throws {
        let mock = MockCopilotAPI(
            sessions: [AgentSession(sessionId: "A", origin: "chat")],
            history: [:],
            pendingApprovals: [],
            pendingQuestions: []
        )
        let store = CopilotStore(api: mock)
        await store.selectSession("A")
        store.selectedAgents = [AgentSpec(kind: "pi"), AgentSpec(kind: "dsh")]
        store.setDraftText("对比两栏", for: store.draftOwner)
        let task = try XCTUnwrap(store.submit(store.intent()))
        try await waitUntil { await mock.sentCalls.count == 1 }

        var piEvent = AgentStreamEvent(type: "delta")
        piEvent.agent = "pi"
        piEvent.content = "你好"
        await mock.yield(piEvent)
        var dshEvent = AgentStreamEvent(type: "delta")
        dshEvent.agent = "dsh"
        dshEvent.content = "abcdefgh"
        await mock.yield(dshEvent)
        try await waitUntil {
            store.messages.filter { $0.role == .assistant }.contains { $0.agentKind == "pi" && $0.content == "你好" }
                && store.messages.contains { $0.agentKind == "dsh" && $0.content == "abcdefgh" }
        }
        let piBubbleID = try XCTUnwrap(store.messages.first(where: { $0.agentKind == "pi" })?.id)
        let dshBubbleID = try XCTUnwrap(store.messages.first(where: { $0.agentKind == "dsh" })?.id)

        var piUsage = AgentStreamEvent(type: "usage")
        piUsage.agent = "pi"
        piUsage.outputTokens = 40
        piUsage.inputTokens = 20
        piUsage.cacheReadTokens = 60
        piUsage.cacheWriteTokens = 0
        await mock.yield(piUsage)
        var dshUsage = AgentStreamEvent(type: "usage")
        dshUsage.agent = "dsh"
        dshUsage.outputTokens = 90
        dshUsage.inputTokens = 5
        dshUsage.cacheReadTokens = 95
        dshUsage.cacheWriteTokens = 0
        await mock.yield(dshUsage)
        try await waitUntil {
            TurnStatsLedger.shared.laneStats(forBubbleID: piBubbleID, lane: "pi")?.exactOutputTokens == 40
                && TurnStatsLedger.shared.laneStats(forBubbleID: dshBubbleID, lane: "dsh")?.exactOutputTokens == 90
        }

        // pi 先 done，dsh 还在流：pi 栏有 doneAt，dsh 还没有（栏头徽标只亮 pi）
        var piDone = AgentStreamEvent(type: "done")
        piDone.agent = "pi"
        piDone.messageId = 501
        piDone.finishReason = "ok"
        await mock.yield(piDone)
        let turnID = try XCTUnwrap(store.latestTurn)
        try await waitUntil { TurnStatsLedger.shared.laneStats(turnID: turnID, lane: "pi")?.doneAt != nil }
        XCTAssertNil(TurnStatsLedger.shared.laneStats(turnID: turnID, lane: "dsh")?.doneAt)
        let piStats = try XCTUnwrap(TurnStatsLedger.shared.laneStats(forBubbleID: piBubbleID, lane: "pi"))
        XCTAssertEqual(piStats.inputTokens, 20)
        XCTAssertEqual(piStats.cacheReadTokens, 60)
        XCTAssertEqual(piStats.cacheWriteTokens, 0)
        XCTAssertNotNil(TurnStatsFormatting.laneUsageChip(piStats))
        XCTAssertNil(TurnStatsFormatting.laneUsageChip(TurnLaneStats(estimatedTokens: 2)),
                     "dsh 未 done 时栏头不亮（完成态静态数字）")

        var dshDone = AgentStreamEvent(type: "done")
        dshDone.agent = "dsh"
        dshDone.messageId = 502
        dshDone.finishReason = "ok"
        await mock.yield(dshDone)
        await mock.finishStream()
        await task.value
        try await waitUntil { !store.isStreaming }
        try await waitUntil { TurnStatsLedger.shared.laneStats(turnID: turnID, lane: "dsh")?.doneAt != nil }

        let dshStats = try XCTUnwrap(TurnStatsLedger.shared.laneStats(forBubbleID: dshBubbleID, lane: "dsh"))
        XCTAssertEqual(dshStats.exactOutputTokens, 90)
        let dshChip = try XCTUnwrap(TurnStatsFormatting.laneUsageChip(dshStats))
        XCTAssertTrue(dshChip.badge.contains("tok"), "徽标：\(dshChip.badge)")
        XCTAssertTrue(dshChip.badge.contains("缓存 95%"), "缓存命中 95/(5+95)=95%：\(dshChip.badge)")
        // 整轮账仍聚合两栏输出
        let whole = try XCTUnwrap(TurnStatsLedger.shared.stats(forBubbleID: piBubbleID))
        XCTAssertEqual(whole.exactOutputTokens, 130)
        XCTAssertNotNil(whole.doneAt)
        TurnStatsLedger.shared.forget(turnID: turnID)
    }

    // MARK: - Helpers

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
