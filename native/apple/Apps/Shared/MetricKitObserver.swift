import Foundation
import MetricKit
import FachuanKit

/// 系统级性能与崩溃遥测订阅器（MetricKit）。
/// 仅提取聚合计数与脱敏摘要写入 `DiagnosticLogStore`，不采集用户文本或案件信息。
final class MetricKitObserver: NSObject, MXMetricManagerSubscriber, @unchecked Sendable {
    static let shared = MetricKitObserver()
    private var installed = false
    private let lock = NSLock()

    func installIfNeeded() {
        lock.lock()
        defer { lock.unlock() }
        guard !installed else { return }
        installed = true
        MXMetricManager.shared.add(self)
        FachuanLog.record(.ecosystem, level: .debug, event: "metrickit_installed")
    }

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
            FachuanLog.record(.ecosystem, level: .info, event: "metrickit_metric_payload", metadata: meta)
        }
    }

    func didReceive(_ payloads: [MXDiagnosticPayload]) {
        for payload in payloads {
            let crashes = payload.crashDiagnostics?.count ?? 0
            let hangs = payload.hangDiagnostics?.count ?? 0
            let diskWrites = payload.diskWriteExceptionDiagnostics?.count ?? 0
            let cpuExceptions = payload.cpuExceptionDiagnostics?.count ?? 0
            FachuanLog.record(.ecosystem, level: .warning, event: "metrickit_diagnostic_payload", metadata: [
                "crashes": "\(crashes)",
                "hangs": "\(hangs)",
                "disk_write_exceptions": "\(diskWrites)",
                "cpu_exceptions": "\(cpuExceptions)"
            ])
        }
    }
}
