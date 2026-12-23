import Foundation
import OSLog

/// 统一结构化日志与性能打点（`os.Logger` + `OSSignposter`）。
///
/// 隐私红线：本模块绝不记录 token、密码、消息正文、案名、当事方姓名或本地文件路径；
/// 仅记录事件代码、HTTP 状态码、耗时、数量与脱敏状态枚举。
public enum FachuanLogCategory: String, CaseIterable, Codable, Sendable {
    case auth
    case net
    case sse
    case store
    case cache
    case security
    case ui
    case push
    case ecosystem
}

public enum FachuanLogLevel: String, Codable, Sendable {
    case debug
    case info
    case notice
    case warning
    case error
}

/// 单次脱敏的统计结果（只计数量，不记被丢弃的键名/值）。
public struct DiagnosticSanitizeResult: Equatable, Sendable {
    public let metadata: [String: String]
    public let droppedKeys: Int
    public let redactedValues: Int
    public let shapeHits: Int

    public init(metadata: [String: String], droppedKeys: Int, redactedValues: Int, shapeHits: Int) {
        self.metadata = metadata
        self.droppedKeys = droppedKeys
        self.redactedValues = redactedValues
        self.shapeHits = shapeHits
    }
}

/// 诊断导出失败：编码后终扫仍发现敏感形态 → 不产出半脱敏文件（fail-closed）。
public enum DiagnosticExportError: Error, Equatable, Sendable {
    /// `residualHits` 只含规则名（如 `phone` / `local_path`），不含命中原文。
    case unsafeContent(residualHits: [String])
}

/// 脱敏三闸共用的纯函数：闸 1（入队 `sanitize`）与闸 3（导出终扫）。
public enum DiagnosticRedaction {
    public static let maxKeys = 8
    public static let maxValueLength = 64
    public static let maxMetadataBytes = 512
    public static let schemaVersion = 2
    public static let redactionPolicyVersion = 2

    /// 逐键顺序（确定性）：
    /// ① 键名必须是小写 ASCII 标识符，否则整条丢弃；
    /// ② 命中已知敏感键 → 保留键名、值 `[REDACTED]`；
    /// ③ 不在当前事件白名单 → 整条（键+值）丢弃，只计 `droppedKeys`，不记键名；
    /// ④ 在白名单 → 按值规则校验 + 形态兜底；不合法 `[REDACTED]`；
    /// ⑤ 结构上限：≤8 键、值 ≤64 字符、metadata 序列化 ≤512 字节。
    public static func sanitize(_ raw: [String: String], for event: DiagnosticEvent) -> DiagnosticSanitizeResult {
        let spec = event.spec
        var clean: [String: String] = [:]
        var droppedKeys = 0
        var redactedValues = 0
        var shapeHits = 0
        var totalBytes = 0

        for (key, value) in raw.sorted(by: { $0.key < $1.key }) {
            let lower = key.lowercased()
            guard DiagnosticSchema.isValidKeyName(lower) else {
                droppedKeys += 1
                continue
            }
            let entryBytes = lower.utf8.count + 2
            if clean.count >= maxKeys || totalBytes + entryBytes > maxMetadataBytes {
                droppedKeys += 1
                continue
            }
            if DiagnosticSchema.knownSensitiveKeys.contains(lower) {
                clean[lower] = "[REDACTED]"
                redactedValues += 1
                totalBytes += lower.utf8.count + "[REDACTED]".utf8.count
                continue
            }
            guard let rule = spec.keys[lower] else {
                droppedKeys += 1
                continue
            }
            let normalized = value
                .replacingOccurrences(of: "\r", with: " ")
                .replacingOccurrences(of: "\n", with: " ")
            let hasShape = DiagnosticShapeScanner.containsSensitiveShape(normalized)
            if hasShape { shapeHits += 1 }
            let accepted = rule.isValid(normalized)
                && normalized.utf8.count <= maxValueLength
                && !hasShape
            if accepted {
                clean[lower] = normalized
                totalBytes += lower.utf8.count + normalized.utf8.count
            } else {
                clean[lower] = "[REDACTED]"
                redactedValues += 1
                totalBytes += lower.utf8.count + "[REDACTED]".utf8.count
            }
        }
        return DiagnosticSanitizeResult(
            metadata: clean,
            droppedKeys: droppedKeys,
            redactedValues: redactedValues,
            shapeHits: shapeHits
        )
    }

    /// 闸 3：对最终 JSON 字符串跑硬形态终扫；命中即抛错，不产出半脱敏文件。
    /// 返回终扫命中数（成功恒为 0）；设为 `internal` 纯函数供单测直接喂脏串。
    static func verifyNoResidualSensitiveContent(_ json: String) throws -> Int {
        let hits = DiagnosticShapeScanner.matchedPatternNames(in: json)
        if !hits.isEmpty {
            throw DiagnosticExportError.unsafeContent(residualHits: hits)
        }
        return 0
    }
}

