import XCTest
@testable import FachuanKit
@testable import FachuanKitUI

/// 流式节奏策略纯值测试：键入窗口 1.2s、主线程负载 0.7 进 / 0.4 出迟滞、
/// 正常 33ms / 流动 100ms / 让路 250ms 三档、非法输入与复位。
final class StreamPacingTests: XCTestCase {
    private let base = ContinuousClock.now

    private func at(_ ms: Int) -> ContinuousClock.Instant {
        base.advanced(by: .milliseconds(ms))
    }

    private func ms(_ duration: Duration) -> Int {
        let c = duration.components
        return Int(c.seconds * 1000) + Int(c.attoseconds / 1_000_000_000_000_000)
    }

    // MARK: - 三档间隔

    func testDefaultIsNormal33ms() {
        let policy = StreamPacingPolicy()
        XCTAssertEqual(policy.mode(now: at(0), mainThreadBusy: false), .normal)
        XCTAssertEqual(ms(policy.interval(now: at(0), mainThreadBusy: false)), 33)
        XCTAssertEqual(StreamPacingPolicy.interval(for: .normal), .milliseconds(33))
        XCTAssertEqual(StreamPacingPolicy.interval(for: .flowing), .milliseconds(100))
        XCTAssertEqual(StreamPacingPolicy.interval(for: .held), .milliseconds(250))
    }

    func testFlowingModeReturns100msWhenIdle() {
        var policy = StreamPacingPolicy(prefersFlowing: true)
        XCTAssertEqual(policy.mode(now: at(0), mainThreadBusy: false), .flowing)
        XCTAssertEqual(ms(policy.interval(now: at(0), mainThreadBusy: false)), 100)
        // 外部喂主线程忙 → 让路 250ms 覆盖流动档
        XCTAssertEqual(policy.mode(now: at(0), mainThreadBusy: true), .held)
        XCTAssertEqual(ms(policy.interval(now: at(0), mainThreadBusy: true)), 250)
        XCTAssertTrue(policy.isHolding(now: at(0), mainThreadBusy: true))
        policy.prefersFlowing = false
        XCTAssertEqual(policy.mode(now: at(0), mainThreadBusy: false), .normal)
    }

    // MARK: - 键入窗口

    func testTypingHoldsWithinWindow() {
        var policy = StreamPacingPolicy()
        policy.noteTyping(now: at(100))
        // 刚敲完、0.6s 后、1.199s 后都在 1.2s 窗内 → held 250ms
        for offset in [100, 700, 1299] {
            XCTAssertEqual(policy.mode(now: at(offset), mainThreadBusy: false), .held, "t=\(offset) 仍在键入窗口")
            XCTAssertEqual(ms(policy.interval(now: at(offset), mainThreadBusy: false)), 250)
        }
    }

    func testTypingWindowExpiresRestoresNormal() {
        var policy = StreamPacingPolicy()
        policy.noteTyping(now: at(100))
        // 恰好 1.2s：窗口语义为 `< typingWindow`，到点即恢复
        XCTAssertEqual(policy.mode(now: at(1300), mainThreadBusy: false), .normal)
        XCTAssertEqual(ms(policy.interval(now: at(1300), mainThreadBusy: false)), 33)
        XCTAssertFalse(policy.isHolding(now: at(1300), mainThreadBusy: false))
        // 再次键入重新进入窗口
        policy.noteTyping(now: at(2000))
        XCTAssertEqual(policy.mode(now: at(2500), mainThreadBusy: false), .held)
        XCTAssertEqual(policy.mode(now: at(3200), mainThreadBusy: false), .normal)
    }

    func testTypingHoldsEvenInFlowingMode() {
        var policy = StreamPacingPolicy(prefersFlowing: true)
        policy.noteTyping(now: at(0))
        XCTAssertEqual(policy.mode(now: at(500), mainThreadBusy: false), .held)
        XCTAssertEqual(policy.mode(now: at(1200), mainThreadBusy: false), .flowing)
    }

    // MARK: - 主线程负载迟滞

