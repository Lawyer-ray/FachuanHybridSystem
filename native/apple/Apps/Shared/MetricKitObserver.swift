import Foundation
#if os(iOS)
import MetricKit
#endif
import FachuanKit

/// 系统级性能与崩溃遥测订阅器（MetricKit）。
/// 仅提取聚合计数与脱敏摘要写入 `DiagnosticLogStore`，不采集用户文本或案件信息。
///
/// Xcode 16.4 / macOS 15.5 SDK 中 `MXMetricPayload` 在 macOS 上标记为不可用，
/// 因此只在 iOS 订阅 MetricKit；macOS 的 `installIfNeeded()` 仅记录安装事件。
final class MetricKitObserver: NSObject, @unchecked Sendable {
    static let shared = MetricKitObserver()
    private var installed = false
    private let lock = NSLock()

    func installIfNeeded() {
        lock.lock()
        defer { lock.unlock() }
        guard !installed else { return }
        installed = true
        #if os(iOS)
        MXMetricManager.shared.add(self)
        #endif
        FachuanLog.record(.metrickit_installed, level: .debug)
    }
}

#if os(iOS)
extension MetricKitObserver: MXMetricManagerSubscriber {
    func didReceive(_ payloads: [MXMetricPayload]) {
        for payload in payloads {
            var meta: [String: String] = [
                "includes_multi_builds": payload.includesMultipleApplicationVersions ? "true" : "false"
            ]
            if let mem = payload.memoryMetrics {
                let peakMB = Int(mem.peakMemoryUsage.converted(to: .megabytes).value.rounded())
                meta["peak_memory_mb"] = "\(peakMB)"
            }
            if let exits = payload.applicationExitMetrics {
                meta["fg_abnormal_exits"] = "\(exits.foregroundExitData.cumulativeAbnormalExitCount)"
                meta["bg_oom_exits"] = "\(exits.backgroundExitData.cumulativeMemoryResourceLimitExitCount)"
            }
            FachuanLog.record(.metrickit_metric_payload, level: .info, metadata: meta)
        }
    }

    func didReceive(_ payloads: [MXDiagnosticPayload]) {
        for payload in payloads {
            let crashes = payload.crashDiagnostics?.count ?? 0
            let hangs = payload.hangDiagnostics?.count ?? 0
            let diskWrites = payload.diskWriteExceptionDiagnostics?.count ?? 0
            let cpuExceptions = payload.cpuExceptionDiagnostics?.count ?? 0
            FachuanLog.record(.metrickit_diagnostic_payload, level: .warning, metadata: [
                "crashes": "\(crashes)",
                "hangs": "\(hangs)",
                "disk_write_exceptions": "\(diskWrites)",
                "cpu_exceptions": "\(cpuExceptions)"
            ])
        }
    }
}
#endif
