import Foundation
#if os(iOS) || os(macOS)
import MetricKit
#endif
import FachuanKit

/// MetricKit 纯技术遥测帧：仅保留白名单模块的 `imageUUID + offset`，不含任何运行时字符串。
struct MetricKitTelemetryFrame: Codable, Equatable, Sendable {
    let imageUUID: String
    let offset: Int
}

/// 零隐私 MetricKit 遥测载荷（MAC-36）：只含版本 / 系统 / 架构 / 卡顿时长 / 白名单模块偏移帧。
struct MetricKitTelemetryPayload: Codable, Equatable, Sendable {
    enum Kind: String, Codable, Sendable {
        case crash
        case hang
    }

    let kind: Kind
    let appVersion: String
    let buildNumber: String
    let osVersion: String
    let arch: String
    let hangDurationMs: Int?
    let frames: [MetricKitTelemetryFrame]
}

/// 纯函数脱敏器：把 MetricKit 运行时对象物理剥离为可序列化的白名单技术指标。
/// 异常 message、环境变量、文件路径与任何非白名单模块帧都不会进入输出。
enum MetricKitRedactor {
    static let allowedModuleNames: Set<String> = [
        "FachuanMac",
        "FachuanKit",
        "FachuanKitUI",
        // 主可执行文件的 CFBundleExecutable 为中文产品名，与模块名 FachuanMac 同属主程序镜像。
        "法穿SI Copilot",
    ]
    static let frameLimit = 64
    static let minHangDurationMs = 250
    static let maxHangDurationMs = 3_600_000
    static let maxHeaderFieldLength = 64

    private static let headerAllowedCharacters = CharacterSet(
        charactersIn: "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._-+() "
    )
    private static let hexCharacters = CharacterSet(charactersIn: "0123456789ABCDEF")

    /// 版本 / 系统 / 架构等头部字段只允许安全技术字符与长度；含敏感形态或非法字符一律回退 `unknown`。
    static func sanitizedHeaderField(_ raw: String, fallback: String = "unknown") -> String {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, trimmed.utf8.count <= maxHeaderFieldLength else { return fallback }
        guard trimmed.unicodeScalars.allSatisfy({ headerAllowedCharacters.contains($0) }) else { return fallback }
        guard !DiagnosticShapeScanner.containsSensitiveShape(trimmed) else { return fallback }
        return trimmed
    }

    /// 把 UUID 规范成 36 字符大写形式；非 32 位十六进制一律丢弃（绝不透传任意字符串）。
    static func normalizedImageUUID(_ raw: String) -> String? {
        let compact = raw
            .trimmingCharacters(in: .whitespacesAndNewlines)
            .replacingOccurrences(of: "-", with: "")
            .replacingOccurrences(of: "{", with: "")
            .replacingOccurrences(of: "}", with: "")
            .uppercased()
        guard compact.utf8.count == 32,
              compact.unicodeScalars.allSatisfy({ hexCharacters.contains($0) }) else {
            return nil
        }
        let chars = Array(compact)
        return [
            String(chars[0..<8]),
            String(chars[8..<12]),
            String(chars[12..<16]),
            String(chars[16..<20]),
            String(chars[20..<32]),
        ].joined(separator: "-")
    }

    /// 卡顿时长仅接受 `>= 250ms`；上限截断到 1 小时，防止异常数值撑爆上报。
    static func normalizedHangDurationMs(_ rawMilliseconds: Double) -> Int? {
        guard rawMilliseconds.isFinite, rawMilliseconds >= Double(minHangDurationMs) else { return nil }
        let clamped = min(rawMilliseconds.rounded(), Double(maxHangDurationMs))
        return Int(clamped)
    }

    /// 从 MetricKit `MXCallStackTree.jsonRepresentation()` 中仅提取白名单模块帧。
    /// 遍历顺序按 MetricKit 已知结构键固定，保证调用栈帧顺序稳定。
    static func frames(fromCallStackTreeJSON data: Data, limit: Int = 64) -> [MetricKitTelemetryFrame] {
        let cappedLimit = min(max(limit, 0), frameLimit)
        guard cappedLimit > 0,
              let root = try? JSONSerialization.jsonObject(with: data) else {
            return []
        }
        var frames: [MetricKitTelemetryFrame] = []
        var seen = Set<String>()
        collectFrames(
            from: root,
            depth: 0,
            limit: cappedLimit,
            frames: &frames,
            seen: &seen
        )
        return frames
    }

