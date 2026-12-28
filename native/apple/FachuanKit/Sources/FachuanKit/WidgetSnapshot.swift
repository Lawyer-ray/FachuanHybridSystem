import Foundation

// MAC-13：macOS 桌面小组件与主 App 共享的只读快照模型（App Group 容器 `WidgetSnapshot.json`）。
// 期限口径统一沿用 `CaseDeadlineBuilder`（Asia/Shanghai 日历日）；本文件不新增任何期限规则。
// 隐私硬门禁：隐私锁 / 退登时写入脱敏占位快照，快照中绝不留存案名与期限正文。

extension CaseDeadlineBucket: Codable {}
extension CaseDeadlineTone: Codable {}

/// 期限分桶计数（逾期 / 3 日内 / 7 日内 / 之后）。
public struct WidgetDeadlineCounts: Codable, Equatable, Sendable {
    public var overdue: Int
    public var within3: Int
    public var within7: Int
    public var later: Int

    public init(overdue: Int = 0, within3: Int = 0, within7: Int = 0, later: Int = 0) {
        self.overdue = max(0, overdue)
        self.within3 = max(0, within3)
        self.within7 = max(0, within7)
        self.later = max(0, later)
    }

    public var total: Int { overdue + within3 + within7 + later }
    public var urgent: Int { overdue + within3 }

    mutating func count(_ bucket: CaseDeadlineBucket) {
        switch bucket {
        case .overdue: overdue += 1
        case .within3: within3 += 1
        case .within7: within7 += 1
        case .later: later += 1
        }
    }
}

/// 菜单栏三合一收件待办计数（法院短信待配案 / 一张网+邮箱未读 / 待认领收款发票）。
public struct WidgetTriageCounts: Codable, Equatable, Sendable {
    public var courtSmsManual: Int
    public var inboxUnread: Int
    public var financePending: Int

    public init(courtSmsManual: Int = 0, inboxUnread: Int = 0, financePending: Int = 0) {
        self.courtSmsManual = max(0, courtSmsManual)
        self.inboxUnread = max(0, inboxUnread)
        self.financePending = max(0, financePending)
    }

    public init(_ counts: MenuBarWorkbenchCounts) {
        self.init(
            courtSmsManual: counts.courtSmsManual,
            inboxUnread: counts.inboxUnread,
            financePending: counts.financePending
        )
    }

    public var total: Int { courtSmsManual + inboxUnread + financePending }
    public static let zero = WidgetTriageCounts()
}

/// 小组件单条期限（只读投影，不含请求参数与内部元数据）。
public struct WidgetDeadlineItem: Codable, Equatable, Sendable, Identifiable {
    public let id: Int
    public let title: String
    public let typeLabel: String
    public let reminderType: String
    public let dueAt: Date
    public let daysLeft: Int
    public let bucket: CaseDeadlineBucket
    public let tone: CaseDeadlineTone
    public let isLegalDeadline: Bool

    public init(
        id: Int,
        title: String,
        typeLabel: String,
        reminderType: String,
        dueAt: Date,
        daysLeft: Int,
        bucket: CaseDeadlineBucket,
        tone: CaseDeadlineTone,
        isLegalDeadline: Bool
    ) {
        self.id = id
        self.title = title
        self.typeLabel = typeLabel
        self.reminderType = reminderType
        self.dueAt = dueAt
        self.daysLeft = daysLeft
        self.bucket = bucket
        self.tone = tone
        self.isLegalDeadline = isLegalDeadline
    }

    public init(deadline: CaseDeadline) {
        self.init(
            id: deadline.id,
            title: deadline.content,
            typeLabel: deadline.typeLabel,
            reminderType: deadline.reminderType,
            dueAt: deadline.dueAt,
            daysLeft: deadline.daysLeft,
            bucket: deadline.bucket,
            tone: deadline.tone,
            isLegalDeadline: CaseDeadlineBuilder.legalDeadlineTypes.contains(deadline.reminderType)
        )
    }

    public var countdownText: String {
        CaseDeadlineBuilder.countdownText(daysLeft: daysLeft)
    }

    /// 在新时间点按 Asia/Shanghai 日历日重算倒计时与分桶（timeline 未来条目用）。
    public func refreshed(
        at now: Date,
        calendar: Calendar = CaseDeadlineBuilder.shanghaiCalendar()
    ) -> WidgetDeadlineItem {
        let days = CaseDeadlineBuilder.calendarDaysLeft(from: now, to: dueAt, calendar: calendar)
        return WidgetDeadlineItem(
            id: id,
            title: title,
            typeLabel: typeLabel,
            reminderType: reminderType,
            dueAt: dueAt,
            daysLeft: days,
            bucket: CaseDeadlineBuilder.bucket(daysLeft: days),
            tone: CaseDeadlineBuilder.tone(reminderType: reminderType, daysLeft: days),
            isLegalDeadline: isLegalDeadline
        )
    }
}

