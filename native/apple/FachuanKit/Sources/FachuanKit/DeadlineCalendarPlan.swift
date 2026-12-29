import Foundation

// MAC-13：法定审限 → EventKit 系统日历/提醒事项的纯值同步计划。
// 不依赖 EventKit，可单测；`DeadlineCalendarSyncController` 把计划映射成 EKEvent / EKReminder。
// 幂等键写入 `EKCalendarItem.url`：`fachuan://case/<caseId>?fachuan-reminder=<key>`；
// key = `fachuan-reminder-<accountHashPrefix>-<reminder.id>`，重复同步只更新不重复创建。

public struct DeadlineCalendarAlarm: Equatable, Sendable {
    public enum Trigger: Equatable, Sendable {
        case relative(TimeInterval)
        case absolute(Date)
    }

    public let trigger: Trigger

    public init(trigger: Trigger) {
        self.trigger = trigger
    }

    public static func relative(_ offset: TimeInterval) -> DeadlineCalendarAlarm {
        DeadlineCalendarAlarm(trigger: .relative(offset))
    }

    public static func absolute(_ date: Date) -> DeadlineCalendarAlarm {
        DeadlineCalendarAlarm(trigger: .absolute(date))
    }

    public var relativeOffset: TimeInterval? {
        if case .relative(let offset) = trigger { return offset }
        return nil
    }

    public var absoluteDate: Date? {
        if case .absolute(let date) = trigger { return date }
        return nil
    }
}

/// 已存在于系统日历/提醒事项中的同步项（由控制器从 EKEvent / EKReminder 读取）。
public struct DeadlineCalendarExistingItem: Equatable, Sendable {
    public let identifier: String
    public let title: String
    public let startDate: Date
    public let endDate: Date
    public let notes: String
    public let alarms: [DeadlineCalendarAlarm]

    public init(
        identifier: String,
        title: String,
        startDate: Date,
        endDate: Date,
        notes: String,
        alarms: [DeadlineCalendarAlarm]
    ) {
        self.identifier = identifier
        self.title = title
        self.startDate = startDate
        self.endDate = endDate
        self.notes = notes
        self.alarms = alarms
    }
}

public struct DeadlineCalendarPlan: Equatable, Sendable {
    public static let calendarTitle = "法穿审限（只读同步）"
    public static let identifierPrefix = "fachuan-reminder-"
    /// 提前 7 天 / 提前 3 天（相对到期时刻的偏移秒数）。
    public static let leadTimeOffsets: [TimeInterval] = [7 * 86_400, 3 * 86_400]
    public static let dueDayAlarmHour = 9
    public static let dueDayAlarmMinute = 0
    public static let eventDuration: TimeInterval = 30 * 60
    public static let reminderQueryName = "fachuan-reminder"

    public struct Item: Equatable, Sendable, Identifiable {
        public let identifier: String
        public let reminderID: Int
        public let title: String
        public let notes: String
        public let dueAt: Date
        public let startDate: Date
        public let endDate: Date
        public let bucket: CaseDeadlineBucket
        public let isLegalDeadline: Bool
        public let alarms: [DeadlineCalendarAlarm]
        /// 三级强提醒里的相对偏移（法定期限 = [-7d, -3d]；非法律期限为空）。
        public let alarmOffsets: [TimeInterval]
        /// 到期日当天 09:00（Asia/Shanghai），作为第三条绝对提醒。
        public let dueDayNineAM: Date
        public let deepLinkURL: URL
        /// 写入 `EKCalendarItem.url`：深链 + 幂等键查询参数。
        public let itemURL: URL
        public let shouldCreate: Bool
        public let shouldUpdate: Bool
        public let hasChanged: Bool

        public var id: String { identifier }

        public var desiredState: DeadlineCalendarExistingItem {
            DeadlineCalendarExistingItem(
                identifier: identifier,
                title: title,
                startDate: startDate,
                endDate: endDate,
                notes: notes,
                alarms: alarms
            )
        }

        public func matches(_ existing: DeadlineCalendarExistingItem?) -> Bool {
            guard let existing else { return false }
            return existing == desiredState
        }
    }

    public let accountHashPrefix: String
    public let generatedAt: Date
    public let items: [Item]
    /// 同账号下已不在本次计划中的旧同步项（控制器负责删除）。
    public let identifiersToRemove: [String]

