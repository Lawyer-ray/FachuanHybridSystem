#if os(macOS)
import FileProvider
import Foundation
import FachuanKit

/// 纯值 `FileProviderItemIdentifier` ↔ 系统 `NSFileProviderItemIdentifier` 的唯一映射出口。
extension FileProviderItemIdentifier {
    var systemIdentifier: NSFileProviderItemIdentifier {
        switch self {
        case .rootContainer:
            return .rootContainer
        default:
            return NSFileProviderItemIdentifier(rawValue)
        }
    }

    init?(systemIdentifier: NSFileProviderItemIdentifier) {
        if systemIdentifier == .rootContainer {
            self = .rootContainer
            return
        }
        guard systemIdentifier != .workingSet, systemIdentifier != .trashContainer else { return nil }
        self.init(rawValue: systemIdentifier.rawValue)
    }
}

/// 扩展内错误 → `NSFileProviderErrorDomain` / `NSCocoaErrorDomain` 的收敛出口。
enum FileProviderErrorFactory {
    static func makeError(_ code: NSFileProviderError.Code, description: String? = nil) -> NSError {
        var userInfo: [String: Any] = [:]
        if let description {
            userInfo[NSLocalizedDescriptionKey] = description
        }
        return NSError(domain: NSFileProviderErrorDomain, code: code.rawValue, userInfo: userInfo)
    }

    static func from(_ error: Error) -> NSError {
        if let apiError = error as? FileProviderAPIError {
            switch apiError {
            case .notAuthenticated:
                return makeError(.notAuthenticated, description: "登录状态已失效，请回到法穿重新登录")
            case .noSuchItem:
                return makeError(.noSuchItem)
            case .serverUnreachable:
                return makeError(.serverUnreachable)
            case .cancelled:
                return NSError(domain: NSURLErrorDomain, code: NSURLErrorCancelled)
            case .unsupported:
                return makeError(.cannotSynchronize, description: "暂不支持在访达中执行该操作")
            case .rejected, .invalidResponse, .tooLarge:
                return makeError(.cannotSynchronize)
            }
        }
        let nsError = error as NSError
        if nsError.domain == NSFileProviderErrorDomain {
            return nsError
        }
        return makeError(.cannotSynchronize)
    }
}

/// `contentVersion` 编解码（≤128 字节）：`fp1:<Last-Modified 秒级 epoch>:<ETag>`。
enum FileProviderContentVersion {
    private static let prefix = "fp1"
    private static let maxBytes = 128

    static func make(lastModified: String?, etag: String?) -> Data {
        make(epoch: FileProviderDateParser.httpDate(lastModified)?.timeIntervalSince1970, etag: etag)
    }

    static func make(epoch: Double?, etag: String? = nil) -> Data {
        let epochText = epoch.map { String(format: "%.0f", $0) } ?? "0"
        let raw = "\(prefix):\(epochText):\(sanitizeTag(etag))"
        return Data(truncateUTF8(raw, to: maxBytes).utf8)
    }

    static func baseMtime(from data: Data) -> Double? {
        guard let raw = String(data: data, encoding: .utf8) else { return nil }
        let parts = raw.split(separator: ":", maxSplits: 2, omittingEmptySubsequences: false)
        guard parts.count == 3, parts[0] == Substring(prefix),
              let epoch = Double(parts[1]), epoch > 0 else { return nil }
        return epoch
    }

    private static func sanitizeTag(_ raw: String?) -> String {
        guard let raw else { return "" }
        let filtered = raw.filter { character in
            character.isASCII && (character.isLetter || character.isNumber || character == "-" || character == "_")
        }
        return String(filtered.prefix(64))
    }

    private static func truncateUTF8(_ raw: String, to limit: Int) -> String {
        var value = raw
        while value.utf8.count > limit {
            value.removeLast()
        }
        return value
    }
}

/// 服务端时间口径解析：HTTP 日期（RFC-1123）与后端 `modified_at`（`Asia/Shanghai` 无时区 ISO）。
enum FileProviderDateParser {
    static func httpDate(_ raw: String?) -> Date? {
        guard let raw = raw?.trimmingCharacters(in: .whitespacesAndNewlines), !raw.isEmpty else { return nil }
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.calendar = Calendar(identifier: .gregorian)
        formatter.timeZone = TimeZone(secondsFromGMT: 0)
        formatter.dateFormat = "EEE, dd MMM yyyy HH:mm:ss zzz"
        return formatter.date(from: raw)
    }

    static func serverModifiedAt(_ raw: String?) -> Date? {
        guard let raw = raw?.trimmingCharacters(in: .whitespacesAndNewlines), !raw.isEmpty else { return nil }
        let isoFormatter = ISO8601DateFormatter()
        if let date = isoFormatter.date(from: raw) {
            return date
        }
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.calendar = Calendar(identifier: .gregorian)
        formatter.timeZone = CaseDeadlineBuilder.shanghaiTimeZone
        formatter.dateFormat = "yyyy-MM-dd'T'HH:mm:ss"
        return formatter.date(from: raw)
    }
}
#endif
