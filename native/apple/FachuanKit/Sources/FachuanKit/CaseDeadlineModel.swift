// W26-12 期限预警条（只读）：后端 `ReminderOut` 最小子集 + 纯函数分桶/红色纪律。
// 口径：日差按 `Asia/Shanghai` 日历日计算（不信任设备本地时区），客户端不做任何期限规则推算。
import Foundation

/// `GET /api/v1/reminders/list?case_id=` 返回的 `ReminderOut` 最小只读子集。
/// 后端 snake_case 经 `FachuanJSON.decoder()`（`.convertFromSnakeCase`）解码；
/// `case` 字段与 Swift 关键字冲突，用显式 `CodingKeys` 映射为 `caseId`。
public struct ReminderWire: Codable, Equatable, Sendable {
    public var id: Int
    public var caseId: Int?
    public var reminderType: String
    public var reminderTypeLabel: String
    public var content: String
    /// 服务端 `Asia/Shanghai` 本地时间 ISO 字符串（可能带 `+08:00`、微秒或 `Z`）。
    public var dueAt: String
    public var isCompleted: Bool

    enum CodingKeys: String, CodingKey {
        case id
        case caseId = "case"
        case reminderType
        case reminderTypeLabel
        case content
        case dueAt
        case isCompleted
    }

    public init(
        id: Int,
        caseId: Int? = nil,
        reminderType: String,
        reminderTypeLabel: String,
        content: String,
        dueAt: String,
        isCompleted: Bool = false
    ) {
        self.id = id
        self.caseId = caseId
        self.reminderType = reminderType
        self.reminderTypeLabel = reminderTypeLabel
        self.content = content
        self.dueAt = dueAt
        self.isCompleted = isCompleted
    }
}

/// 期限分桶：已逾期 / 3 日内 / 7 日内 / 之后（对齐 LawLink `schedule-view.tsx:361-367` 的紧迫度阶梯）。
public enum CaseDeadlineBucket: String, CaseIterable, Sendable {
    case overdue
    case within3
    case within7
    case later

    public var title: String {
        switch self {
        case .overdue: return "已逾期"
        case .within3: return "3 日内"
        case .within7: return "7 日内"
        case .later: return "之后"
        }
    }
}

/// 风险色纪律：红色只属于「已逾期」与「3 日内法定期限」；开庭蓝、其余琥珀、7 日后中性。
public enum CaseDeadlineTone: String, Equatable, Sendable {
    case red
    case blue
    case amber
    case neutral
}

public struct CaseDeadline: Equatable, Identifiable, Sendable {
    public let id: Int
    public let content: String
    public let reminderType: String
    public let typeLabel: String
    public let dueAt: Date
    public let daysLeft: Int
    public let bucket: CaseDeadlineBucket
    public let tone: CaseDeadlineTone
    public let countdownText: String

    public init(
        id: Int,
        content: String,
        reminderType: String,
        typeLabel: String,
        dueAt: Date,
        daysLeft: Int,
        bucket: CaseDeadlineBucket,
        tone: CaseDeadlineTone,
        countdownText: String
    ) {
        self.id = id
        self.content = content
        self.reminderType = reminderType
        self.typeLabel = typeLabel
        self.dueAt = dueAt
        self.daysLeft = daysLeft
        self.bucket = bucket
        self.tone = tone
        self.countdownText = countdownText
    }
}

public enum CaseDeadlineBuilder {
    public static let shanghaiTimeZone = TimeZone(identifier: "Asia/Shanghai") ?? TimeZone(secondsFromGMT: 8 * 3600)!

    /// 法定期限/裁判期限类型：仅这些类型在 ≤3 天时用红色（其余类型 ≤7 天用琥珀）。
    public static let legalDeadlineTypes: Set<String> = [
        "evidence_deadline",
        "appeal_deadline",
        "statute_limitations",
        "asset_preservation_expires",
        "submission_deadline",
        "payment_deadline",
    ]

    public static func shanghaiCalendar() -> Calendar {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = shanghaiTimeZone
        return calendar
    }

