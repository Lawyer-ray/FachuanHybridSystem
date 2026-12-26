import Foundation
import XCTest
@testable import FachuanKit
@testable import FachuanKitUI

// MARK: - 测试替身

private final class MenuBarIdleTestClock: @unchecked Sendable {
    private let lock = NSLock()
    private var current: Date

    init(_ date: Date) { current = date }

    var now: Date {
        lock.lock()
        defer { lock.unlock() }
        return current
    }

    func set(_ date: Date) {
        lock.lock()
        current = date
        lock.unlock()
    }
}

/// 可手动放行的 `sleep` 替身：记录每次请求的睡眠时长，直到测试 `resumeNext()` 才返回，
/// 从而精确断言「只睡一次到点检查，不每秒轮询」。
private final class MenuBarIdleTestSleeper: @unchecked Sendable {
    private let lock = NSLock()
    private var continuations: [CheckedContinuation<Void, Error>] = []
    private var durations: [TimeInterval] = []

    var requestedDurations: [TimeInterval] {
        lock.lock()
        defer { lock.unlock() }
        return durations
    }

    func sleep(seconds: TimeInterval) async throws {
        try await withCheckedThrowingContinuation { (continuation: CheckedContinuation<Void, Error>) in
            lock.lock()
            durations.append(seconds)
            continuations.append(continuation)
            lock.unlock()
        }
    }

    func resumeNext() {
        lock.lock()
        guard !continuations.isEmpty else {
            lock.unlock()
            return
        }
        let continuation = continuations.removeFirst()
        lock.unlock()
        continuation.resume()
    }

    func cancelAll() {
        lock.lock()
        let pending = continuations
        continuations.removeAll()
        lock.unlock()
        for continuation in pending {
            continuation.resume(throwing: CancellationError())
        }
    }
}

@MainActor
private final class MenuBarIdleTestCounter {
    var wakes = 0
    var decisions: [Bool] = []
}

/// macOS 菜单栏 P1 性能/生命周期修复的纯逻辑单测：
/// 1) idle 计时单次睡眠（到点检查、活动重置、焦点复查、停止取消）；
/// 2) 剧场/预览层选择（showTheatre 时 workLayer 不进视图树）；
/// 3) 面板隐藏 `pauseForHidden` 停轮询、恢复 `resumeAfterVisible` 续跑。
@MainActor
final class MenuBarPerfR1Tests: XCTestCase {
    private let account = AccountNamespace(apiURL: URL(string: "https://h1.test/api/v1")!, userID: 1)

    private func waitUntil(
        _ label: String,
        timeout: TimeInterval = 3,
        _ condition: @MainActor () async -> Bool
    ) async throws {
        let end = Date().addingTimeInterval(timeout)
        while true {
            if await condition() { return }
            if Date() >= end {
                XCTFail("等待超时：\(label)")
                return
            }
            try await Task.sleep(for: .milliseconds(2))
        }
    }

    private func config(
        collectInterval: Duration = .milliseconds(10),
        detailInterval: Duration = .milliseconds(10),
        maxCollect: Int = 20,
        maxDetail: Int = 20
    ) -> MenuBarWorkbenchConfig {
        MenuBarWorkbenchConfig(
            courtSmsPageSize: 20,
            inboxPageSize: 40,
            inboxSyncDays: 3,
            financeLimit: 20,
            collectPollInterval: collectInterval,
            detailPollInterval: detailInterval,
            maxCollectPolls: maxCollect,
            maxDetailPolls: maxDetail,
            maxDetailErrors: 3,
            queueHintAfterPolls: 3
        )
    }

    private func courtDetail(_ id: Int, status: String) -> CourtSmsDetail {
        CourtSmsDetail(
            id: id,
            content: "样例案号-\(id)送达",
            receivedAt: "2026-12-24T10:00:00Z",
            status: status
        )
    }

    private func detailCallCount(_ api: MockMenuBarDomainAPI) async -> Int {
        await api.calls.filter {
            if case .fetchCourtSmsDetail = $0 { return true }
            return false
        }.count
    }

    private func collectCallCount(_ api: MockMenuBarDomainAPI) async -> Int {
        await api.calls.filter {
            if case .fetchCollectStatus = $0 { return true }
            return false
        }.count
    }

    // MARK: - MenuBarIdlePolicy / MenuBarIdleController

    func testRemainingSecondsClampsTimeoutAndElapsed() {
        let start = Date(timeIntervalSince1970: 1_000)
        XCTAssertEqual(
            MenuBarIdlePolicy.remainingSeconds(lastActivity: start, now: start.addingTimeInterval(3), timeoutSeconds: 15),
            12,
            accuracy: 0.001
        )
        XCTAssertEqual(
            MenuBarIdlePolicy.remainingSeconds(lastActivity: start, now: start.addingTimeInterval(100), timeoutSeconds: 15),
            0,
            accuracy: 0.001
        )
        // timeout 走 5...120 限幅：1 秒按 5 秒算，999 秒按 120 秒算。
        XCTAssertEqual(
            MenuBarIdlePolicy.remainingSeconds(lastActivity: start, now: start, timeoutSeconds: 1),
            5,
            accuracy: 0.001
        )
        XCTAssertEqual(
            MenuBarIdlePolicy.remainingSeconds(lastActivity: start, now: start, timeoutSeconds: 999),
            120,
            accuracy: 0.001
        )
    }

