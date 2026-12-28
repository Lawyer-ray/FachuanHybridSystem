import Foundation
import XCTest
@testable import FachuanKit
@testable import FachuanKitUI

/// R2-008（P3）：流式/滚动时 SwiftUI Fault `<OnScrollGeometryChange Modifier> tried to update
/// multiple times per frame`。修复分两层：
/// 1) `ChatScrollFollowPolicy.geometryAction(previous:current:...)`：量化等值采样直接短路
///    （`shouldApply == false`），不写状态、不调度跟底；
/// 2) `ChatScrollGeometryCoalescer`：同一帧/同一轮次内的多次不同采样只保留最后一次，
///    在布局事务之外（下一 `@MainActor` 轮次）应用一次。
/// 本文件钉住纯逻辑与状态写次数；表面效果（系统日志不再打 Fault）需真机复测。
@MainActor
final class MacR2ScrollGeometryCoalesceTests: XCTestCase {
    // MARK: - Helpers

    private func waitUntil(
        _ label: String,
        timeout: Duration = .seconds(2),
        _ condition: @MainActor () -> Bool
    ) async throws {
        let deadline = ContinuousClock.now + timeout
        while !condition() {
            if ContinuousClock.now > deadline {
                XCTFail("等待超时：\(label)")
                return
            }
            try await Task.sleep(for: .milliseconds(5))
        }
    }

    private func sample(
        contentHeight: CGFloat,
        visibleMinY: CGFloat = 0,
        visibleMaxY: CGFloat? = nil,
        visibleHeight: CGFloat = 700,
        isStreaming: Bool
    ) -> ChatScrollTrackedSample {
        ChatScrollFollowPolicy.sample(
            contentHeight: contentHeight,
            visibleMinY: visibleMinY,
            visibleMaxY: visibleMaxY ?? contentHeight,
            visibleHeight: visibleHeight,
            isStreaming: isStreaming
        )
    }

    // MARK: - 1. 纯函数：量化等值采样短路

    func testIdenticalSamplesShortCircuitToNoOp() {
        let s = sample(contentHeight: 1580, isStreaming: true)
        let action = ChatScrollFollowPolicy.geometryAction(
            previous: s,
            current: s,
            wasAtBottom: true,
            isUserInteracting: false
        )
        XCTAssertFalse(action.shouldApply, "previous == current（量化后等值）必须短路，不写任何状态")
        XCTAssertTrue(action.isAtBottom, "短路时保留原有贴底状态")
        XCTAssertFalse(action.shouldFollowBottom)
        XCTAssertFalse(action.shouldCancelFollow)
    }

    func testSamplesWithinSameFourPointBucketAreEqual() {
        let a = sample(contentHeight: 1580.2, isStreaming: true)
        let b = sample(contentHeight: 1580.9, isStreaming: true)
        XCTAssertEqual(a, b, "4pt 量化后同一桶内采样必须相等")
        let action = ChatScrollFollowPolicy.geometryAction(
            previous: a,
            current: b,
            wasAtBottom: false,
            isUserInteracting: false
        )
        XCTAssertFalse(action.shouldApply)
        XCTAssertFalse(action.isAtBottom)
    }

    func testIdleChangeCancelsFollowAndWritesBottomFlag() {
        let wasNear = sample(contentHeight: 1500, isStreaming: false)
        let nowFar = sample(contentHeight: 1500, visibleMinY: 100, visibleMaxY: 800, visibleHeight: 700, isStreaming: false)
        let action = ChatScrollFollowPolicy.geometryAction(
            previous: wasNear,
            current: nowFar,
            wasAtBottom: true,
            isUserInteracting: false
        )
        XCTAssertTrue(action.shouldApply)
        XCTAssertFalse(action.isAtBottom)
        XCTAssertTrue(action.shouldCancelFollow)
        XCTAssertFalse(action.shouldFollowBottom)
    }