    static func payload(
        kind: MetricKitTelemetryPayload.Kind,
        appVersion: String,
        buildNumber: String,
        osVersion: String,
        arch: String,
        hangDurationMs: Int?,
        callStackTreeJSON: Data?
    ) -> MetricKitTelemetryPayload {
        let normalizedHang: Int?
        if kind == .hang, let hangDurationMs, hangDurationMs >= minHangDurationMs {
            normalizedHang = min(max(hangDurationMs, minHangDurationMs), maxHangDurationMs)
        } else {
            normalizedHang = nil
        }
        // 局部变量不能与同名静态方法 `frames(fromCallStackTreeJSON:)` 冲突（Swift 6.0 解析更严格），
        // 显式限定类型名并改用具名局部变量。
        let resolvedFrames = callStackTreeJSON.map { MetricKitRedactor.frames(fromCallStackTreeJSON: $0) } ?? []
        return MetricKitTelemetryPayload(
            kind: kind,
            appVersion: sanitizedHeaderField(appVersion),
            buildNumber: sanitizedHeaderField(buildNumber),
            osVersion: sanitizedHeaderField(osVersion),
            arch: sanitizedHeaderField(arch),
            hangDurationMs: normalizedHang,
            frames: resolvedFrames
        )
    }

    private static let structuralKeys = [
        "callStackTree",
        "callStackThreads",
        "callStackFrames",
        "callStackRootFrames",
        "subFrames",
    ]

    private static func collectFrames(
        from value: Any,
        depth: Int,
        limit: Int,
        frames: inout [MetricKitTelemetryFrame],
        seen: inout Set<String>
    ) {
        guard depth <= 32, frames.count < limit else { return }
        if let array = value as? [Any] {
            for element in array {
                collectFrames(from: element, depth: depth + 1, limit: limit, frames: &frames, seen: &seen)
                if frames.count >= limit { return }
            }
            return
        }
        guard let dictionary = value as? [String: Any] else { return }
        if let frame = frame(from: dictionary) {
            let key = "\(frame.imageUUID):\(frame.offset)"
            if seen.insert(key).inserted {
                frames.append(frame)
                if frames.count >= limit { return }
            }
        }
        var traversedKnownKey = false
        for key in structuralKeys {
            guard let child = dictionary[key], child is [String: Any] || child is [Any] else { continue }
            traversedKnownKey = true
            collectFrames(from: child, depth: depth + 1, limit: limit, frames: &frames, seen: &seen)
            if frames.count >= limit { return }
        }
        guard !traversedKnownKey else { return }
        for key in dictionary.keys.sorted() {
            guard let child = dictionary[key], child is [String: Any] || child is [Any] else { continue }
            collectFrames(from: child, depth: depth + 1, limit: limit, frames: &frames, seen: &seen)
            if frames.count >= limit { return }
        }
    }

    private static func frame(from dictionary: [String: Any]) -> MetricKitTelemetryFrame? {
        guard let module = dictionary["binaryName"] as? String,
              allowedModuleNames.contains(module),
              let rawUUID = dictionary["binaryUUID"] as? String,
              let uuid = normalizedImageUUID(rawUUID),
              let rawOffset = dictionary["offsetIntoBinaryTextSegment"] as? NSNumber else {
            return nil
        }
        let offsetValue = rawOffset.int64Value
        guard offsetValue >= 0, offsetValue <= 0x0F_FFFF_FFFF_FFFF else { return nil }
        return MetricKitTelemetryFrame(imageUUID: uuid, offset: Int(offsetValue))
    }
}

/// 系统级性能与崩溃遥测订阅器（MetricKit）。
/// 默认仅把聚合计数写入本机 `DiagnosticLogStore`；只有显式开启 opt-in（默认关闭）并注入上报通道时，
/// 才会上报 `MetricKitTelemetryPayload` 纯技术指标（不含案件 / 用户 / 路径 / 异常 message）。
///
/// Xcode 16.4 / macOS 15.5 SDK 中 `MXMetricPayload` 在 macOS 上标记为不可用，
/// 因此 metrics 聚合只在 iOS 订阅；macOS 订阅 `MXDiagnosticPayload`（崩溃 / 卡顿诊断）。
final class MetricKitObserver: NSObject, @unchecked Sendable {
    static let shared = MetricKitObserver()

    /// 设置页「数据与诊断」opt-in 开关的 UserDefaults key（默认 false，未开启时绝不外发）。
    static let telemetryUploadDefaultsKey = "fachuan.telemetryUploadEnabled"
    static let maxRecentPayloads = 20

    private let lock = NSLock()
    private var installed = false
    private let defaults: UserDefaults
    private var uploadHandler: (@Sendable (MetricKitTelemetryPayload) async -> Void)?
    private var recentPayloads: [MetricKitTelemetryPayload] = []

    override init() {
        self.defaults = .standard
        super.init()
    }

    init(defaults: UserDefaults) {
        self.defaults = defaults
        super.init()
    }

