import XCTest
@testable import FachuanKit

/// P0-3：停止↔发送按钮防误触守卫（耐心窗 + coyote 窗）纯值回归。
/// 时间全部注入固定 `Date`（时间戳 1000 起），不依赖真实时钟与墙钟。
final class StopSendGuardTests: XCTestCase {
    private let t0 = Date(timeIntervalSince1970: 1_000)

    func testConstantsMatchContract() {
        XCTAssertEqual(StopSendGuard.stopPatience, 10)
        XCTAssertEqual(StopSendGuard.stopGuard, 0.45)
        XCTAssertEqual(StopSendGuard.naturalEndGuard, 0.35)
    }

    func testBeginStopEntersStoppingAndSwallowsDuplicateTapsWithinPatience() {
        var guardState = StopSendGuard()
        XCTAssertFalse(guardState.isStopping(isGenerating: true, now: t0))

        XCTAssertTrue(guardState.beginStop(isStopping: false, now: t0))
        XCTAssertTrue(guardState.isStopping(isGenerating: true, now: t0))
        XCTAssertTrue(guardState.isStopping(isGenerating: true, now: t0.addingTimeInterval(9.9)))

        // 连点：返回 false，且不延长原耐心窗。
        XCTAssertFalse(guardState.beginStop(isStopping: true, now: t0.addingTimeInterval(5)))
        XCTAssertTrue(guardState.isStopping(isGenerating: true, now: t0.addingTimeInterval(9.9)))
        XCTAssertFalse(guardState.isStopping(isGenerating: true, now: t0.addingTimeInterval(10)))
    }

    func testPatienceExpiryRestoresStopAndRetapRearms() {
        var guardState = StopSendGuard()
        XCTAssertTrue(guardState.beginStop(isStopping: false, now: t0))
        let expired = t0.addingTimeInterval(StopSendGuard.stopPatience + 0.01)
        XCTAssertFalse(guardState.isStopping(isGenerating: true, now: expired))
        XCTAssertNil(guardState.remainingPatience(isGenerating: true, now: expired))

        // 耐心窗过后再次点击：作为 liveness 重新计时并允许再次向上层发起停止。
        XCTAssertTrue(guardState.beginStop(isStopping: true, now: expired))
        XCTAssertTrue(guardState.isStopping(isGenerating: true, now: expired.addingTimeInterval(1)))
    }

    func testSeedFromStoreStoppingDoesNotDuplicateStopRequest() {
        var guardState = StopSendGuard()
        // 外部入口（菜单等）已把 store 切到 .stopping：只补种计时起点，不重复触发 onStop。
        XCTAssertFalse(guardState.beginStop(isStopping: true, now: t0))
        XCTAssertTrue(guardState.isStopping(isGenerating: true, now: t0))
        XCTAssertEqual(guardState.remainingPatience(isGenerating: true, now: t0) ?? -1, StopSendGuard.stopPatience, accuracy: 0.001)
        XCTAssertFalse(guardState.isStopping(isGenerating: true, now: t0.addingTimeInterval(10)))
    }

    func testStopInitiatedEndUsesStopGuardWindow() {
        var guardState = StopSendGuard()
        XCTAssertTrue(guardState.beginStop(isStopping: false, now: t0))
        let ended = t0.addingTimeInterval(1.2)
        guardState.generationChanged(wasGenerating: true, isGenerating: false, now: ended)

        XCTAssertFalse(guardState.isStopping(isGenerating: false, now: ended))
        XCTAssertTrue(guardState.isTapGuarded(isGenerating: false, now: ended))
        XCTAssertEqual(guardState.remainingGuard(isGenerating: false, now: ended) ?? -1, 0.45, accuracy: 0.001)
        XCTAssertTrue(guardState.isTapGuarded(isGenerating: false, now: ended.addingTimeInterval(0.44)))
        XCTAssertFalse(guardState.isTapGuarded(isGenerating: false, now: ended.addingTimeInterval(0.45)))
        XCTAssertNil(guardState.remainingGuard(isGenerating: false, now: ended.addingTimeInterval(0.45)))
    }

    func testNaturalEndUsesShorterNaturalGuardWindow() {
        var guardState = StopSendGuard()
        let ended = t0.addingTimeInterval(3)
        guardState.generationChanged(wasGenerating: true, isGenerating: false, now: ended)

        XCTAssertTrue(guardState.isTapGuarded(isGenerating: false, now: ended))
        XCTAssertEqual(guardState.remainingGuard(isGenerating: false, now: ended) ?? -1, 0.35, accuracy: 0.001)
        XCTAssertTrue(guardState.isTapGuarded(isGenerating: false, now: ended.addingTimeInterval(0.34)))
        XCTAssertFalse(guardState.isTapGuarded(isGenerating: false, now: ended.addingTimeInterval(0.35)))
    }