    func testStreamingFarSampleMarksNotAtBottom() {
        let near = sample(contentHeight: 2000, visibleMinY: 1300, visibleMaxY: 2000, isStreaming: true)
        let far = sample(contentHeight: 2000, visibleMinY: 100, visibleMaxY: 800, isStreaming: true)
        XCTAssertEqual(far, .streamingFarFromBottom)
        let action = ChatScrollFollowPolicy.geometryAction(
            previous: near,
            current: far,
            wasAtBottom: true,
            isUserInteracting: false
        )
        XCTAssertTrue(action.shouldApply)
        XCTAssertFalse(action.isAtBottom)
        XCTAssertTrue(action.shouldCancelFollow)
    }

    func testStreamingNearGrowthRequestsFollow() {
        // 流式贴底区（距底 ≤ 120pt）：内容增长后可见窗口也向下跟（visibleMinY 增大 = 向下滚），
        // 仍贴底且距底 > 2pt → 必须继续跟底。
        let before = sample(contentHeight: 1400, visibleMinY: 700, visibleMaxY: 1400, isStreaming: true)
        let after = sample(contentHeight: 1520, visibleMinY: 800, visibleMaxY: 1500, isStreaming: true)
        guard case .streamingNear = before, case .streamingNear = after else {
            return XCTFail("两份采样都应落在 streamingNear 区")
        }
        let action = ChatScrollFollowPolicy.geometryAction(
            previous: before,
            current: after,
            wasAtBottom: true,
            isUserInteracting: false
        )
        XCTAssertTrue(action.shouldApply)
        XCTAssertTrue(action.isAtBottom)
        XCTAssertTrue(action.shouldFollowBottom, "流式贴底区内容增长必须继续跟底")
    }

    func testNonStreamingEqualIdleSamplesNeverRewriteState() {
        // 完成态整段滚动只关心是否贴底；同一布尔值重复采样（distance 仍 ≤ 40pt）全部短路。
        let atBottom = sample(contentHeight: 1500, visibleMinY: 800, visibleMaxY: 1500, isStreaming: false)
        XCTAssertEqual(atBottom, .idle(isNearBottom: true))
        for height in stride(from: CGFloat(1500), through: 1540, by: 10) {
            let again = sample(contentHeight: height, visibleMinY: 800, visibleMaxY: 1500, isStreaming: false)
            XCTAssertEqual(again, .idle(isNearBottom: true), "height=\(height) 仍在近底阈值内")
            let action = ChatScrollFollowPolicy.geometryAction(
                previous: atBottom,
                current: again,
                wasAtBottom: true,
                isUserInteracting: false
            )
            XCTAssertFalse(action.shouldApply)
        }
        // 超过阈值才改变布尔值，此时 must apply。
        let far = sample(contentHeight: 1600, visibleMinY: 800, visibleMaxY: 1500, isStreaming: false)
        XCTAssertEqual(far, .idle(isNearBottom: false))
        XCTAssertTrue(
            ChatScrollFollowPolicy.geometryAction(previous: atBottom, current: far, wasAtBottom: true, isUserInteracting: false)
                .shouldApply
        )
    }

    // MARK: - 2. 同帧合并器：等值不排队、不同值只应用最后一次

    func testCoalescerDropsEqualSamplesWithoutScheduling() {
        let coalescer = ChatScrollGeometryCoalescer()
        let s = sample(contentHeight: 1580, isStreaming: true)
        var runs = 0
        coalescer.submit(previous: s, current: s) { runs += 1 }
        XCTAssertFalse(coalescer.hasPending)
        XCTAssertFalse(coalescer.isScheduled, "等值采样不得调度主线程轮次")
        coalescer.flushPending()
        XCTAssertEqual(runs, 0)
        XCTAssertEqual(coalescer.appliedCount, 0)
    }

