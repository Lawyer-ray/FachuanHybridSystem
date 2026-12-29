#if os(macOS)
import EventKit
import Foundation
import Observation
import FachuanKit

/// MAC-13：EventKit 系统日历 / 提醒事项受控单向同步。
///
/// - **默认关闭**：只有律师显式调用 `enableSync()` 并授予完整访问权限后才写入；
/// - 专属日历分区 `法穿审限（只读同步）`，幂等键写入 `EKCalendarItem.url`，重复同步只更新不新建；
/// - 法定期限（`CaseDeadlineBuilder.legalDeadlineTypes`）配置提前 7 天 + 提前 3 天 + 当天 09:00
///   三级强提醒（经 iCloud 推到 iPhone / Apple Watch）；
/// - 退登时 `removeSyncedItems(accountHashPrefix:)` 只撤回本账号的同步项。
@MainActor
@Observable
final class DeadlineCalendarSyncController {
    static let shared = DeadlineCalendarSyncController()

    private static let enabledDefaultsKey = "fachuan.deadlineCalendarSync.enabled"
    private static let accessDeniedMessage = "未获得日历/提醒事项访问权限"
    private static let syncFailureMessage = "日历同步失败，请稍后重试"

    /// 公开只读状态供设置页 / 预警条展示。
    private(set) var isEnabled: Bool
    private(set) var isSyncing = false
    private(set) var lastError: String?
    private(set) var lastSyncedAt: Date?
    private(set) var syncedCount = 0

    @ObservationIgnored private let store: EKEventStore
    @ObservationIgnored private let defaults: UserDefaults

    init(eventStore: EKEventStore = EKEventStore(), defaults: UserDefaults = .standard) {
        self.store = eventStore
        self.defaults = defaults
        self.isEnabled = defaults.bool(forKey: Self.enabledDefaultsKey)
    }

    // MARK: - 显式授权开关

    /// 请求 `requestFullAccessToEvents()` / `requestFullAccessToReminders()`；任一被拒即保持关闭。
    @discardableResult
    func enableSync() async -> Bool {
        guard !isSyncing else { return false }
        isSyncing = true
        lastError = nil
        defer { isSyncing = false }

        let storeBox = EventStoreBox(store)
        let eventsGranted = await Self.requestAccess(storeBox: storeBox, entity: .event)
        guard eventsGranted else {
            markAccessDenied()
            return false
        }
        let remindersGranted = await Self.requestAccess(storeBox: storeBox, entity: .reminder)
        guard remindersGranted else {
            markAccessDenied()
            return false
        }
        isEnabled = true
        defaults.set(true, forKey: Self.enabledDefaultsKey)
        return true
    }

    /// `EKEventStore` 非 Sendable，Swift 6.0 不允许把 `@MainActor` 持有的 `store` 直接送进
    /// nonisolated async 的 `requestFullAccessToEvents()`；改用 completion-handler API +
    /// continuation 做一次性交接（与下方 `syncedReminders` 同一模式）。
    private nonisolated static func requestAccess(storeBox: EventStoreBox, entity: EKEntityType) async -> Bool {
        nonisolated(unsafe) let eventStore = storeBox.store
        return await withCheckedContinuation { continuation in
            switch entity {
            case .event:
                eventStore.requestFullAccessToEvents { granted, error in
                    continuation.resume(returning: granted && error == nil)
                }
            case .reminder:
                eventStore.requestFullAccessToReminders { granted, error in
                    continuation.resume(returning: granted && error == nil)
                }
            @unknown default:
                continuation.resume(returning: false)
            }
        }
    }

    func disableSync() {
        isEnabled = false
        lastError = nil
        defaults.set(false, forKey: Self.enabledDefaultsKey)
    }

    private func markAccessDenied() {
        isEnabled = false
        lastError = Self.accessDeniedMessage
        defaults.set(false, forKey: Self.enabledDefaultsKey)
    }

    // MARK: - 单向同步