/// 主 App 写入 App Group 共享容器的只读快照。
public struct WidgetSnapshot: Codable, Equatable, Sendable {
    public var isPrivacyShielded: Bool
    public var isSignedIn: Bool
    public var generatedAt: Date
    public var deadlineCounts: WidgetDeadlineCounts
    public var deadlines: [WidgetDeadlineItem]
    public var triage: WidgetTriageCounts

    public init(
        isPrivacyShielded: Bool,
        isSignedIn: Bool,
        generatedAt: Date,
        deadlineCounts: WidgetDeadlineCounts,
        deadlines: [WidgetDeadlineItem],
        triage: WidgetTriageCounts
    ) {
        self.isPrivacyShielded = isPrivacyShielded
        self.isSignedIn = isSignedIn
        self.generatedAt = generatedAt
        self.deadlineCounts = deadlineCounts
        self.deadlines = deadlines
        self.triage = triage
    }

    /// 从未完成/已排序的 `CaseDeadline` 列表生成快照；隐私锁下直接脱敏。
    public static func make(
        deadlines: [CaseDeadline],
        triage: MenuBarWorkbenchCounts = MenuBarWorkbenchCounts(),
        isPrivacyShielded: Bool = false,
        isSignedIn: Bool = true,
        now: Date = Date()
    ) -> WidgetSnapshot {
        guard isSignedIn else { return signedOut(at: now) }
        let sorted = deadlines.sorted { lhs, rhs in
            if lhs.dueAt != rhs.dueAt { return lhs.dueAt < rhs.dueAt }
            return lhs.id < rhs.id
        }
        var counts = WidgetDeadlineCounts()
        for deadline in sorted {
            counts.count(deadline.bucket)
        }
        let snapshot = WidgetSnapshot(
            isPrivacyShielded: isPrivacyShielded,
            isSignedIn: true,
            generatedAt: now,
            deadlineCounts: counts,
            deadlines: sorted.map(WidgetDeadlineItem.init(deadline:)),
            triage: WidgetTriageCounts(triage)
        )
        return isPrivacyShielded ? snapshot.redactedForPrivacyShield(at: now) : snapshot
    }

    /// 隐私锁占位：清除全部案名/期限正文，仅保留分桶计数与三合一计数。
    public func redactedForPrivacyShield(at now: Date = Date()) -> WidgetSnapshot {
        WidgetSnapshot(
            isPrivacyShielded: true,
            isSignedIn: isSignedIn,
            generatedAt: now,
            deadlineCounts: deadlineCounts,
            deadlines: [],
            triage: triage
        )
    }

    /// 退登占位：清空计数与期限，不残留上一账号任何信息。
    public static func signedOut(at now: Date = Date()) -> WidgetSnapshot {
        WidgetSnapshot(
            isPrivacyShielded: false,
            isSignedIn: false,
            generatedAt: now,
            deadlineCounts: WidgetDeadlineCounts(),
            deadlines: [],
            triage: .zero
        )
    }

    /// 仅对已解锁且有期限明细的快照按新时间点重算；占位快照原样返回。
    public func refreshed(
        at now: Date,
        calendar: Calendar = CaseDeadlineBuilder.shanghaiCalendar()
    ) -> WidgetSnapshot {
        guard isSignedIn, !isPrivacyShielded, !deadlines.isEmpty else { return self }
        let updated = deadlines
            .map { $0.refreshed(at: now, calendar: calendar) }
            .sorted { lhs, rhs in
                if lhs.dueAt != rhs.dueAt { return lhs.dueAt < rhs.dueAt }
                return lhs.id < rhs.id
            }
        var counts = WidgetDeadlineCounts()
        for item in updated {
            counts.count(item.bucket)
        }
        return WidgetSnapshot(
            isPrivacyShielded: false,
            isSignedIn: true,
            generatedAt: now,
            deadlineCounts: counts,
            deadlines: updated,
            triage: triage
        )
    }
}

/// App Group 容器中的 `WidgetSnapshot.json` 读写与失败关闭（fail-closed）解析。
public enum WidgetSnapshotStore {
    public static let filename = "WidgetSnapshot.json"
    public static let appGroupIdentifierInfoPlistKey = "FachuanAppGroupIdentifier"
    public static let privacyShieldMessage = "已开启隐私保护 · 点击解锁查看"

    /// macOS App Group 必须以 Team 前缀形态写入 Info.plist；缺失/空白/`group.*`/含路径分隔符一律 nil。
    public static func resolvedAppGroupIdentifier(infoPlistValue: String?) -> String? {
        guard let raw = infoPlistValue?.trimmingCharacters(in: .whitespacesAndNewlines),
              !raw.isEmpty,
              !raw.lowercased().hasPrefix("group."),
              !raw.contains("/") else { return nil }
        return raw
    }

