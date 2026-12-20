import Foundation

/// 后台任务状态徽标。
public enum TaskBadge {
    public struct Badge: Equatable, Sendable {
        public var label: String
        public var tone: String

        public init(label: String, tone: String) {
            self.label = label
            self.tone = tone
        }
    }

    /// 任务状态 → 徽标；未知状态返回 nil。
    public static func badge(for state: String?) -> Badge? {
        switch state {
        case "queued": return Badge(label: "排队中", tone: "yellow")
        case "running": return Badge(label: "运行中", tone: "blue")
        case "succeeded": return Badge(label: "已完成", tone: "green")
        case "failed": return Badge(label: "失败", tone: "red")
        case "cancelled": return Badge(label: "已取消", tone: "neutral")
        default: return nil
        }
    }
}

/// 审批等待窗口：离线 7200s；紧急 900s；其余 300s。
public enum ApprovalWindow {
    public static func seconds(riskLevel: String?, offline: Bool) -> Int {
        if offline { return 7200 }
        if riskLevel == "critical" { return 900 }
        return 300
    }

    /// 离线待审批是否已超窗（`now - created > 7200`）；时间解析失败一律不判超时。
    public static func isExpiredOffline(createdAt: String?, now: Date = Date()) -> Bool {
        guard let createdAt, let created = parseDate(createdAt) else { return false }
        return now.timeIntervalSince(created) > 7200
    }

    private static func parseDate(_ raw: String) -> Date? {
        guard !raw.isEmpty else { return nil }
        let iso = ISO8601DateFormatter()
        iso.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        if let date = iso.date(from: raw) { return date }
        iso.formatOptions = [.withInternetDateTime]
        if let date = iso.date(from: raw) { return date }
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.timeZone = TimeZone(secondsFromGMT: 0)
        for format in ["yyyy-MM-dd'T'HH:mm:ss.SSSSSS", "yyyy-MM-dd'T'HH:mm:ss", "yyyy-MM-dd HH:mm:ss"] {
            formatter.dateFormat = format
            if let date = formatter.date(from: raw) { return date }
        }
        return nil
    }
}