    func testIdleControllerSleepsFullTimeoutOnceWithoutPolling() async throws {
        let start = Date(timeIntervalSince1970: 1_000)
        let clock = MenuBarIdleTestClock(start)
        let sleeper = MenuBarIdleTestSleeper()
        let controller = MenuBarIdleController(
            now: { clock.now },
            sleep: { try await sleeper.sleep(seconds: $0) }
        )
        let counter = MenuBarIdleTestCounter()

        controller.arm(timeoutSeconds: 15) {
            counter.wakes += 1
            return false
        }

        try await waitUntil("首次单次 sleep 请求") { sleeper.requestedDurations.count == 1 }
        XCTAssertEqual(sleeper.requestedDurations.first ?? 0, 15, accuracy: 0.001)
        XCTAssertEqual(counter.wakes, 0)

        clock.set(start.addingTimeInterval(16))
        sleeper.resumeNext()
        try await waitUntil("到点进入剧场一次") { counter.wakes == 1 }
        try await waitUntil("进入后结束计时") { !controller.isArmed }
        try await Task.sleep(for: .milliseconds(30))
        XCTAssertEqual(counter.wakes, 1)
        XCTAssertEqual(sleeper.requestedDurations.count, 1, "到点后不得退回 1 秒轮询")
    }

    func testIdleControllerActivityResetsSleepByRemainingInterval() async throws {
        let start = Date(timeIntervalSince1970: 1_000)
        let clock = MenuBarIdleTestClock(start)
        let sleeper = MenuBarIdleTestSleeper()
        let controller = MenuBarIdleController(
            now: { clock.now },
            sleep: { try await sleeper.sleep(seconds: $0) }
        )
        let counter = MenuBarIdleTestCounter()

        controller.arm(timeoutSeconds: 15) {
            counter.wakes += 1
            return false
        }
        try await waitUntil("首次 sleep") { sleeper.requestedDurations.count == 1 }

        // 10 秒时有真实操作：活动后重新等待完整 15 秒（本次醒来时剩余 = 15）。
        clock.set(start.addingTimeInterval(10))
        controller.recordActivity(at: start.addingTimeInterval(10))
        sleeper.resumeNext()
        try await waitUntil("活动后重新请求 sleep") { sleeper.requestedDurations.count == 2 }
        XCTAssertEqual(sleeper.requestedDurations[1], 15, accuracy: 0.001)
        XCTAssertEqual(counter.wakes, 0)

        // 再过 15 秒才真正空闲到点。
        clock.set(start.addingTimeInterval(25))
        sleeper.resumeNext()
        try await waitUntil("空闲到点") { counter.wakes == 1 }
        try await waitUntil("结束后停表") { !controller.isArmed }
    }

    func testIdleControllerRechecksOnTextFocusThenStops() async throws {
        let start = Date(timeIntervalSince1970: 1_000)
        let clock = MenuBarIdleTestClock(start)
        let sleeper = MenuBarIdleTestSleeper()
        let controller = MenuBarIdleController(
            now: { clock.now },
            sleep: { try await sleeper.sleep(seconds: $0) }
        )
        let counter = MenuBarIdleTestCounter()
        counter.decisions = [true, false]

        controller.arm(timeoutSeconds: 15) {
            counter.wakes += 1
            return counter.decisions.isEmpty ? false : counter.decisions.removeFirst()
        }
        try await waitUntil("首次 sleep") { sleeper.requestedDurations.count == 1 }

        clock.set(start.addingTimeInterval(16))
        sleeper.resumeNext()
        try await waitUntil("焦点复查 sleep(1)") { sleeper.requestedDurations.count == 2 }
        XCTAssertEqual(counter.wakes, 1)
        XCTAssertEqual(sleeper.requestedDurations[1], 1, accuracy: 0.001)

        sleeper.resumeNext()
        try await waitUntil("第二次检查后可进入") { counter.wakes == 2 }
        try await waitUntil("结束后停表") { !controller.isArmed }
        XCTAssertEqual(sleeper.requestedDurations.count, 2)
    }

    func testIdleControllerStopCancelsPendingSleepAndPreventsWake() async throws {
        let clock = MenuBarIdleTestClock(Date(timeIntervalSince1970: 1_000))
        let sleeper = MenuBarIdleTestSleeper()
        let controller = MenuBarIdleController(
            now: { clock.now },
            sleep: { try await sleeper.sleep(seconds: $0) }
        )
        let counter = MenuBarIdleTestCounter()

        controller.arm(timeoutSeconds: 15) {
            counter.wakes += 1
            return false
        }
        try await waitUntil("首次 sleep") { sleeper.requestedDurations.count == 1 }
        controller.stop()
        XCTAssertFalse(controller.isArmed)

        sleeper.resumeNext()
        try await Task.sleep(for: .milliseconds(30))
        XCTAssertEqual(counter.wakes, 0)
        XCTAssertEqual(sleeper.requestedDurations.count, 1)
        sleeper.cancelAll()
    }

