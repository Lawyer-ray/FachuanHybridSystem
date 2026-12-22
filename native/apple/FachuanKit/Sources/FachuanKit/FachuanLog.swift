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

/// 内存中保留的脱敏诊断事件（用于 Settings「导出脱敏诊断包」排查线上问题）。
public struct DiagnosticLogEntry: Identifiable, Codable, Equatable, Sendable {
    public let id: UUID
    public let timestamp: Date
    public let category: FachuanLogCategory
    public let level: FachuanLogLevel
    public let event: String
    public let metadata: [String: String]

    public init(
        id: UUID = UUID(),
        timestamp: Date = Date(),
        category: FachuanLogCategory,
        level: FachuanLogLevel,
        event: String,
        metadata: [String: String] = [:]
    ) {
        self.id = id
        self.timestamp = timestamp
        self.category = category
        self.level = level
        self.event = event
        self.metadata = Self.sanitize(metadata)
    }

    /// 强脱敏守卫：丢弃任何疑似敏感键，并将值截断至 120 字符、剥离 Bearer/JWT 形态。
    public static func sanitize(_ raw: [String: String]) -> [String: String] {
        let forbiddenKeys: Set<String> = [
            "token", "access", "refresh", "authorization", "password", "secret",
            "cookie", "body", "content", "message", "text", "path", "filepath",
            "filename", "name", "case_name", "title", "phone", "id_card", "cookie_header"
        ]
        var clean: [String: String] = [:]
        for (key, value) in raw {
            let lower = key.lowercased()
            if forbiddenKeys.contains(lower)
                || lower.contains("token")
                || lower.contains("secret")
                || lower.contains("password")
                || lower.contains("cookie")
                || lower.contains("content")
                || lower.contains("message")
            {
                clean[key] = "[REDACTED]"
                continue
            }
            var safeValue = value
                .replacingOccurrences(of: "\r", with: " ")
                .replacingOccurrences(of: "\n", with: " ")
            if safeValue.lowercased().contains("bearer ") || safeValue.hasPrefix("eyJ") {
                safeValue = "[REDACTED]"
            } else if safeValue.count > 120 {
                safeValue = String(safeValue.prefix(120)) + "…"
            }
            clean[key] = safeValue
        }
        return clean
    }
}

/// 进程内环形诊断缓冲（最多保留最近 500 条脱敏结构化事件）。
public final class DiagnosticLogStore: @unchecked Sendable {
    public static let shared = DiagnosticLogStore()

    private let lock = NSLock()
    private let capacity: Int
    private var entries: [DiagnosticLogEntry] = []

    public init(capacity: Int = 500) {
        self.capacity = max(16, capacity)
    }

    public func append(_ entry: DiagnosticLogEntry) {
        lock.lock()
        defer { lock.unlock() }
        entries.append(entry)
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
    }

    /// 导出脱敏 JSON 诊断包（可直接发给研发排查，无业务正文与凭据）。
    public func exportJSON(appVersion: String = "1.0", platform: String = FachuanLog.platformName) throws -> Data {
        struct BundlePayload: Codable {
            let exportedAt: Date
            let appVersion: String
            let platform: String
            let entryCount: Int
            let entries: [DiagnosticLogEntry]
        }
        let items = snapshot()
        let payload = BundlePayload(
            exportedAt: Date(),
            appVersion: appVersion,
            platform: platform,
            entryCount: items.count,
            entries: items
        )
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
        encoder.dateEncodingStrategy = .iso8601
        return try encoder.encode(payload)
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
        _ category: FachuanLogCategory,
        level: FachuanLogLevel = .info,
        event: String,
        metadata: [String: String] = [:],
        store: DiagnosticLogStore = .shared
    ) {
        let entry = DiagnosticLogEntry(category: category, level: level, event: event, metadata: metadata)
        store.append(entry)

        let logger = loggers[category] ?? Logger(subsystem: subsystem, category: category.rawValue)
        let suffix = entry.metadata.isEmpty
            ? ""
            : " " + entry.metadata.keys.sorted().map { "\($0)=\(entry.metadata[$0] ?? "")" }.joined(separator: " ")
        let line = "\(entry.event)\(suffix)"
        switch level {
        case .debug:
            logger.debug("\(line, privacy: .public)")
        case .info:
            logger.info("\(line, privacy: .public)")
        case .notice:
            logger.notice("\(line, privacy: .public)")
        case .warning:
            logger.warning("\(line, privacy: .public)")
        case .error:
            logger.error("\(line, privacy: .public)")
        }
    }

    public static func beginInterval(_ name: StaticString) -> OSSignpostIntervalState {
        let id = signposter.makeSignpostID()
        return signposter.beginInterval(name, id: id)
    }

    public static func endInterval(_ name: StaticString, _ state: OSSignpostIntervalState) {
        signposter.endInterval(name, state)
    }
}