/// 内存中保留的脱敏诊断事件（用于 Settings「导出脱敏诊断包」排查线上问题）。
public struct DiagnosticLogEntry: Identifiable, Codable, Equatable, Sendable {
    public let id: UUID
    public let timestamp: Date
    public let category: FachuanLogCategory
    public let level: FachuanLogLevel
    public let event: DiagnosticEvent
    public let metadata: [String: String]

    /// 构造即走闸 1：`category` 由事件注册表推导，metadata 由注册表白名单消毒。
    init(
        id: UUID = UUID(),
        timestamp: Date = Date(),
        level: FachuanLogLevel,
        event: DiagnosticEvent,
        metadata: [String: String] = [:]
    ) {
        self.init(
            id: id,
            timestamp: timestamp,
            level: level,
            event: event,
            sanitizedMetadata: DiagnosticRedaction.sanitize(metadata, for: event).metadata
        )
    }

    /// 仅供同模块导出重校验使用：调用方必须已传入 `DiagnosticRedaction.sanitize` 的结果。
    init(
        id: UUID,
        timestamp: Date,
        level: FachuanLogLevel,
        event: DiagnosticEvent,
        sanitizedMetadata: [String: String]
    ) {
        self.id = id
        self.timestamp = timestamp
        self.category = event.spec.category
        self.level = level
        self.event = event
        self.metadata = sanitizedMetadata
    }
}

/// 进程内环形诊断缓冲（最多保留最近 500 条脱敏结构化事件）。
public final class DiagnosticLogStore: @unchecked Sendable {
    public static let shared = DiagnosticLogStore()

    private let lock = NSLock()
    private let capacity: Int
    private var entries: [DiagnosticLogEntry] = []
    private var ingestedDroppedUnknownKeys = 0
    private var ingestedRedactionHits = 0

    public init(capacity: Int = 500) {
        self.capacity = max(16, capacity)
    }

    /// 入队闸（record 路径）：原始 metadata 在此统一消毒，并累计 dropped/redacted 计数供导出 header 使用。
    @discardableResult
    func append(level: FachuanLogLevel, event: DiagnosticEvent, metadata: [String: String]) -> DiagnosticLogEntry {
        let result = DiagnosticRedaction.sanitize(metadata, for: event)
        let clean = DiagnosticLogEntry(
            id: UUID(),
            timestamp: Date(),
            level: level,
            event: event,
            sanitizedMetadata: result.metadata
        )
        lock.lock()
        defer { lock.unlock() }
        ingestedDroppedUnknownKeys += result.droppedKeys
        ingestedRedactionHits += result.redactedValues
        entries.append(clean)
        if entries.count > capacity {
            entries.removeFirst(entries.count - capacity)
        }
        return clean
    }

    /// 入队闸（直接 append 路径）：即使调用方绕过 `FachuanLog.record` 直接构造 entry，也按事件注册表重建消毒。
    func append(_ entry: DiagnosticLogEntry) {
        let result = DiagnosticRedaction.sanitize(entry.metadata, for: entry.event)
        let clean = DiagnosticLogEntry(
            id: entry.id,
            timestamp: entry.timestamp,
            level: entry.level,
            event: entry.event,
            sanitizedMetadata: result.metadata
        )
        lock.lock()
        defer { lock.unlock() }
        ingestedDroppedUnknownKeys += result.droppedKeys
        ingestedRedactionHits += result.redactedValues
        entries.append(clean)
        if entries.count > capacity {
            entries.removeFirst(entries.count - capacity)
        }
    }

    public func snapshot() -> [DiagnosticLogEntry] {
        lock.lock()
        defer { lock.unlock() }
        return entries
    }

    public func clear() {
        lock.lock()
        defer { lock.unlock() }
        entries.removeAll(keepingCapacity: false)
        ingestedDroppedUnknownKeys = 0
        ingestedRedactionHits = 0
    }

    private func snapshotWithStats() -> (entries: [DiagnosticLogEntry], droppedUnknownKeys: Int, redactionHits: Int) {
        lock.lock()
        defer { lock.unlock() }
        return (entries, ingestedDroppedUnknownKeys, ingestedRedactionHits)
    }