    func testNoGuardWhileStillGeneratingAndNoWindowBeforeAnyEnd() {
        var guardState = StopSendGuard()
        XCTAssertFalse(guardState.isTapGuarded(isGenerating: false, now: t0))
        XCTAssertNil(guardState.remainingGuard(isGenerating: false, now: t0))
        XCTAssertTrue(guardState.beginStop(isStopping: false, now: t0))
        XCTAssertFalse(guardState.isTapGuarded(isGenerating: true, now: t0.addingTimeInterval(0.1)))
        XCTAssertNil(guardState.remainingGuard(isGenerating: true, now: t0.addingTimeInterval(0.1)))
    }

    func testNewGenerationClearsCoyoteWindowAndStaleStopRecord() {
        var guardState = StopSendGuard()
        XCTAssertTrue(guardState.beginStop(isStopping: false, now: t0))
        let ended = t0.addingTimeInterval(2)
        guardState.generationChanged(wasGenerating: true, isGenerating: false, now: ended)
        XCTAssertTrue(guardState.isTapGuarded(isGenerating: false, now: ended.addingTimeInterval(0.1)))

        guardState.generationChanged(wasGenerating: false, isGenerating: true, now: ended.addingTimeInterval(0.2))
        XCTAssertFalse(guardState.isTapGuarded(isGenerating: true, now: ended.addingTimeInterval(0.2)))
        XCTAssertFalse(guardState.isStopping(isGenerating: true, now: ended.addingTimeInterval(0.2)))
        XCTAssertNil(guardState.remainingGuard(isGenerating: false, now: ended.addingTimeInterval(0.2)))
    }

    func testGenerationEndWithoutActiveTransitionIsIgnored() {
        var guardState = StopSendGuard()
        guardState.generationChanged(wasGenerating: false, isGenerating: false, now: t0)
        XCTAssertFalse(guardState.isTapGuarded(isGenerating: false, now: t0))
    }

    func testResetClearsStoppingAndGuardWindows() {
        var guardState = StopSendGuard()
        XCTAssertTrue(guardState.beginStop(isStopping: false, now: t0))
        guardState.generationChanged(wasGenerating: true, isGenerating: false, now: t0.addingTimeInterval(1))
        XCTAssertTrue(guardState.isTapGuarded(isGenerating: false, now: t0.addingTimeInterval(1)))

        guardState.reset()
        XCTAssertFalse(guardState.isStopping(isGenerating: true, now: t0.addingTimeInterval(1)))
        XCTAssertFalse(guardState.isTapGuarded(isGenerating: false, now: t0.addingTimeInterval(1)))
        XCTAssertNil(guardState.remainingGuard(isGenerating: false, now: t0.addingTimeInterval(1)))
    }

    func testSeedAfterInactiveToActiveDoesNotClearStoppingRecord() {
        // 复现 ComposerStopGuardModel.sync 的顺序：外部入口（菜单停止）把 store 切到 .stopping，
        // 视图先从「不活跃」跳到「活跃」再补种停止计时；补种必须保留。
        var guardState = StopSendGuard()
        guardState.generationChanged(wasGenerating: false, isGenerating: true, now: t0)
        XCTAssertFalse(guardState.beginStop(isStopping: true, now: t0))
        XCTAssertTrue(guardState.isStopping(isGenerating: true, now: t0.addingTimeInterval(1)))
        XCTAssertEqual(guardState.remainingPatience(isGenerating: true, now: t0.addingTimeInterval(1)) ?? -1,
                       StopSendGuard.stopPatience - 1, accuracy: 0.001)
    }

    func testBoundaryAtExactWindowEndIsNotGuardedOrStopping() {
        var guardState = StopSendGuard()
        XCTAssertTrue(guardState.beginStop(isStopping: false, now: t0))
        XCTAssertFalse(guardState.isStopping(isGenerating: true, now: t0.addingTimeInterval(10)))
        guardState.generationChanged(wasGenerating: true, isGenerating: false, now: t0)
        XCTAssertFalse(guardState.isTapGuarded(isGenerating: false, now: t0.addingTimeInterval(0.45)))
    }
}