    /// 把当前法定期限集合幂等同步到专属日历与提醒事项列表。
    /// 未开启 / 无权限时直接返回，不触碰系统数据。
    func sync(deadlines: [CaseDeadline], accountHashPrefix: String, caseId: Int? = nil) async {
        guard isEnabled, !isSyncing else { return }
        guard Self.hasFullAccess() else {
            lastError = Self.accessDeniedMessage
            return
        }
        let prefix = accountHashPrefix.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !prefix.isEmpty else { return }

        isSyncing = true
        lastError = nil
        defer { isSyncing = false }

        let shanghai = CaseDeadlineBuilder.shanghaiCalendar()
        do {
            let eventCalendar = try ensureEventCalendar()
            let reminderCalendar = try ensureReminderCalendar()

            let existingEventStates = syncedEvents(in: eventCalendar).compactMap { event -> (EKEvent, DeadlineCalendarExistingItem)? in
                guard let identifier = DeadlineCalendarPlan.identifier(fromItemURL: event.url) else { return nil }
                return (event, Self.existingState(from: event, identifier: identifier))
            }
            let existingReminders = await syncedReminders(in: reminderCalendar)
            let existingReminderStates = existingReminders.compactMap { reminder -> (EKReminder, DeadlineCalendarExistingItem)? in
                guard let identifier = DeadlineCalendarPlan.identifier(fromItemURL: reminder.url) else { return nil }
                return (reminder, Self.existingState(from: reminder, identifier: identifier, calendar: shanghai))
            }

            let plan = DeadlineCalendarPlan(
                deadlines: deadlines,
                accountHashPrefix: prefix,
                caseId: caseId,
                existing: existingEventStates.map(\.1) + existingReminderStates.map(\.1),
                calendar: shanghai
            )
            let desiredIdentifiers = Set(plan.items.map(\.identifier))
            let eventStatesByID = Self.indexByID(existingEventStates.map { ($0.1.identifier, $0.1) })
            let eventsByID = Self.indexByID(existingEventStates.map { ($0.1.identifier, $0.0) })
            let reminderStatesByID = Self.indexByID(existingReminderStates.map { ($0.1.identifier, $0.1) })
            let remindersByID = Self.indexByID(existingReminderStates.map { ($0.1.identifier, $0.0) })

            for item in plan.items {
                if let event = eventsByID[item.identifier] {
                    if eventStatesByID[item.identifier] != item.desiredState {
                        configure(event, with: item, calendar: eventCalendar)
                        try store.save(event, span: .thisEvent, commit: true)
                    }
                } else {
                    let event = EKEvent(eventStore: store)
                    configure(event, with: item, calendar: eventCalendar)
                    try store.save(event, span: .thisEvent, commit: true)
                }

                if let reminder = remindersByID[item.identifier] {
                    if reminderStatesByID[item.identifier] != item.desiredState {
                        configure(reminder, with: item, calendar: reminderCalendar, shanghai: shanghai)
                        try store.save(reminder, commit: true)
                    }
                } else {
                    let reminder = EKReminder(eventStore: store)
                    configure(reminder, with: item, calendar: reminderCalendar, shanghai: shanghai)
                    try store.save(reminder, commit: true)
                }
            }

            // 按案件作用域隔离清理：同步案件 B 时绝不误删案件 A 已同步的审限；退登清理才走 removeSyncedItems 全清。
            let belongsToCurrentSyncScope: (URL?) -> Bool = { url in
                guard let caseId else { return true }
                return DeadlineCalendarPlan.caseId(fromItemURL: url) == caseId
            }

            for (event, state) in existingEventStates
            where DeadlineCalendarPlan.isIdentifier(state.identifier, ownedBy: prefix)
                && belongsToCurrentSyncScope(event.url)
                && !desiredIdentifiers.contains(state.identifier) {
                try? store.remove(event, span: .thisEvent, commit: true)
            }
            for (reminder, state) in existingReminderStates
            where DeadlineCalendarPlan.isIdentifier(state.identifier, ownedBy: prefix)
                && belongsToCurrentSyncScope(reminder.url)
                && !desiredIdentifiers.contains(state.identifier) {
                try? store.remove(reminder, commit: true)
            }

            lastSyncedAt = Date()
            syncedCount = plan.items.count
        } catch {
            lastError = Self.syncFailureMessage
        }
    }