    func testHysteresisDoesNotFlapBetweenThresholds() {
        // 初始空闲：0.69 仍空闲；0.70 进入忙
        XCTAssertFalse(StreamPacingPolicy.nextLoaded(current: false, busyShare: 0.69))
        XCTAssertTrue(StreamPacingPolicy.nextLoaded(current: false, busyShare: 0.70))
        // 已忙：0.55 / 0.41 保持忙（阈值间不抖）；0.40 及以下才退出
        XCTAssertTrue(StreamPacingPolicy.nextLoaded(current: true, busyShare: 0.55))
        XCTAssertTrue(StreamPacingPolicy.nextLoaded(current: true, busyShare: 0.41))
        XCTAssertFalse(StreamPacingPolicy.nextLoaded(current: true, busyShare: 0.40))
        XCTAssertFalse(StreamPacingPolicy.nextLoaded(current: true, busyShare: 0.10))
        // 连续 0.5 上下振荡：状态不变，不 flap
        var loaded = false
        for share in [0.5, 0.6, 0.5, 0.65, 0.69, 0.5] {
            loaded = StreamPacingPolicy.nextLoaded(current: loaded, busyShare: share)
        }
        XCTAssertFalse(loaded)
        loaded = true
        for share in [0.5, 0.45, 0.41, 0.5, 0.6, 0.41] {
            loaded = StreamPacingPolicy.nextLoaded(current: loaded, busyShare: share)
        }
        XCTAssertTrue(loaded)
    }

    func testNoteMainThreadSettlesOn300msWindowAndHolds() {
        var policy = StreamPacingPolicy()
        // 首样本只开窗；窗口未满 0.3s 均不结算
        XCTAssertFalse(policy.noteMainThread(busyShare: 0.9, now: at(0)))
        XCTAssertFalse(policy.noteMainThread(busyShare: 0.9, now: at(200)))
        XCTAssertFalse(policy.isMainThreadLoaded)
        // 满 0.3s：0.8 ≥ 0.7 进入忙
        XCTAssertTrue(policy.noteMainThread(busyShare: 0.8, now: at(300)))
        XCTAssertTrue(policy.isMainThreadLoaded)
        XCTAssertEqual(policy.mode(now: at(300), mainThreadBusy: false), .held)
        // 下一个窗口只给 0.5（阈值间）：保持忙
        XCTAssertTrue(policy.noteMainThread(busyShare: 0.5, now: at(600)))
        XCTAssertTrue(policy.isMainThreadLoaded)
        // 再下一个窗口 0.4：退出忙 → 恢复 normal
        XCTAssertTrue(policy.noteMainThread(busyShare: 0.4, now: at(900)))
        XCTAssertFalse(policy.isMainThreadLoaded)
        XCTAssertEqual(policy.mode(now: at(900), mainThreadBusy: false), .normal)
        // 结算后重新开窗：不足 0.3s 的新样本不结算
        XCTAssertFalse(policy.noteMainThread(busyShare: 0.9, now: at(1000)))
        XCTAssertFalse(policy.isMainThreadLoaded)
    }

    func testInvalidLoadSamplesAreIgnoredAndOutOfRangeIsClamped() {
        var policy = StreamPacingPolicy()
        // 非有限值：忽略，不结算
        XCTAssertFalse(policy.noteMainThread(busyShare: .nan, now: at(0)))
        XCTAssertFalse(policy.noteMainThread(busyShare: .infinity, now: at(0)))
        XCTAssertFalse(policy.isMainThreadLoaded)
        // 越界值钳制到 [0,1]：负值 → 0（开窗不结算）；>1 → 1（≥0.7 进入忙）
        XCTAssertFalse(policy.noteMainThread(busyShare: -3, now: at(300)))
        XCTAssertFalse(policy.isMainThreadLoaded)
        XCTAssertTrue(policy.noteMainThread(busyShare: 2.5, now: at(600)))
        XCTAssertTrue(policy.isMainThreadLoaded)
        // 乱序时间戳（早于窗口起点）：拒绝且不改状态
        XCTAssertFalse(policy.noteMainThread(busyShare: 0, now: at(100)))
        XCTAssertTrue(policy.isMainThreadLoaded)
        // nextLoaded 对 NaN 保持原状态
        XCTAssertTrue(StreamPacingPolicy.nextLoaded(current: true, busyShare: .nan))
        XCTAssertFalse(StreamPacingPolicy.nextLoaded(current: false, busyShare: .infinity))
        // 越界的 share 在 nextLoaded 也按钳制口径
        XCTAssertTrue(StreamPacingPolicy.nextLoaded(current: false, busyShare: 1.5))
        XCTAssertFalse(StreamPacingPolicy.nextLoaded(current: true, busyShare: -0.5))
    }