    /// 解析 `due_at`：兼容带/不带小数秒的 ISO8601、`Z` 与 `+08:00` 偏移、以及无偏移的服务端本地时间。
    /// 解析失败返回 nil（调用方跳过该条，绝不显示推测日期）。
    public static func parseDueAt(_ raw: String, timeZone: TimeZone = shanghaiTimeZone) -> Date? {
        let value = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !value.isEmpty else { return nil }
        let iso = ISO8601DateFormatter()
        iso.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        if let date = iso.date(from: value) { return date }
        iso.formatOptions = [.withInternetDateTime]
        if let date = iso.date(from: value) { return date }
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.timeZone = timeZone
        for pattern in [
            "yyyy-MM-dd'T'HH:mm:ss.SSSSSSXXXXX",
            "yyyy-MM-dd'T'HH:mm:ss.SSSXXXXX",
            "yyyy-MM-dd'T'HH:mm:ssXXXXX",
            "yyyy-MM-dd'T'HH:mm:ss.SSSSSS",
            "yyyy-MM-dd'T'HH:mm:ss.SSS",
            "yyyy-MM-dd'T'HH:mm:ss",
        ] {
            formatter.dateFormat = pattern
            if let date = formatter.date(from: value) { return date }
        }
        return nil
    }

    /// 按同一日历的「日界」算相差天数：今天 = 0，昨天 = -1，明天 = 1。
    public static func calendarDaysLeft(
        from now: Date,
        to due: Date,
        calendar: Calendar = shanghaiCalendar()
    ) -> Int {
        let today = calendar.startOfDay(for: now)
        let dueDay = calendar.startOfDay(for: due)
        return calendar.dateComponents([.day], from: today, to: dueDay).day ?? 0
    }

    public static func bucket(daysLeft: Int) -> CaseDeadlineBucket {
        if daysLeft < 0 { return .overdue }
        if daysLeft <= 3 { return .within3 }
        if daysLeft <= 7 { return .within7 }
        return .later
    }

    public static func tone(reminderType: String, daysLeft: Int) -> CaseDeadlineTone {
        if daysLeft < 0 { return .red }
        if reminderType == "hearing" { return .blue }
        if legalDeadlineTypes.contains(reminderType), daysLeft <= 3 { return .red }
        if daysLeft <= 7 { return .amber }
        return .neutral
    }

    public static func countdownText(daysLeft: Int) -> String {
        if daysLeft < 0 { return "逾期 \(abs(daysLeft)) 天" }
        if daysLeft == 0 { return "今天到期" }
        return "剩 \(daysLeft) 天"
    }

    /// 纯函数：剔除已完成与无法解析日期的条目 → 同 id 去重 → 按 `dueAt` 升序（同刻按 id 稳定）→ 分桶/配色。
    public static func makeDeadlines(
        from wires: [ReminderWire],
        now: Date = Date(),
        calendar: Calendar = shanghaiCalendar()
    ) -> [CaseDeadline] {
        var seen = Set<Int>()
        return wires
            .compactMap { wire -> CaseDeadline? in
                guard !wire.isCompleted else { return nil }
                guard seen.insert(wire.id).inserted else { return nil }
                guard let due = parseDueAt(wire.dueAt, timeZone: calendar.timeZone) else { return nil }
                let days = calendarDaysLeft(from: now, to: due, calendar: calendar)
                let label = wire.reminderTypeLabel.trimmingCharacters(in: .whitespacesAndNewlines)
                return CaseDeadline(
                    id: wire.id,
                    content: wire.content,
                    reminderType: wire.reminderType,
                    typeLabel: label.isEmpty ? wire.reminderType : label,
                    dueAt: due,
                    daysLeft: days,
                    bucket: bucket(daysLeft: days),
                    tone: tone(reminderType: wire.reminderType, daysLeft: days),
                    countdownText: countdownText(daysLeft: days)
                )
            }
            .sorted { lhs, rhs in
                if lhs.dueAt != rhs.dueAt { return lhs.dueAt < rhs.dueAt }
                return lhs.id < rhs.id
            }
    }
}

/// 只读提醒 API：Phase 1 只调 `GET /reminders/list?case_id=`（案件直挂提醒）。
/// 后端 `case_id` 过滤只命中 `Reminder.case_id`（`reminder_service.py:76-77`），不含日志级/合同级期限；
/// UI 必须显式标注该口径，三源合流留给 Phase 2 后端聚合参数。
public protocol ReminderAPI: Sendable {
    func listCaseReminders(caseId: Int) async throws -> [ReminderWire]
}

public extension ReminderAPI {
    func listCaseReminders(caseId: Int) async throws -> [ReminderWire] { [] }
}

public struct LiveReminderAPI: ReminderAPI {
    private let client: APIClient

    public init(client: APIClient) { self.client = client }

    public init(baseURL: URL, tokenStore: any RequestCredentials, session: URLSession = .shared) {
        self.client = APIClient(baseURL: baseURL, tokenStore: tokenStore, session: session)
    }

    public func listCaseReminders(caseId: Int) async throws -> [ReminderWire] {
        guard caseId > 0 else { return [] }
        return try await client.get("reminders/list", query: ["case_id": String(caseId)])
    }
}