    public static func isUsableContainer(_ url: URL, fileManager: FileManager = .default) -> Bool {
        var isDirectory: ObjCBool = false
        guard fileManager.fileExists(atPath: url.path, isDirectory: &isDirectory),
              isDirectory.boolValue else { return false }
        return fileManager.isReadableFile(atPath: url.path)
    }

    public static func containerURL(
        infoPlistValue: String?,
        fileManager: FileManager = .default
    ) -> URL? {
        guard let identifier = resolvedAppGroupIdentifier(infoPlistValue: infoPlistValue),
              let url = fileManager.containerURL(forSecurityApplicationGroupIdentifier: identifier),
              isUsableContainer(url, fileManager: fileManager) else { return nil }
        return url
    }

    public static func currentContainerURL() -> URL? {
        containerURL(
            infoPlistValue: Bundle.main.object(forInfoDictionaryKey: appGroupIdentifierInfoPlistKey) as? String
        )
    }

    public static func snapshotURL(in containerURL: URL) -> URL {
        containerURL.appending(path: filename, directoryHint: .notDirectory)
    }

    public static func encode(_ snapshot: WidgetSnapshot) throws -> Data {
        let encoder = JSONEncoder()
        encoder.dateEncodingStrategy = .iso8601
        encoder.outputFormatting = [.sortedKeys]
        return try encoder.encode(snapshot)
    }

    public static func decode(_ data: Data) throws -> WidgetSnapshot {
        let decoder = JSONDecoder()
        decoder.dateDecodingStrategy = .iso8601
        return try decoder.decode(WidgetSnapshot.self, from: data)
    }

    public static func load(from containerURL: URL? = currentContainerURL()) -> WidgetSnapshot? {
        guard let root = containerURL else { return nil }
        let url = snapshotURL(in: root)
        guard let data = try? Data(contentsOf: url), !data.isEmpty else { return nil }
        return try? decode(data)
    }

    public static func save(
        _ snapshot: WidgetSnapshot,
        to containerURL: URL? = currentContainerURL()
    ) throws {
        guard let root = containerURL,
              isUsableContainer(root),
              FileManager.default.isWritableFile(atPath: root.path) else {
            throw CocoaError(.fileNoSuchFile)
        }
        let url = snapshotURL(in: root)
        let data = try encode(snapshot)
        try data.write(to: url, options: [.atomic])
        try? FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: url.path)
        var mutable = url
        var values = URLResourceValues()
        values.isExcludedFromBackup = true
        try? mutable.setResourceValues(values)
    }

    /// 隐私锁：保留数量但抹掉案名；若尚无旧快照则写零计数占位。
    @discardableResult
    public static func writePrivacyShieldPlaceholder(
        now: Date = Date(),
        to containerURL: URL? = currentContainerURL()
    ) -> Bool {
        let existing = load(from: containerURL)
        let placeholder = existing?.redactedForPrivacyShield(at: now)
            ?? WidgetSnapshot(
                isPrivacyShielded: true,
                isSignedIn: true,
                generatedAt: now,
                deadlineCounts: WidgetDeadlineCounts(),
                deadlines: [],
                triage: .zero
            )
        return (try? save(placeholder, to: containerURL)) != nil
    }

    /// 退登：写全零占位，覆盖旧账号快照。
    @discardableResult
    public static func writeSignedOutPlaceholder(
        now: Date = Date(),
        to containerURL: URL? = currentContainerURL()
    ) -> Bool {
        (try? save(.signedOut(at: now), to: containerURL)) != nil
    }
}

/// 小组件 timeline 时刻计划：每 30 分钟刷新一次，并在关键期限时刻插入条目。
public enum WidgetTimelineSchedule {
    public static let refreshInterval: TimeInterval = 30 * 60
    public static let maxEntries = 14
    public static let keyDateHorizon: TimeInterval = 7 * 86_400

    public static func entryDates(
        for snapshot: WidgetSnapshot,
        now: Date = Date(),
        calendar: Calendar = CaseDeadlineBuilder.shanghaiCalendar()
    ) -> [Date] {
        var dates: [Date] = [now, now.addingTimeInterval(refreshInterval)]
        let horizon = now.addingTimeInterval(keyDateHorizon)
        for item in snapshot.deadlines where item.dueAt > now && item.dueAt <= horizon {
            dates.append(item.dueAt)
            let dayStart = calendar.startOfDay(for: item.dueAt)
            if dayStart > now, dayStart <= horizon {
                dates.append(dayStart)
            }
            if let nine = calendar.date(
                bySettingHour: DeadlineCalendarPlan.dueDayAlarmHour,
                minute: 0,
                second: 0,
                of: item.dueAt
            ), nine > now, nine <= horizon {
                dates.append(nine)
            }
        }
        return Array(Set(dates)).sorted().prefix(maxEntries).map { $0 }
    }
}