    /// 导出脱敏 JSON 诊断包（可直接发给研发排查，无业务正文与凭据）。
    ///
    /// 闸 2：快照逐条重跑 `DiagnosticRedaction.sanitize`（不信任内存中已存的 entry）。
    /// 闸 3：编码后对最终 JSON 字符串做硬形态终扫，残留即 `throw .unsafeContent`。
    public func exportJSON(appVersion: String = "1.0", platform: String = FachuanLog.platformName) throws -> Data {
        struct BundlePayload: Codable {
            let schemaVersion: Int
            let redactionPolicyVersion: Int
            let exportedAt: Date
            let appVersion: String
            let platform: String
            let entryCount: Int
            let droppedUnregisteredEvents: Int
            let droppedUnknownKeyCount: Int
            let redactionHitCount: Int
            let finalScanHits: Int
            let entries: [DiagnosticLogEntry]
        }
        let snapshot = snapshotWithStats()
        let items = snapshot.entries
        var droppedUnknownKeys = snapshot.droppedUnknownKeys
        var redactionHits = snapshot.redactionHits
        let resanitized: [DiagnosticLogEntry] = items.map { entry in
            let result = DiagnosticRedaction.sanitize(entry.metadata, for: entry.event)
            droppedUnknownKeys += result.droppedKeys
            redactionHits += result.redactedValues
            return DiagnosticLogEntry(
                id: entry.id,
                timestamp: entry.timestamp,
                level: entry.level,
                event: entry.event,
                sanitizedMetadata: result.metadata
            )
        }
        let payload = BundlePayload(
            schemaVersion: DiagnosticRedaction.schemaVersion,
            redactionPolicyVersion: DiagnosticRedaction.redactionPolicyVersion,
            exportedAt: Date(),
            appVersion: appVersion,
            platform: platform,
            entryCount: resanitized.count,
            // 事件为封闭枚举，未注册事件在类型层不可表达；字段保留给导出 schema 消费方。
            droppedUnregisteredEvents: 0,
            droppedUnknownKeyCount: droppedUnknownKeys,
            redactionHitCount: redactionHits,
            finalScanHits: 0,
            entries: resanitized
        )
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
        encoder.dateEncodingStrategy = .iso8601
        let data = try encoder.encode(payload)
        let text = String(decoding: data, as: UTF8.self)
        _ = try DiagnosticRedaction.verifyNoResidualSensitiveContent(text)
        return data
    }
}

/// 全局日志与 Instruments Signpost 门面。
public enum FachuanLog {
    public static let subsystem = "top.xlaw.fachuan"

    public static var platformName: String {
        #if os(macOS)
        return "macOS"
        #elseif os(iOS)
        return "iOS"
        #else
        return "Apple"
        #endif
    }

    private static let loggers: [FachuanLogCategory: Logger] = Dictionary(
        uniqueKeysWithValues: FachuanLogCategory.allCases.map {
            ($0, Logger(subsystem: subsystem, category: $0.rawValue))
        }
    )

    public static let signposter = OSSignposter(subsystem: subsystem, category: "performance")

    public static func record(
        _ event: DiagnosticEvent,
        level: FachuanLogLevel = .info,
        metadata: [String: String] = [:],
        store: DiagnosticLogStore = .shared
    ) {
        let entry = store.append(level: level, event: event, metadata: metadata)

        let category = event.spec.category
        let logger = loggers[category] ?? Logger(subsystem: subsystem, category: category.rawValue)
        let suffix = entry.metadata.isEmpty
            ? ""
            : " " + entry.metadata.keys.sorted().map { "\($0)=\(entry.metadata[$0] ?? "")" }.joined(separator: " ")
        let line = "\(entry.event.rawValue)\(suffix)"
        // 动态行不再 `.public` 落统一日志；排障统一走「导出脱敏诊断包」。
        switch level {
        case .debug:
            logger.debug("\(line, privacy: .private)")
        case .info:
            logger.info("\(line, privacy: .private)")
        case .notice:
            logger.notice("\(line, privacy: .private)")
        case .warning:
            logger.warning("\(line, privacy: .private)")
        case .error:
            logger.error("\(line, privacy: .private)")
        }
    }

    @available(*, deprecated, message: "使用 DiagnosticEvent 枚举重载；未注册事件会被整条丢弃")
    public static func record(
        _ category: FachuanLogCategory,
        level: FachuanLogLevel = .info,
        event: String,
        metadata: [String: String] = [:],
        store: DiagnosticLogStore = .shared
    ) {
        // 未注册事件整条丢弃：不入内存环、不入导出包（不记录原始事件串）。
        guard let registered = DiagnosticEvent(rawValue: event) else { return }
        record(registered, level: level, metadata: metadata, store: store)
    }

    public static func beginInterval(_ name: StaticString) -> OSSignpostIntervalState {
        let id = signposter.makeSignpostID()
        return signposter.beginInterval(name, id: id)
    }

    public static func endInterval(_ name: StaticString, _ state: OSSignpostIntervalState) {
        signposter.endInterval(name, state)
    }

    /// 以 `defer` 保证 begin/end 成对，供同步热路径与 `XCTOSSignpostMetric` 共用区间名。
    /// 不能跨 `await` / actor 边界持有 `OSSignpostIntervalState`。
    public static func withInterval<T>(_ name: StaticString, _ body: () throws -> T) rethrows -> T {
        let state = beginInterval(name)
        defer { endInterval(name, state) }
        return try body()
    }
}

/// 性能 signpost 区间名（与 `PerformanceBaselineTests` 里的 `XCTOSSignpostMetric(name:)` 保持一致）。
public enum PerfInterval {
    public static let sessionListBuild: StaticString = "session_list_build"
    public static let messageGroups: StaticString = "message_groups"
    public static let markdownParseFirst: StaticString = "markdown_parse_first"
    public static let appFirstFrame: StaticString = "app_first_frame"
}