    // MARK: - 复位

    func testResetClearsTypingAndLoadState() {
        var policy = StreamPacingPolicy(prefersFlowing: true)
        policy.noteTyping(now: at(0))
        XCTAssertFalse(policy.noteMainThread(busyShare: 0.9, now: at(0)))
        XCTAssertTrue(policy.noteMainThread(busyShare: 0.9, now: at(300)))
        XCTAssertEqual(policy.mode(now: at(400), mainThreadBusy: false), .held)
        policy.reset()
        XCTAssertNil(policy.lastTypingAt)
        XCTAssertFalse(policy.isMainThreadLoaded)
        XCTAssertFalse(policy.prefersFlowing)
        XCTAssertEqual(policy.mode(now: at(400), mainThreadBusy: false), .normal)
        XCTAssertEqual(ms(policy.interval(now: at(400), mainThreadBusy: false)), 33)
        // 复位后重新开窗（首样本不结算），满 0.3s 后才结算
        XCTAssertFalse(policy.noteMainThread(busyShare: 0.9, now: at(450)))
        XCTAssertFalse(policy.isMainThreadLoaded)
        XCTAssertTrue(policy.noteMainThread(busyShare: 0.9, now: at(750)))
        XCTAssertTrue(policy.isMainThreadLoaded)
    }

    // MARK: - 全局门面与负载计注入

    @MainActor
    func testGlobalFacadeDefaultsTo33msAndReflectsTyping() {
        StreamPacing.reset()
        StreamPacing.mainThreadBusyProvider = { false }
        defer {
            StreamPacing.reset()
            StreamPacing.mainThreadBusyProvider = { false }
        }
        let start = ContinuousClock.now
        XCTAssertEqual(StreamPacing.mode(now: start), .normal)
        XCTAssertEqual(ms(StreamPacing.interval(now: start)), 33)
        StreamPacing.noteTyping(now: start)
        XCTAssertEqual(StreamPacing.mode(now: start.advanced(by: .milliseconds(500))), .held)
        XCTAssertEqual(ms(StreamPacing.interval(now: start.advanced(by: .milliseconds(500)))), 250)
        XCTAssertEqual(StreamPacing.mode(now: start.advanced(by: .milliseconds(1200))), .normal)
        // 外部 provider 报主线程忙 → 让路
        StreamPacing.mainThreadBusyProvider = { true }
        XCTAssertEqual(StreamPacing.mode(now: start.advanced(by: .milliseconds(5000))), .held)
        XCTAssertTrue(StreamPacing.isHolding(now: start.advanced(by: .milliseconds(5000))))
    }

    @MainActor
    func testMainThreadLoadMeterInjectionFeedsPacingWithoutRunLoop() {
        #if DEBUG
        let meter = MainThreadLoadMeter.shared
        defer {
            meter.resetForTesting()
            StreamPacing.reset()
            StreamPacing.mainThreadBusyProvider = { false }
        }
        StreamPacing.reset()
        meter.injectForTesting(busyShare: 0.85, isBusy: true)
        XCTAssertEqual(meter.busyShare, 0.85, accuracy: 0.0001)
        XCTAssertTrue(meter.isBusy)
        let start = ContinuousClock.now
        XCTAssertEqual(StreamPacing.mode(now: start), .held, "注入忙态后全局策略应让路")
        XCTAssertEqual(ms(StreamPacing.interval(now: start)), 250)
        meter.injectForTesting(busyShare: 0.2, isBusy: false)
        XCTAssertEqual(meter.busyShare, 0.2, accuracy: 0.0001)
        XCTAssertFalse(meter.isBusy)
        XCTAssertEqual(StreamPacing.mode(now: start), .normal)
        XCTAssertEqual(ms(StreamPacing.interval(now: start)), 33)
        meter.resetForTesting()
        XCTAssertEqual(meter.busyShare, 0)
        XCTAssertFalse(meter.isBusy)
        XCTAssertEqual(StreamPacing.mode(now: start), .normal)
        #endif
    }
}
