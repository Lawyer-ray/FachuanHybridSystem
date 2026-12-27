import Foundation
import Network
import Observation

/// App 级唯一网络监视器：设备接口状态与服务器可达性分开记录。
///
/// - `NWPathMonitor` 只回答“设备接口是否可用”，不回答“服务器是否可达”。
/// - `pathStatus` 初值 `.unknown`：首帧前乐观为在线，不因“还没答案”判离线。
/// - 服务器可达性由请求/SSE 失败分类（`TransportFailureKind`）独立记录。
@MainActor
@Observable
public final class NetworkMonitor {
    public private(set) var pathStatus: NetworkPathStatus = .unknown
    /// 每次进入离线（含 debug 强制离线）自增；横幅按 epoch 收起，恢复后自动重新出现。
    public private(set) var offlineEpoch = 0
    public private(set) var routeChangeCount = 0
    public private(set) var lastFailureKind: TransportFailureKind?
    /// 纯诊断时间戳：不参与 SwiftUI 观察，避免每 8s/30s 轮询成功都触发视图重算。
    @ObservationIgnored public private(set) var lastFailureAt: Date?
    @ObservationIgnored public private(set) var lastSuccessAt: Date?
    /// 最近一次 unsatisfied → satisfied 的时间；供恢复态短暂确认使用。
    public private(set) var lastRecoveredAt: Date?
    /// 预览/验收用：true 时强制按离线处理，不改真实路径。
    public var debugForceOffline = false {
        didSet {
            guard debugForceOffline != oldValue else { return }
            let before = oldValue ? NetworkPathStatus.unsatisfied : pathStatus
            let after = effectivePath
            noteTransition(from: before, to: after)
        }
    }

    /// 设备接口是否在线；首帧前（`.unknown`）乐观返回 true。
    public var interfaceOnline: Bool {
        pathStatus != .unsatisfied && !debugForceOffline
    }

    public var effectivePath: NetworkPathStatus {
        debugForceOffline ? .unsatisfied : pathStatus
    }

    @ObservationIgnored
    private let monitor = NWPathMonitor()
    @ObservationIgnored
    private var started = false

    public init() {}

    public func start() {
        guard !started else { return }
        started = true
        monitor.pathUpdateHandler = { [weak self] path in
            let next: NetworkPathStatus = path.status == .satisfied ? .satisfied : .unsatisfied
            Task { @MainActor [weak self] in
                self?.update(path: next)
            }
        }
        monitor.start(queue: DispatchQueue(label: "top.xlaw.network.monitor"))
    }

    public func stop() {
        guard started else { return }
        started = false
        monitor.cancel()
    }

    /// 任意 2xx 响应或 SSE 建连成功：清除失败标记。
    /// 等值守卫：健康态重复成功只刷新诊断时间（`@ObservationIgnored`），不触发观察失效。
    public func markSuccess(at date: Date = Date()) {
        lastSuccessAt = date
        if lastFailureKind != nil {
            lastFailureKind = nil
        }
        if lastFailureAt != nil {
            lastFailureAt = nil
        }
    }

    /// 上报传输失败；`cancelled` 不调用本方法。
    /// 同 kind 重复上报只刷新诊断时间（`@ObservationIgnored`），不触发观察失效。
    public func markFailure(_ kind: TransportFailureKind, at date: Date = Date()) {
        lastFailureAt = date
        guard lastFailureKind != kind else { return }
        lastFailureKind = kind
    }

    public func record(urlError: URLError, at date: Date = Date()) {
        guard let kind = TransportFailureClassifier.classify(urlError, path: effectivePath) else { return }
        markFailure(kind, at: date)
    }

    private func update(path next: NetworkPathStatus) {
        guard next != pathStatus else { return }
        let before = effectivePath
        pathStatus = next
        routeChangeCount += 1
        noteTransition(from: before, to: effectivePath)
    }

    private func noteTransition(from before: NetworkPathStatus, to after: NetworkPathStatus) {
        if after == .unsatisfied && before != .unsatisfied {
            offlineEpoch += 1
        } else if after == .satisfied && before == .unsatisfied {
            lastRecoveredAt = Date()
        }
    }

    deinit {
        monitor.cancel()
    }
}