    func testCoalescerAppliesOnlyLatestSampleOncePerTurn() async throws {
        let coalescer = ChatScrollGeometryCoalescer()
        let s1 = sample(contentHeight: 1400, isStreaming: true)
        let s2 = sample(contentHeight: 1580, isStreaming: true)
        let s3 = sample(contentHeight: 1700, isStreaming: true)
        var applied: [CGFloat] = []
        coalescer.submit(previous: s1, current: s2) { applied.append(1580) }
        coalescer.submit(previous: s2, current: s3) { applied.append(1700) }
        XCTAssertTrue(coalescer.hasPending, "同一轮次内只保留待处理闭包")
        XCTAssertTrue(coalescer.isScheduled, "首个到达者已调度下一主线程轮次")
        try await waitUntil("合并器在下一轮次应用一次") { coalescer.appliedCount == 1 }
        XCTAssertEqual(applied, [1700], "同帧多次不同采样只应用最后一次（最终态）")
        XCTAssertFalse(coalescer.hasPending)
        XCTAssertFalse(coalescer.isScheduled)
        // 让出若干轮次确认不会重复应用。
        try await Task.sleep(for: .milliseconds(30))
        XCTAssertEqual(applied, [1700])
        XCTAssertEqual(coalescer.appliedCount, 1)
    }

    func testCoalescerReschedulesForNextTurnAfterFlush() async throws {
        let coalescer = ChatScrollGeometryCoalescer()
        let s1 = sample(contentHeight: 1400, isStreaming: true)
        let s2 = sample(contentHeight: 1580, isStreaming: true)
        let s3 = sample(contentHeight: 1700, isStreaming: true)
        var applied: [CGFloat] = []
        coalescer.submit(previous: s1, current: s2) { applied.append(1580) }
        try await waitUntil("第一轮次应用") { coalescer.appliedCount == 1 }
        coalescer.submit(previous: s2, current: s3) { applied.append(1700) }
        try await waitUntil("第二轮次应用") { coalescer.appliedCount == 2 }
        XCTAssertEqual(applied, [1580, 1700])
    }

    // MARK: - 3. 与真实状态机相连：同帧重复采样不触发额外状态写

    func testRepeatedSameFrameSamplesDoNotWriteScrollStateOrReadingAnchor() async throws {
        let scrollState = ChatScrollBottomState()
        let readingStore = ReadingAnchorStore()
        let key = DraftKey(account: .temporary, destination: .local(UUID()), scope: .chat)
        let coalescer = ChatScrollGeometryCoalescer()
        var followCalls = 0
        var writeCount = 0

        let first = sample(contentHeight: 1400, visibleMinY: 700, visibleMaxY: 1400, isStreaming: true)
        let second = sample(contentHeight: 1520, visibleMinY: 800, visibleMaxY: 1500, isStreaming: true)

        func handle(previous: ChatScrollTrackedSample, current: ChatScrollTrackedSample) {
            coalescer.submit(previous: previous, current: current) {
                let action = ChatScrollFollowPolicy.geometryAction(
                    previous: previous,
                    current: current,
                    wasAtBottom: scrollState.isAtBottom,
                    isUserInteracting: scrollState.isUserInteracting
                )
                guard action.shouldApply else { return }
                writeCount += 1
                if action.shouldCancelFollow { scrollState.cancelPendingFollow() }
                scrollState.setAtBottom(action.isAtBottom)
                readingStore.setAtBottom(action.isAtBottom, for: key)
                if action.shouldFollowBottom {
                    scrollState.scheduleFollowBottom { followCalls += 1 }
                }
            }
        }

        // 同一帧内 onScrollGeometryChange 连续回调：growth → 再加 20pt 量化到同一桶。
        handle(previous: first, current: second)
        handle(previous: second, current: second) // 量化等值 → 直接短路
        handle(previous: second, current: second)
        try await waitUntil("状态应用一次") { writeCount == 1 }
        try await Task.sleep(for: .milliseconds(20))
        XCTAssertEqual(writeCount, 1, "同一帧多次等值采样只允许一次状态写")
        XCTAssertEqual(followCalls, 1, "只调度一次跟底")

        // 再来一次等值采样（跨帧但几何量化未变）：不产生任何新写。
        handle(previous: second, current: second)
        try await Task.sleep(for: .milliseconds(20))
        XCTAssertEqual(writeCount, 1)
        XCTAssertEqual(followCalls, 1)
        XCTAssertEqual(coalescer.appliedCount, 1)
    }
}