    // MARK: - 面板层选择（showTheatre 时 workLayer 不进视图树）

    func testPanelLayerStatePrioritisesTheatreOverWorkAndPreviewOverTheatre() {
        XCTAssertEqual(MenuBarLayerState(showTheatre: false, hasPreview: false).layer, .work)
        XCTAssertEqual(MenuBarLayerState(showTheatre: true, hasPreview: false).layer, .theatre)
        XCTAssertEqual(MenuBarLayerState(showTheatre: false, hasPreview: true).layer, .preview)
        // 预览层始终最高优先：即使 showTheatre 仍为 true，也只在预览分支里保留 workLayer。
        XCTAssertEqual(MenuBarLayerState(showTheatre: true, hasPreview: true).layer, .preview)
    }

    // MARK: - pauseForHidden / resumeAfterVisible

    func testPauseForHiddenStopsDetailPollingAndResumeContinues() async throws {
        let api = MockMenuBarDomainAPI()
        await api.setDetail(courtDetail(100, status: "pending"))
        let store = MenuBarWorkbenchStore(api: api, account: account, config: config())

        store.openCourtSmsDetail(100)
        try await waitUntil("详情轮询开始") { await detailCallCount(api) >= 1 }

        store.pauseForHidden()
        let callsAtPause = await detailCallCount(api)
        XCTAssertEqual(store.courtSmsFlow.phase, .processing)
        XCTAssertEqual(store.courtSmsFlow.smsId, 100)

        try await Task.sleep(for: .milliseconds(80))
        let callsWhileHidden = await detailCallCount(api)
        XCTAssertEqual(callsWhileHidden, callsAtPause, "隐藏期间不得继续 2s 详情轮询")

        store.resumeAfterVisible()
        try await waitUntil("恢复后继续详情轮询") { await detailCallCount(api) > callsAtPause }
        store.pauseForHidden()
    }

    func testPauseForHiddenStopsCollectPollingAndResumeContinues() async throws {
        let api = MockMenuBarDomainAPI()
        await api.setCollectedStatuses([CourtSmsCollectJobStatus(status: "queued", mode: "api")])
        let store = MenuBarWorkbenchStore(api: api, account: account, config: config())

        let started = await store.startCourtSmsCollect(content: "短信", digits: "1234")
        XCTAssertTrue(started)
        try await waitUntil("代收轮询开始") { await collectCallCount(api) >= 1 }

        store.pauseForHidden()
        let callsAtPause = await collectCallCount(api)
        XCTAssertEqual(store.courtSmsCollect.phase, .running)
        XCTAssertEqual(store.courtSmsCollect.jobId, "job-1")

        try await Task.sleep(for: .milliseconds(80))
        let callsWhileHidden = await collectCallCount(api)
        XCTAssertEqual(callsWhileHidden, callsAtPause, "隐藏期间不得继续 1.5s 代收轮询")

        store.resumeAfterVisible()
        try await waitUntil("恢复后继续代收轮询") { await collectCallCount(api) > callsAtPause }
        store.pauseForHidden()
    }

    func testHidingPanelDefersNewDetailAndCollectPollingUntilResume() async throws {
        let api = MockMenuBarDomainAPI()
        await api.setDetail(courtDetail(101, status: "pending"))
        await api.setCollectedStatuses([CourtSmsCollectJobStatus(status: "queued", mode: "api")])
        let store = MenuBarWorkbenchStore(api: api, account: account, config: config())

        store.pauseForHidden()
        store.openCourtSmsDetail(101)
        let started = await store.startCourtSmsCollect(content: "短信", digits: "1234")
        XCTAssertTrue(started)

        try await Task.sleep(for: .milliseconds(60))
        let detailCalls = await detailCallCount(api)
        let collectCalls = await collectCallCount(api)
        XCTAssertEqual(detailCalls, 0, "面板隐藏时不应启动新的详情轮询")
        XCTAssertEqual(collectCalls, 0, "面板隐藏时不应启动新的代收轮询")
        XCTAssertEqual(store.courtSmsFlow.phase, .processing)
        XCTAssertEqual(store.courtSmsFlow.smsId, 101)
        XCTAssertEqual(store.courtSmsCollect.phase, .running)
        XCTAssertEqual(store.courtSmsCollect.jobId, "job-1")

        store.resumeAfterVisible()
        try await waitUntil("恢复后详情与代收轮询都启动") {
            let detailCalls = await detailCallCount(api)
            let collectCalls = await collectCallCount(api)
            return detailCalls >= 1 && collectCalls >= 1
        }
        store.pauseForHidden()
    }
}