    /// 默认关闭的 opt-in 开关；主控 / 设置页通过该属性或 UserDefaults key 注入。
    var isTelemetryUploadEnabled: Bool {
        get { defaults.bool(forKey: Self.telemetryUploadDefaultsKey) }
        set { defaults.set(newValue, forKey: Self.telemetryUploadDefaultsKey) }
    }

    func setTelemetryUploadEnabled(_ enabled: Bool) {
        isTelemetryUploadEnabled = enabled
    }

    /// 主控注入的上报通道（零隐私遥测端点）；nil 时只保留本机诊断与内存快照。
    func setTelemetryUploadHandler(_ handler: (@Sendable (MetricKitTelemetryPayload) async -> Void)?) {
        lock.withLock { uploadHandler = handler }
    }

    /// 本机内存中保留的最近脱敏技术载荷（供设置页报文预览 / 测试，不落网）。
    func recentRedactedPayloads() -> [MetricKitTelemetryPayload] {
        lock.withLock { recentPayloads }
    }

    /// 透明可查的报文预览 JSON（仅纯技术指标）。
    func recentRedactedPayloadJSON() -> Data? {
        let payloads = recentRedactedPayloads()
        guard !payloads.isEmpty else { return nil }
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
        return try? encoder.encode(payloads)
    }

    func installIfNeeded() {
        lock.lock()
        defer { lock.unlock() }
        guard !installed else { return }
        installed = true
        #if os(iOS) || os(macOS)
        MXMetricManager.shared.add(self)
        #endif
        FachuanLog.record(.metrickit_installed, level: .debug)
    }

    private func recordDiagnosticPayload(
        kind: MetricKitTelemetryPayload.Kind,
        appVersion: String,
        buildNumber: String,
        osVersion: String,
        arch: String,
        hangDurationMs: Double?,
        callStackTreeJSON: Data?
    ) {
        let normalizedHang = hangDurationMs.flatMap(MetricKitRedactor.normalizedHangDurationMs)
        if kind == .hang, normalizedHang == nil { return }
        let payload = MetricKitRedactor.payload(
            kind: kind,
            appVersion: appVersion,
            buildNumber: buildNumber,
            osVersion: osVersion,
            arch: arch,
            hangDurationMs: normalizedHang,
            callStackTreeJSON: callStackTreeJSON
        )
        let uploadEnabled = defaults.bool(forKey: Self.telemetryUploadDefaultsKey)
        let handler: (@Sendable (MetricKitTelemetryPayload) async -> Void)? = lock.withLock {
            recentPayloads.append(payload)
            if recentPayloads.count > Self.maxRecentPayloads {
                recentPayloads.removeFirst(recentPayloads.count - Self.maxRecentPayloads)
            }
            return uploadEnabled ? uploadHandler : nil
        }
        if let handler {
            Task { await handler(payload) }
        }
    }
}

#if os(iOS) || os(macOS)
extension MetricKitObserver: MXMetricManagerSubscriber {
    #if os(iOS)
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
    #endif

    func didReceive(_ payloads: [MXDiagnosticPayload]) {
        for payload in payloads {
            let crashes = payload.crashDiagnostics ?? []
            let hangs = payload.hangDiagnostics ?? []
            let diskWrites = payload.diskWriteExceptionDiagnostics?.count ?? 0
            let cpuExceptions = payload.cpuExceptionDiagnostics?.count ?? 0
            FachuanLog.record(.metrickit_diagnostic_payload, level: .warning, metadata: [
                "crashes": "\(crashes.count)",
                "hangs": "\(hangs.count)",
                "disk_write_exceptions": "\(diskWrites)",
                "cpu_exceptions": "\(cpuExceptions)"
            ])
            for crash in crashes {
                let meta = crash.metaData
                recordDiagnosticPayload(
                    kind: .crash,
                    appVersion: crash.applicationVersion,
                    buildNumber: meta.applicationBuildVersion,
                    osVersion: meta.osVersion,
                    arch: meta.platformArchitecture,
                    hangDurationMs: nil,
                    callStackTreeJSON: crash.callStackTree.jsonRepresentation()
                )
            }
            for hang in hangs {
                let meta = hang.metaData
                let durationMs = hang.hangDuration.converted(to: .milliseconds).value
                guard MetricKitRedactor.normalizedHangDurationMs(durationMs) != nil else { continue }
                recordDiagnosticPayload(
                    kind: .hang,
                    appVersion: hang.applicationVersion,
                    buildNumber: meta.applicationBuildVersion,
                    osVersion: meta.osVersion,
                    arch: meta.platformArchitecture,
                    hangDurationMs: durationMs,
                    callStackTreeJSON: hang.callStackTree.jsonRepresentation()
                )
            }
        }
    }
}
#endif