    // MARK: - 退登撤回

    /// 只撤回 `accountHashPrefix` 前导幂等键的同步项；其它账号与用户自建日程绝不触碰。
    func removeSyncedItems(accountHashPrefix: String) async {
        let prefix = accountHashPrefix.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !prefix.isEmpty, Self.hasFullAccess() else { return }
        lastError = nil
        var removed = 0

        if let eventCalendar = existingEventCalendar() {
            for event in syncedEvents(in: eventCalendar) {
                guard let identifier = DeadlineCalendarPlan.identifier(fromItemURL: event.url),
                      DeadlineCalendarPlan.isIdentifier(identifier, ownedBy: prefix) else { continue }
                do {
                    try store.remove(event, span: .thisEvent, commit: true)
                    removed += 1
                } catch {
                    lastError = Self.syncFailureMessage
                }
            }
        }
        if let reminderCalendar = existingReminderCalendar() {
            for reminder in await syncedReminders(in: reminderCalendar) {
                guard let identifier = DeadlineCalendarPlan.identifier(fromItemURL: reminder.url),
                      DeadlineCalendarPlan.isIdentifier(identifier, ownedBy: prefix) else { continue }
                do {
                    try store.remove(reminder, commit: true)
                    removed += 1
                } catch {
                    lastError = Self.syncFailureMessage
                }
            }
        }
        if removed > 0 {
            syncedCount = 0
            lastSyncedAt = Date()
        }
    }

    // MARK: - 专属分区

    private func existingEventCalendar() -> EKCalendar? {
        store.calendars(for: .event).first {
            $0.title == DeadlineCalendarPlan.calendarTitle && $0.allowsContentModifications
        }
    }

    private func existingReminderCalendar() -> EKCalendar? {
        store.calendars(for: .reminder).first {
            $0.title == DeadlineCalendarPlan.calendarTitle && $0.allowsContentModifications
        }
    }

    private func ensureEventCalendar() throws -> EKCalendar {
        if let existing = existingEventCalendar() { return existing }
        let calendar = EKCalendar(for: .event, eventStore: store)
        calendar.title = DeadlineCalendarPlan.calendarTitle
        guard let source = store.defaultCalendarForNewEvents?.source
            ?? store.sources.first(where: { $0.sourceType == .local })
            ?? store.sources.first else {
            throw DeadlineCalendarSyncError.noCalendarSource
        }
        calendar.source = source
        try store.saveCalendar(calendar, commit: true)
        return calendar
    }

    private func ensureReminderCalendar() throws -> EKCalendar {
        if let existing = existingReminderCalendar() { return existing }
        let calendar = EKCalendar(for: .reminder, eventStore: store)
        calendar.title = DeadlineCalendarPlan.calendarTitle
        guard let source = store.defaultCalendarForNewReminders()?.source
            ?? store.sources.first(where: { $0.sourceType == .local })
            ?? store.sources.first else {
            throw DeadlineCalendarSyncError.noCalendarSource
        }
        calendar.source = source
        try store.saveCalendar(calendar, commit: true)
        return calendar
    }

    // MARK: - 读取 / 映射

    private func syncedEvents(in calendar: EKCalendar) -> [EKEvent] {
        let start = Date(timeIntervalSince1970: 0)
        let end = Date().addingTimeInterval(10 * 365.25 * 86_400)
        let predicate = store.predicateForEvents(withStart: start, end: end, calendars: [calendar])
        return store.events(matching: predicate)
    }

    private func syncedReminders(in calendar: EKCalendar) async -> [EKReminder] {
        let predicate = store.predicateForReminders(in: [calendar])
        // EKEventStore / NSPredicate / EKReminder 均非 Sendable，但 EventKit 查询与结果
        // 都只在触发它的同一个 MainActor 上下文中消费（回调仅通过 continuation 传递结果）。
        nonisolated(unsafe) let eventStore = store
        nonisolated(unsafe) let queryPredicate = predicate
        let boxed: ReminderFetchBox = await withCheckedContinuation { continuation in
            eventStore.fetchReminders(matching: queryPredicate) { reminders in
                continuation.resume(returning: ReminderFetchBox(reminders: reminders ?? []))
            }
        }
        return boxed.reminders
    }