    public init(
        deadlines: [CaseDeadline],
        accountHashPrefix: String,
        caseId: Int? = nil,
        existing: [DeadlineCalendarExistingItem] = [],
        now: Date = Date(),
        calendar: Calendar = CaseDeadlineBuilder.shanghaiCalendar()
    ) {
        let prefix = accountHashPrefix.trimmingCharacters(in: .whitespacesAndNewlines)
        self.accountHashPrefix = prefix
        self.generatedAt = now

        var existingByIdentifier: [String: DeadlineCalendarExistingItem] = [:]
        for item in existing where existingByIdentifier[item.identifier] == nil {
            existingByIdentifier[item.identifier] = item
        }

        let deepLink = Self.deepLink(caseId: caseId)
        var seen = Set<Int>()
        var planned: [Item] = []
        var plannedIdentifiers = Set<String>()
        let sorted = deadlines.sorted { lhs, rhs in
            if lhs.dueAt != rhs.dueAt { return lhs.dueAt < rhs.dueAt }
            return lhs.id < rhs.id
        }
        for deadline in sorted {
            guard seen.insert(deadline.id).inserted else { continue }
            let identifier = Self.identifier(reminderID: deadline.id, accountHashPrefix: prefix)
            let isLegal = CaseDeadlineBuilder.legalDeadlineTypes.contains(deadline.reminderType)
            let dueNine = Self.alarmDate(on: deadline.dueAt, calendar: calendar)
            let alarms: [DeadlineCalendarAlarm]
            let offsets: [TimeInterval]
            if isLegal {
                alarms = [
                    .relative(-Self.leadTimeOffsets[0]),
                    .relative(-Self.leadTimeOffsets[1]),
                    .absolute(dueNine),
                ]
                offsets = [-Self.leadTimeOffsets[0], -Self.leadTimeOffsets[1]]
            } else {
                alarms = [.absolute(dueNine)]
                offsets = []
            }
            let start = deadline.dueAt
            let end = start.addingTimeInterval(Self.eventDuration)
            let title = Self.eventTitle(for: deadline)
            let notes = Self.eventNotes(for: deadline, deepLink: deepLink)
            let desired = DeadlineCalendarExistingItem(
                identifier: identifier,
                title: title,
                startDate: start,
                endDate: end,
                notes: notes,
                alarms: alarms
            )
            let previous = existingByIdentifier[identifier]
            let shouldCreate = previous == nil
            let hasChanged = previous != desired
            let shouldUpdate = !shouldCreate && hasChanged
            planned.append(Item(
                identifier: identifier,
                reminderID: deadline.id,
                title: title,
                notes: notes,
                dueAt: deadline.dueAt,
                startDate: start,
                endDate: end,
                bucket: deadline.bucket,
                isLegalDeadline: isLegal,
                alarms: alarms,
                alarmOffsets: offsets,
                dueDayNineAM: dueNine,
                deepLinkURL: deepLink,
                itemURL: Self.itemURL(baseURL: deepLink, identifier: identifier),
                shouldCreate: shouldCreate,
                shouldUpdate: shouldUpdate,
                hasChanged: hasChanged
            ))
            plannedIdentifiers.insert(identifier)
        }
        self.items = planned
        self.identifiersToRemove = existing
            .map(\.identifier)
            .filter { Self.isIdentifier($0, ownedBy: prefix) && !plannedIdentifiers.contains($0) }
            .sorted()
    }

    // MARK: - 幂等键 / 深链

    public static func identifier(reminderID: Int, accountHashPrefix: String) -> String {
        let prefix = accountHashPrefix.trimmingCharacters(in: .whitespacesAndNewlines)
        return "\(identifierPrefix)\(prefix)-\(reminderID)"
    }

    /// 账号命名空间即 SHA-256 摘要，取前 12 位作为不含 PII 的稳定前缀。
    public static func accountHashPrefix(for account: AccountNamespace) -> String {
        String(account.identifier.prefix(12))
    }

    public static func isIdentifier(_ identifier: String, ownedBy accountHashPrefix: String) -> Bool {
        let prefix = identifierPrefix
            + accountHashPrefix.trimmingCharacters(in: .whitespacesAndNewlines)
            + "-"
        guard identifier.hasPrefix(prefix) else { return false }
        let suffix = identifier.dropFirst(prefix.count)
        return !suffix.isEmpty && suffix.allSatisfy(\.isNumber)
    }

    /// 退登清理过滤：只挑出属于该账号前缀的同步项，绝不误删其它账号或用户自建日程。
    public static func identifiersToRemove(
        from existingIdentifiers: [String],
        accountHashPrefix: String
    ) -> [String] {
        existingIdentifiers.filter { isIdentifier($0, ownedBy: accountHashPrefix) }
    }

    public static func identifier(fromItemURL url: URL?) -> String? {
        guard let url,
              url.scheme?.lowercased() == "fachuan",
              let components = URLComponents(url: url, resolvingAgainstBaseURL: false),
              let value = components.queryItems?
                  .first(where: { $0.name == reminderQueryName })?.value,
              !value.isEmpty else { return nil }
        return value
    }

    /// 从 `EKCalendarItem.url` 解析所属案件 ID（`fachuan://case/<caseId>?...`），供单案增量同步隔离多案审限。
    public static func caseId(fromItemURL url: URL?) -> Int? {
        guard let url,
              url.scheme?.lowercased() == "fachuan",
              url.host?.lowercased() == "case" else { return nil }
        let raw = url.path.trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        guard let id = Int(raw), id > 0 else { return nil }
        return id
    }

    public static func deepLink(caseId: Int?) -> URL {
        if let caseId, caseId > 0, let url = URL(string: "fachuan://case/\(caseId)") {
            return url
        }
        return URL(string: "fachuan://task-center")!
    }

    public static func itemURL(baseURL: URL, identifier: String) -> URL {
        var components = URLComponents(url: baseURL, resolvingAgainstBaseURL: false)
        var query = components?.queryItems ?? []
        query.removeAll { $0.name == reminderQueryName }
        query.append(URLQueryItem(name: reminderQueryName, value: identifier))
        components?.queryItems = query
        return components?.url ?? baseURL
    }

    static func alarmDate(on dueAt: Date, calendar: Calendar) -> Date {
        calendar.date(
            bySettingHour: dueDayAlarmHour,
            minute: dueDayAlarmMinute,
            second: 0,
            of: dueAt
        ) ?? dueAt
    }

    private static func eventTitle(for deadline: CaseDeadline) -> String {
        let label = deadline.typeLabel.trimmingCharacters(in: .whitespacesAndNewlines)
        let content = deadline.content.trimmingCharacters(in: .whitespacesAndNewlines)
        if label.isEmpty { return content }
        if content.isEmpty { return label }
        return "\(label) · \(content)"
    }

    private static func eventNotes(for deadline: CaseDeadline, deepLink: URL) -> String {
        let countdown = deadline.countdownText
        return "由法穿从案件期限单向同步（\(countdown)）；只读，请在法穿中核对与修改。\n\(deepLink.absoluteString)"
    }
}
