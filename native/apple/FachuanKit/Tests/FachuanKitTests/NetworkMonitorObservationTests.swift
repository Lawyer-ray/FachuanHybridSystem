import Foundation
import Observation
import XCTest
@testable import FachuanKit

/// QUALITY §10 Top5 #3：`NetworkMonitor.markSuccess` / `markFailure` 等值守卫。
///
/// 每 8s/30s 的 TaskMonitor 轮询都会对 2xx 成功调用 `markSuccess`；诊断时间戳
/// （`lastSuccessAt` / `lastFailureAt`）若仍是 `@Observable` 存储属性，每次轮询都会
/// 触发 `CopilotScreen` 整树重算。这里用 `withObservationTracking` 钉住：
/// - 健康态重复成功不触发观察失效；
/// - 同 kind 重复失败不触发观察失效；
/// - 从失败→成功、从无→失败、path 翻转仍必须触发观察失效。
@MainActor
final class NetworkMonitorObservationTests: XCTestCase {
    private final class ObservationFlag: @unchecked Sendable {
        private let lock = NSLock()
        private var marked = false

        func mark() {
            lock.lock()
            marked = true
            lock.unlock()
        }

        var isMarked: Bool {
            lock.lock()
            defer { lock.unlock() }
            return marked
        }
    }

    /// 模拟 `CopilotScreen` / `networkStatusModel` 读取的全部属性。
    private func trackAllProperties(of monitor: NetworkMonitor) -> ObservationFlag {
        let flag = ObservationFlag()
        withObservationTracking {
            _ = monitor.effectivePath
            _ = monitor.lastFailureKind
            _ = monitor.lastFailureAt
            _ = monitor.lastSuccessAt
            _ = monitor.offlineEpoch
            _ = monitor.routeChangeCount
            _ = monitor.lastRecoveredAt
        } onChange: {
            flag.mark()
        }
        return flag
    }

    func testRepeatedMarkSuccessInHealthyStateDoesNotInvalidateObservers() {
        let monitor = NetworkMonitor()
        let t0 = Date(timeIntervalSince1970: 1_800_000_000)

        // 首次成功：无失败可清，不应触发任何观察失效。
        let first = trackAllProperties(of: monitor)
        monitor.markSuccess(at: t0)
        XCTAssertFalse(first.isMarked, "健康态首次 markSuccess 不得触发观察失效")
        XCTAssertEqual(monitor.lastSuccessAt, t0)
        XCTAssertNil(monitor.lastFailureKind)
        XCTAssertNil(monitor.lastFailureAt)

        // 每 8s 轮询成功：时间戳可刷新，但属性观察不得失效。
        let steady = trackAllProperties(of: monitor)
        for second in 1...5 {
            monitor.markSuccess(at: t0.addingTimeInterval(Double(second) * 8))
        }
        XCTAssertFalse(steady.isMarked, "轮询重复 markSuccess 不得触发 SwiftUI 观察失效（等值守卫）")
        XCTAssertEqual(monitor.lastSuccessAt, t0.addingTimeInterval(40), "诊断时间戳仍需刷新")
    }

    func testFailureToSuccessTransitionInvalidatesExactlyOnce() {
        let monitor = NetworkMonitor()
        monitor.markFailure(.serverNotResponding, at: Date(timeIntervalSince1970: 1_800_000_000))

        let flag = trackAllProperties(of: monitor)
        monitor.markSuccess(at: Date(timeIntervalSince1970: 1_800_000_008))
        XCTAssertTrue(flag.isMarked, "失败→成功状态翻转必须触发观察失效")
        XCTAssertNil(monitor.lastFailureKind)
        XCTAssertNil(monitor.lastFailureAt)
        XCTAssertEqual(monitor.lastSuccessAt, Date(timeIntervalSince1970: 1_800_000_008))
    }

    func testRepeatedSameKindFailureDoesNotInvalidateObservers() {
        let monitor = NetworkMonitor()
        let t0 = Date(timeIntervalSince1970: 1_800_000_000)
        monitor.markFailure(.connectionLost, at: t0)

        let steady = trackAllProperties(of: monitor)
        monitor.markFailure(.connectionLost, at: t0.addingTimeInterval(30))
        monitor.markFailure(.connectionLost, at: t0.addingTimeInterval(60))
        XCTAssertFalse(steady.isMarked, "同 kind 重复失败只刷新诊断时间，不得触发观察失效")
        XCTAssertEqual(monitor.lastFailureAt, t0.addingTimeInterval(60))

        // kind 真正变化仍必须触发。
        let changedKind = trackAllProperties(of: monitor)
        monitor.markFailure(.hostNotFound, at: t0.addingTimeInterval(90))
        XCTAssertTrue(changedKind.isMarked)
        XCTAssertEqual(monitor.lastFailureKind, .hostNotFound)
    }

    func testFailureFromHealthyStateAndPathTransitionStillInvalidate() {
        let monitor = NetworkMonitor()
        let failure = trackAllProperties(of: monitor)
        monitor.markFailure(.offline, at: Date(timeIntervalSince1970: 1_800_000_000))
        XCTAssertTrue(failure.isMarked, "健康→失败必须触发观察失效")

        // 路径翻转：offlineEpoch 自增仍触发观察。
        let path = trackAllProperties(of: monitor)
        monitor.debugForceOffline = true
        XCTAssertTrue(path.isMarked, "path satisfied→unsatisfied 必须触发观察失效")
        XCTAssertEqual(monitor.offlineEpoch, 1)
    }

    func testRecordURLErrorEqualityGuardAndCancellationNoop() {
        let monitor = NetworkMonitor()
        let t0 = Date(timeIntervalSince1970: 1_800_000_000)
        monitor.record(urlError: URLError(.timedOut), at: t0)
        XCTAssertEqual(monitor.lastFailureKind, .serverNotResponding)

        let steady = trackAllProperties(of: monitor)
        monitor.record(urlError: URLError(.timedOut), at: t0.addingTimeInterval(30))
        XCTAssertFalse(steady.isMarked, "同类 URLError 重复上报同样走等值守卫")

        let cancelled = trackAllProperties(of: monitor)
        monitor.record(urlError: URLError(.cancelled), at: t0.addingTimeInterval(60))
        XCTAssertFalse(cancelled.isMarked, "cancelled 不产生失败状态")
        XCTAssertEqual(monitor.lastFailureKind, .serverNotResponding)
    }
}