    /// EventKit 的 `[EKReminder]` 非 Sendable；查询与结果都只由发起查询的 MainActor 消费，
    /// 用 `@unchecked Sendable` 盒显式承担跨越 continuation 的交接。
    private struct ReminderFetchBox: @unchecked Sendable {
        let reminders: [EKReminder]
    }

    /// `EKEventStore` 非 Sendable；只用于把 MainActor 持有的 store 一次性交给
    /// `nonisolated static` 的授权请求桥（Swift 6.0 的 sending 检查要求显式盒）。
    private struct EventStoreBox: @unchecked Sendable {
        let store: EKEventStore
        init(_ store: EKEventStore) { self.store = store }
    }

    private static func hasFullAccess() -> Bool {
        EKEventStore.authorizationStatus(for: .event) == .fullAccess
            && EKEventStore.authorizationStatus(for: .reminder) == .fullAccess
    }

    private static func indexByID<T>(_ pairs: [(String, T)]) -> [String: T] {
        var result: [String: T] = [:]
        for (key, value) in pairs where result[key] == nil {
            result[key] = value
        }
        return result
    }

    private static func existingState(from event: EKEvent, identifier: String) -> DeadlineCalendarExistingItem {
        let start = event.startDate ?? .distantPast
        return DeadlineCalendarExistingItem(
            identifier: identifier,
            title: event.title ?? "",
            startDate: start,
            endDate: event.endDate ?? start,
            notes: event.notes ?? "",
            alarms: event.alarms?.compactMap(alarmState) ?? []
        )
    }

    private static func existingState(
        from reminder: EKReminder,
        identifier: String,
        calendar: Calendar
    ) -> DeadlineCalendarExistingItem {
        let start = reminder.dueDateComponents.flatMap { calendar.date(from: $0) } ?? .distantPast
        return DeadlineCalendarExistingItem(
            identifier: identifier,
            title: reminder.title ?? "",
            startDate: start,
            endDate: start.addingTimeInterval(DeadlineCalendarPlan.eventDuration),
            notes: reminder.notes ?? "",
            alarms: reminder.alarms?.compactMap(alarmState) ?? []
        )
    }

    private static func alarmState(_ alarm: EKAlarm) -> DeadlineCalendarAlarm? {
        if let date = alarm.absoluteDate {
            return .absolute(date)
        }
        return .relative(alarm.relativeOffset)
    }

    private static func makeAlarm(_ alarm: DeadlineCalendarAlarm) -> EKAlarm {
        switch alarm.trigger {
        case .relative(let offset):
            return EKAlarm(relativeOffset: offset)
        case .absolute(let date):
            return EKAlarm(absoluteDate: date)
        }
    }

    private func configure(_ event: EKEvent, with item: DeadlineCalendarPlan.Item, calendar: EKCalendar) {
        let state = item.desiredState
        event.calendar = calendar
        event.title = state.title
        event.notes = state.notes
        event.startDate = state.startDate
        event.endDate = state.endDate
        event.url = item.itemURL
        event.alarms = state.alarms.map(Self.makeAlarm)
    }

    private func configure(
        _ reminder: EKReminder,
        with item: DeadlineCalendarPlan.Item,
        calendar: EKCalendar,
        shanghai: Calendar
    ) {
        let state = item.desiredState
        reminder.calendar = calendar
        reminder.title = state.title
        reminder.notes = state.notes
        reminder.dueDateComponents = Self.dueComponents(from: state.startDate, calendar: shanghai)
        reminder.url = item.itemURL
        reminder.alarms = state.alarms.map(Self.makeAlarm)
        reminder.priority = 1
    }

    private static func dueComponents(from date: Date, calendar: Calendar) -> DateComponents {
        var components = calendar.dateComponents([.year, .month, .day, .hour, .minute, .second], from: date)
        components.calendar = calendar
        components.timeZone = calendar.timeZone
        return components
    }
}

private enum DeadlineCalendarSyncError: Error {
    case noCalendarSource
}
#endif
