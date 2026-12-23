import Foundation

/// 客户端版本更新检查器（兼容 Sparkle Appcast JSON/XML 元数据模型与直发更新检查）。
public struct SemanticVersion: Comparable, Equatable, Sendable {
    public let major: Int
    public let minor: Int
    public let patch: Int

    public init?(parsing raw: String) {
        let cleaned = raw.trimmingCharacters(in: .whitespacesAndNewlines)
            .trimmingCharacters(in: CharacterSet(charactersIn: "vV"))
        let core = cleaned.split(separator: "-", maxSplits: 1).first.map(String.init) ?? cleaned
        let parts = core.split(separator: ".").compactMap { Int($0) }
        guard !parts.isEmpty, parts.count <= 3 else { return nil }
        self.major = parts[0]
        self.minor = parts.count > 1 ? parts[1] : 0
        self.patch = parts.count > 2 ? parts[2] : 0
    }

    public static func < (lhs: SemanticVersion, rhs: SemanticVersion) -> Bool {
        if lhs.major != rhs.major { return lhs.major < rhs.major }
        if lhs.minor != rhs.minor { return lhs.minor < rhs.minor }
        return lhs.patch < rhs.patch
    }
}

public struct AppReleaseInfo: Codable, Equatable, Sendable {
    public let version: String
    public let build: String?
    public let releaseNotes: String?
    public let downloadURL: URL?
    public let publishedAt: String?

    public init(
        version: String,
        build: String? = nil,
        releaseNotes: String? = nil,
        downloadURL: URL? = nil,
        publishedAt: String? = nil
    ) {
        self.version = version
        self.build = build
        self.releaseNotes = releaseNotes
        self.downloadURL = downloadURL
        self.publishedAt = publishedAt
    }
}

public enum AppUpdateCheckResult: Equatable, Sendable {
    case upToDate(current: String)
    case updateAvailable(current: String, release: AppReleaseInfo)
    case unavailable(reason: String)
}

public struct AppUpdateChecker: Sendable {
    public let feedURL: URL
    public let session: URLSession

    public init(feedURL: URL, session: URLSession = .shared) {
        self.feedURL = feedURL
        self.session = session
    }

    public func check(currentVersion: String) async -> AppUpdateCheckResult {
        var req = URLRequest(url: feedURL)
        req.timeoutInterval = 10
        req.setValue("application/json", forHTTPHeaderField: "Accept")
        do {
            let (data, response) = try await session.data(for: req)
            guard let http = response as? HTTPURLResponse, (200..<300).contains(http.statusCode) else {
                return .unavailable(reason: "暂未发布更新通道")
            }
            let release = try JSONDecoder().decode(AppReleaseInfo.self, from: data)
            return Self.evaluate(currentVersion: currentVersion, remote: release)
        } catch {
            return .unavailable(reason: "无法连接更新服务")
        }
    }

    public static func evaluate(currentVersion: String, remote: AppReleaseInfo) -> AppUpdateCheckResult {
        guard let current = SemanticVersion(parsing: currentVersion),
              let latest = SemanticVersion(parsing: remote.version) else {
            return .unavailable(reason: "版本号格式无法识别")
        }
        if latest > current {
            return .updateAvailable(current: currentVersion, release: remote)
        }
        return .upToDate(current: currentVersion)
    }
}

public extension AppUpdateCheckResult {
    /// 设置页一行文案（沿用旧 `AppModel.checkForUpdates` 的三态中文串）。
    var summaryText: String {
        switch self {
        case .upToDate(let current):
            return "已是最新版本（v\(current)）"
        case .updateAvailable(_, let release):
            return "发现新版本 v\(release.version)"
        case .unavailable(let reason):
            return reason
        }
    }

    /// 仅 `.unavailable` 时非 nil：设置页据此渲染红字错误 + 「重试」。
    var failureReason: String? {
        if case .unavailable(let reason) = self { return reason }
        return nil
    }
}
