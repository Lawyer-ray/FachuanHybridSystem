import XCTest
@testable import FachuanKit

final class NetworkStatusTests: XCTestCase {
    private func make(
        path: NetworkPathStatus = .satisfied,
        lastFailureKind: TransportFailureKind? = nil,
        lastFailureAt: Date? = nil,
        lastSuccessAt: Date? = nil,
        cache: NetworkCacheState = .none,
        isStreaming: Bool = false,
        runStatus: RunStatus? = nil,
        stale: Bool = false,
        errorBanner: Bool = false,
        recovered: NetworkRecoveredContext? = nil
    ) -> NetworkStatusModel? {
        NetworkStatusModel.make(
            path: path,
            lastFailureKind: lastFailureKind,
            lastFailureAt: lastFailureAt,
            lastSuccessAt: lastSuccessAt,
            cacheState: cache,
            isStreaming: isStreaming,
            runStatus: runStatus,
            taskSyncStaleConnectivity: stale,
            hasErrorBanner: errorBanner,
            justRecovered: recovered
        )
    }

    func testClassifierSeparatesOfflineFromTimeoutAndCancellation() {
        XCTAssertEqual(TransportFailureClassifier.classify(URLError(.notConnectedToInternet), path: .satisfied), .offline)
        XCTAssertEqual(TransportFailureClassifier.classify(URLError(.timedOut), path: .satisfied), .serverNotResponding)
        XCTAssertEqual(TransportFailureClassifier.classify(URLError(.timedOut), path: .unsatisfied), .offline)
        XCTAssertEqual(TransportFailureClassifier.classify(URLError(.cannotFindHost), path: .satisfied), .hostNotFound)
        XCTAssertEqual(TransportFailureClassifier.classify(URLError(.networkConnectionLost), path: .satisfied), .connectionLost)
        XCTAssertNil(TransportFailureClassifier.classify(URLError(.cancelled), path: .satisfied))
    }

    func testMakePrioritiesAndFixedCopy() {
        // path 首帧前 unknown 不显示离线横幅
        XCTAssertNil(make(path: .unknown))
        // errorBanner 可见时让位
        XCTAssertNil(make(path: .unsatisfied, errorBanner: true))

        let offline = make(path: .unsatisfied, cache: .cachedHistory)
        XCTAssertEqual(offline?.kind, .offline)
        XCTAssertEqual(offline?.title, "当前离线")
        XCTAssertTrue(offline?.detail?.contains("不会自动重发消息") == true)

        let now = Date()
        let unreachable = make(path: .satisfied, lastFailureKind: .serverNotResponding,
                               lastFailureAt: now, lastSuccessAt: now.addingTimeInterval(-30))
        XCTAssertEqual(unreachable?.kind, .serverUnreachable)
        XCTAssertEqual(unreachable?.title, "服务器暂时无法连接")
        XCTAssertFalse(unreachable?.title.contains("离线") ?? true)

        // 成功晚于失败 → 横幅消失
        XCTAssertNil(make(path: .satisfied, lastFailureKind: .serverNotResponding,
                          lastFailureAt: now.addingTimeInterval(-30), lastSuccessAt: now))

        let cached = make(path: .satisfied, cache: .cachedSessions)
        XCTAssertEqual(cached?.kind, .cachedOnly)
        XCTAssertTrue(cached?.detail?.contains("不会自动重发消息") == true)

        let stale = make(path: .satisfied, stale: true)
        XCTAssertEqual(stale?.kind, .taskSyncStale)

        let recoveredPending = make(path: .satisfied, recovered: NetworkRecoveredContext(hadPendingWork: true))
        XCTAssertEqual(recoveredPending?.kind, .recovered)
        XCTAssertTrue(recoveredPending?.detail?.contains("未自动重发") == true)

        let recoveredClean = make(path: .satisfied, recovered: NetworkRecoveredContext(hadPendingWork: false))
        XCTAssertEqual(recoveredClean?.kind, .recovered)
        XCTAssertNil(recoveredClean?.detail)

        // 固定文案不含 URL / 账号等敏感片段
        let all = [offline, unreachable, cached, stale, recoveredPending, recoveredClean]
        for model in all.compactMap({ $0 }) {
            let text = [model.title, model.detail ?? "", model.accessibilityLabel].joined(separator: " ")
            XCTAssertFalse(text.contains("app.xlaw.top"))
            XCTAssertFalse(text.contains("account-secret"))
            XCTAssertFalse(text.contains("sess-secret"))
        }
    }

    @MainActor
    func testMonitorOptimisticInitialAndEpoch() {
        let monitor = NetworkMonitor()
        XCTAssertEqual(monitor.pathStatus, .unknown)
        XCTAssertTrue(monitor.interfaceOnline)
        XCTAssertFalse(monitor.debugForceOffline)
        monitor.debugForceOffline = true
        XCTAssertEqual(monitor.offlineEpoch, 1)
        XCTAssertFalse(monitor.interfaceOnline)
        monitor.debugForceOffline = false
        XCTAssertTrue(monitor.interfaceOnline)
        // 真实 path 仍是 unknown：不伪造 recovered 事件
        XCTAssertNil(monitor.lastRecoveredAt)
    }

    func testDismissalSuppressesOnlySameKindAndEpoch() {
        let now = Date()
        let offline = make(path: .unsatisfied, cache: .cachedHistory)
        let unreachable = make(path: .satisfied, lastFailureKind: .serverNotResponding,
                               lastFailureAt: now, lastSuccessAt: now.addingTimeInterval(-30))
        let stale = make(path: .satisfied, stale: true)
        let cached = make(path: .satisfied, cache: .cachedSessions)
        XCTAssertEqual(offline?.kind, .offline)
        XCTAssertEqual(unreachable?.kind, .serverUnreachable)
        XCTAssertEqual(stale?.kind, .taskSyncStale)
        XCTAssertEqual(cached?.kind, .cachedOnly)

        let offlineDismissed = NetworkStatusDismissal(kind: .offline, offlineEpoch: 1)
        // 同一轮离线：收起离线横幅；下一轮离线 epoch 变了要重新出现。
        XCTAssertTrue(offline?.isSuppressed(by: offlineDismissed, currentOfflineEpoch: 1) == true)
        XCTAssertFalse(offline?.isSuppressed(by: offlineDismissed, currentOfflineEpoch: 2) == true)
        // M2：同一 epoch 内不得连带隐藏恢复后的服务器不可达/任务未同步/只读缓存提示。
        XCTAssertFalse(unreachable?.isSuppressed(by: offlineDismissed, currentOfflineEpoch: 1) == true)
        XCTAssertFalse(stale?.isSuppressed(by: offlineDismissed, currentOfflineEpoch: 1) == true)
        XCTAssertFalse(cached?.isSuppressed(by: offlineDismissed, currentOfflineEpoch: 1) == true)
        // 其它类型的「知道了」只在同类同 epoch 生效。
        let unreachableDismissed = NetworkStatusDismissal(kind: .serverUnreachable, offlineEpoch: 1)
        XCTAssertTrue(unreachable?.isSuppressed(by: unreachableDismissed, currentOfflineEpoch: 1) == true)
        XCTAssertFalse(offline?.isSuppressed(by: unreachableDismissed, currentOfflineEpoch: 1) == true)
        XCTAssertFalse(unreachable?.isSuppressed(by: nil, currentOfflineEpoch: 1) == true)
    }
}
