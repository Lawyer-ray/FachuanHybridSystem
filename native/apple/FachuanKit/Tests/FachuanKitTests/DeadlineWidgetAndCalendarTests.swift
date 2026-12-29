import XCTest
@testable import FachuanKit

/// MAC-13：macOS 桌面审限 Widget 快照、EventKit 日历同步纯值计划与源码守卫。
final class DeadlineWidgetAndCalendarTests: XCTestCase {
    private let calendar = CaseDeadlineBuilder.shanghaiCalendar()

    private func date(_ iso: String) -> Date {
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime]
        return formatter.date(from: iso)!
    }

    private func wire(
        id: Int,
        type: String,
        label: String,
        content: String,
        due: String
    ) -> ReminderWire {
        ReminderWire(
            id: id,
            caseId: 42,
            reminderType: type,
            reminderTypeLabel: label,
            content: content,
            dueAt: due,
            isCompleted: false
        )
    }

    /// `.../native/apple/FachuanKit/Tests/FachuanKitTests/...` → `.../native/apple`
    private static let appleRoot: URL = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent() // FachuanKitTests
        .deletingLastPathComponent() // Tests
        .deletingLastPathComponent() // FachuanKit
        .deletingLastPathComponent() // apple

    private func source(_ relativePath: String) throws -> String {
        try String(contentsOf: Self.appleRoot.appendingPathComponent(relativePath), encoding: .utf8)
    }

    // MARK: - WidgetSnapshot Codable / 分桶 / 脱敏

    func testWidgetSnapshotCodableRoundTripAndBucketCounts() throws {
        let now = date("2026-12-23T10:00:00+08:00")
        let deadlines = CaseDeadlineBuilder.makeDeadlines(from: [
            wire(id: 1, type: "appeal_deadline", label: "上诉期", content: "示例甲公司上诉期材料", due: "2026-12-21T09:00:00+08:00"),
            wire(id: 2, type: "evidence_deadline", label: "举证期限", content: "示例乙公司举证", due: "2026-12-26T09:00:00+08:00"),
            wire(id: 3, type: "hearing", label: "开庭", content: "示例丙公司开庭", due: "2026-12-30T09:00:00+08:00"),
            wire(id: 4, type: "other", label: "其他", content: "示例丁公司事项", due: "2026-12-31T09:00:00+08:00"),
        ], now: now, calendar: calendar)
        XCTAssertEqual(deadlines.count, 4)

        let snapshot = WidgetSnapshot.make(
            deadlines: deadlines,
            triage: MenuBarWorkbenchCounts(courtSmsManual: 2, inboxUnread: 5, financePending: 3),
            now: now
        )
        XCTAssertEqual(snapshot.deadlineCounts, WidgetDeadlineCounts(overdue: 1, within3: 1, within7: 1, later: 1))
        XCTAssertEqual(snapshot.deadlineCounts.total, 4)
        XCTAssertEqual(snapshot.deadlineCounts.urgent, 2)
        XCTAssertEqual(snapshot.deadlines.map(\.bucket), [.overdue, .within3, .within7, .later])
        XCTAssertEqual(snapshot.triage, WidgetTriageCounts(courtSmsManual: 2, inboxUnread: 5, financePending: 3))
        XCTAssertFalse(snapshot.isPrivacyShielded)
        XCTAssertTrue(snapshot.isSignedIn)

        let data = try WidgetSnapshotStore.encode(snapshot)
        let decoded = try WidgetSnapshotStore.decode(data)
        XCTAssertEqual(decoded, snapshot, "Codable 往返必须保留分桶、triage 与时间戳")
        let json = try XCTUnwrap(String(data: data, encoding: .utf8))
        XCTAssertTrue(json.contains("\"overdue\":1"))
        XCTAssertTrue(json.contains("\"courtSmsManual\":2"))
    }

    func testWidgetSnapshotPrivacyShieldRedactsCaseNamesButKeepsCounts() throws {
        let now = date("2026-12-23T10:00:00+08:00")
        let deadlines = CaseDeadlineBuilder.makeDeadlines(from: [
            wire(id: 1, type: "appeal_deadline", label: "上诉期", content: "示例甲公司上诉期材料", due: "2026-12-26T09:00:00+08:00"),
            wire(id: 2, type: "hearing", label: "开庭", content: "示例乙公司开庭", due: "2026-12-21T09:00:00+08:00"),
        ], now: now, calendar: calendar)
        let triage = MenuBarWorkbenchCounts(courtSmsManual: 2, inboxUnread: 5, financePending: 3)
        let snapshot = WidgetSnapshot.make(deadlines: deadlines, triage: triage, now: now)
        let shielded = snapshot.redactedForPrivacyShield(at: now.addingTimeInterval(60))

        XCTAssertTrue(shielded.isPrivacyShielded)
        XCTAssertTrue(shielded.deadlines.isEmpty, "隐私锁下快照不得保留任何期限正文")
        XCTAssertEqual(shielded.deadlineCounts, snapshot.deadlineCounts, "隐私锁下只保留数量")
        XCTAssertEqual(shielded.triage, snapshot.triage)
        let shieldedJSON = try XCTUnwrap(String(data: WidgetSnapshotStore.encode(shielded), encoding: .utf8))
        XCTAssertFalse(shieldedJSON.contains("示例甲公司"))
        XCTAssertFalse(shieldedJSON.contains("上诉期材料"))
        XCTAssertTrue(shieldedJSON.contains("\"isPrivacyShielded\":true"))

        let madeShielded = WidgetSnapshot.make(
            deadlines: deadlines,
            triage: triage,
            isPrivacyShielded: true,
            now: now
        )
        XCTAssertTrue(madeShielded.isPrivacyShielded)
        XCTAssertTrue(madeShielded.deadlines.isEmpty)
        XCTAssertEqual(madeShielded.deadlineCounts, snapshot.deadlineCounts)

        let signedOut = WidgetSnapshot.make(
            deadlines: deadlines,
            triage: triage,
            isSignedIn: false,
            now: now
        )
        XCTAssertFalse(signedOut.isSignedIn)
        XCTAssertTrue(signedOut.deadlines.isEmpty)
        XCTAssertEqual(signedOut.triage.total, 0, "退登占位不得残留上一账号计数")
        let signedOutJSON = try XCTUnwrap(String(data: WidgetSnapshotStore.encode(signedOut), encoding: .utf8))
        XCTAssertFalse(signedOutJSON.contains("示例"))
        XCTAssertEqual(WidgetSnapshotStore.privacyShieldMessage, "已开启隐私保护 · 点击解锁查看")
    }

    func testWidgetSnapshotBucketsUseShanghaiCalendarDays() {
        let now = date("2026-12-30T23:30:00+08:00")
        let deadlines = CaseDeadlineBuilder.makeDeadlines(from: [
            wire(id: 13, type: "evidence_deadline", label: "举证期限", content: "示例逾期", due: "2026-12-29T09:00:00+08:00"),
            wire(id: 10, type: "appeal_deadline", label: "上诉期", content: "示例今天到期", due: "2026-12-30T23:00:00+08:00"),
            wire(id: 11, type: "statute_limitations", label: "诉讼时效", content: "示例七日", due: "2027-01-06T09:00:00+08:00"),
            wire(id: 12, type: "other", label: "其他", content: "示例八日", due: "2027-01-07T09:00:00+08:00"),
        ], now: now, calendar: calendar)

        let snapshot = WidgetSnapshot.make(deadlines: deadlines, now: now)
        XCTAssertEqual(snapshot.deadlineCounts, WidgetDeadlineCounts(overdue: 1, within3: 1, within7: 1, later: 1))
        XCTAssertEqual(snapshot.deadlines.first?.bucket, .overdue)
        XCTAssertEqual(snapshot.deadlines.first?.countdownText, "逾期 1 天")

        let later = snapshot.refreshed(at: date("2027-01-08T10:00:00+08:00"))
        XCTAssertEqual(later.deadlineCounts, WidgetDeadlineCounts(overdue: 4), "timeline 未来时间点刷新后全部转为逾期")
        XCTAssertTrue(later.deadlines.allSatisfy { $0.tone == .red })
    }

    // MARK: - Triage 计数

    func testWidgetTriageCountsMapFromMenuBarWorkbenchCounts() {
        let counts = MenuBarWorkbenchCounts(courtSmsManual: 4, inboxUnread: 9, financePending: 6)
        let triage = WidgetTriageCounts(counts)
        XCTAssertEqual(triage.courtSmsManual, 4)
        XCTAssertEqual(triage.inboxUnread, 9)
        XCTAssertEqual(triage.financePending, 6)
        XCTAssertEqual(triage.total, 19)
        XCTAssertEqual(
            WidgetTriageCounts(courtSmsManual: -3, inboxUnread: -1, financePending: 0).total,
            0,
            "负计数必须钳制为 0"
        )

        let snapshot = WidgetSnapshot.make(
            deadlines: [],
            triage: counts,
            now: date("2026-12-23T10:00:00+08:00")
        )
        XCTAssertEqual(snapshot.triage, triage)
        XCTAssertEqual(snapshot.deadlineCounts.total, 0)
        XCTAssertFalse(snapshot.isPrivacyShielded)
    }

    // MARK: - DeadlineCalendarPlan 幂等键 / 变更 / alarms / 退登

    func testDeadlineCalendarPlanIdentifierIsStableAndAccountScoped() {
        let now = date("2026-12-23T10:00:00+08:00")
        let deadlines = CaseDeadlineBuilder.makeDeadlines(from: [
            wire(id: 7, type: "appeal_deadline", label: "上诉期", content: "示例上诉期", due: "2026-12-26T09:00:00+08:00"),
            wire(id: 8, type: "evidence_deadline", label: "举证期限", content: "示例举证", due: "2026-12-28T09:00:00+08:00"),
        ], now: now, calendar: calendar)

        let planA = DeadlineCalendarPlan(
            deadlines: deadlines,
            accountHashPrefix: "sample-account-prefix",
            caseId: 42,
            now: now,
            calendar: calendar
        )
        let planAgain = DeadlineCalendarPlan(
            deadlines: deadlines,
            accountHashPrefix: "sample-account-prefix",
            caseId: 42,
            now: now,
            calendar: calendar
        )
        let planB = DeadlineCalendarPlan(
            deadlines: deadlines,
            accountHashPrefix: "999888777666",
            caseId: 42,
            now: now,
            calendar: calendar
        )

        XCTAssertEqual(
            planA.items.map(\.identifier),
            ["fachuan-reminder-sample-account-prefix-7", "fachuan-reminder-sample-account-prefix-8"]
        )
        XCTAssertEqual(planA.items.map(\.identifier), planAgain.items.map(\.identifier))
        XCTAssertEqual(
            planB.items.map(\.identifier),
            ["fachuan-reminder-999888777666-7", "fachuan-reminder-999888777666-8"]
        )
        XCTAssertNotEqual(planA.items[0].identifier, planB.items[0].identifier)
        XCTAssertTrue(planA.items.allSatisfy { $0.shouldCreate && $0.hasChanged && !$0.shouldUpdate })
        XCTAssertEqual(planA.items[0].deepLinkURL.absoluteString, "fachuan://case/42")
        XCTAssertTrue(planA.items[0].itemURL.absoluteString.contains("fachuan-reminder=\(planA.items[0].identifier)"))
        XCTAssertEqual(DeadlineCalendarPlan.identifier(fromItemURL: planA.items[0].itemURL), planA.items[0].identifier)

        let account = AccountNamespace(apiURL: URL(string: "https://app.xlaw.top/api/v1")!, userID: 42)
        let prefix = DeadlineCalendarPlan.accountHashPrefix(for: account)
        XCTAssertEqual(prefix.count, 12)
        XCTAssertTrue(prefix.allSatisfy(\.isHexDigit))
        XCTAssertEqual(
            prefix,
            DeadlineCalendarPlan.accountHashPrefix(for: AccountNamespace(apiURL: URL(string: "https://app.xlaw.top/api/v1")!, userID: 42))
        )
        XCTAssertNotEqual(
            prefix,
            DeadlineCalendarPlan.accountHashPrefix(for: AccountNamespace(apiURL: URL(string: "https://app.xlaw.top/api/v1")!, userID: 43))
        )
    }

    func testDeadlineCalendarPlanCreateUpdateUnchangedAndStaleRemoval() throws {
        let now = date("2026-12-23T10:00:00+08:00")
        let deadlines = CaseDeadlineBuilder.makeDeadlines(from: [
            wire(id: 11, type: "appeal_deadline", label: "上诉期", content: "示例上诉期", due: "2026-12-26T09:00:00+08:00"),
        ], now: now, calendar: calendar)
        let prefix = "acct12345678"
        let initial = DeadlineCalendarPlan(deadlines: deadlines, accountHashPrefix: prefix, caseId: 42, now: now, calendar: calendar)
        let first = try XCTUnwrap(initial.items.first)
        XCTAssertTrue(first.shouldCreate)
        XCTAssertFalse(first.shouldUpdate)
        XCTAssertTrue(first.hasChanged)

        let unchanged = DeadlineCalendarPlan(
            deadlines: deadlines,
            accountHashPrefix: prefix,
            caseId: 42,
            existing: [first.desiredState],
            now: now,
            calendar: calendar
        )
        let unchangedItem = try XCTUnwrap(unchanged.items.first)
        XCTAssertEqual(unchangedItem.identifier, first.identifier)
        XCTAssertFalse(unchangedItem.shouldCreate)
        XCTAssertFalse(unchangedItem.shouldUpdate)
        XCTAssertFalse(unchangedItem.hasChanged, "相同输入重复同步必须幂等且不触发更新")

        let modifiedState = DeadlineCalendarExistingItem(
            identifier: first.identifier,
            title: "旧标题",
            startDate: first.startDate,
            endDate: first.endDate,
            notes: first.notes,
            alarms: first.alarms
        )
        let changed = DeadlineCalendarPlan(
            deadlines: deadlines,
            accountHashPrefix: prefix,
            caseId: 42,
            existing: [modifiedState],
            now: now,
            calendar: calendar
        )
        let changedItem = try XCTUnwrap(changed.items.first)
        XCTAssertEqual(changedItem.identifier, first.identifier)
        XCTAssertFalse(changedItem.shouldCreate)
        XCTAssertTrue(changedItem.shouldUpdate)
        XCTAssertTrue(changedItem.hasChanged)

        let staleSameAccount = DeadlineCalendarExistingItem(
            identifier: "fachuan-reminder-\(prefix)-999",
            title: "旧",
            startDate: first.startDate,
            endDate: first.endDate,
            notes: "",
            alarms: []
        )
        let otherAccount = DeadlineCalendarExistingItem(
            identifier: "fachuan-reminder-other-888",
            title: "别的账号",
            startDate: first.startDate,
            endDate: first.endDate,
            notes: "",
            alarms: []
        )
        let withStale = DeadlineCalendarPlan(
            deadlines: deadlines,
            accountHashPrefix: prefix,
            caseId: 42,
            existing: [first.desiredState, staleSameAccount, otherAccount],
            now: now,
            calendar: calendar
        )
        XCTAssertEqual(withStale.identifiersToRemove, ["fachuan-reminder-\(prefix)-999"])
    }

    func testDeadlineCalendarPlanAlarmsAreSevenDaysThreeDaysAndNineAMForLegalTypes() {
        let now = date("2026-12-20T10:00:00+08:00")
        let legalWires = CaseDeadlineBuilder.legalDeadlineTypes.sorted().enumerated().map { index, type in
            wire(
                id: 100 + index,
                type: type,
                label: type,
                content: "示例法定期限",
                due: "2026-12-26T23:00:00+08:00"
            )
        }
        let legalDeadlines = CaseDeadlineBuilder.makeDeadlines(from: legalWires, now: now, calendar: calendar)
        XCTAssertEqual(legalDeadlines.count, CaseDeadlineBuilder.legalDeadlineTypes.count)
        let plan = DeadlineCalendarPlan(
            deadlines: legalDeadlines,
            accountHashPrefix: "acc7",
            caseId: 8,
            now: now,
            calendar: calendar
        )
        XCTAssertEqual(plan.items.count, CaseDeadlineBuilder.legalDeadlineTypes.count)
        for item in plan.items {
            XCTAssertEqual(item.alarmOffsets, [-604_800, -259_200], "提前 7 天 / 提前 3 天")
            XCTAssertEqual(item.alarms.count, 3)
            XCTAssertEqual(item.alarms[0], .relative(-604_800))
            XCTAssertEqual(item.alarms[1], .relative(-259_200))
            let components = calendar.dateComponents([.year, .month, .day, .hour, .minute], from: item.dueDayNineAM)
            XCTAssertEqual(components.year, 2026)
            XCTAssertEqual(components.month, 12)
            XCTAssertEqual(components.day, 26)
            XCTAssertEqual(components.hour, 9)
            XCTAssertEqual(components.minute, 0)
            XCTAssertEqual(item.alarms[2], .absolute(item.dueDayNineAM))
        }

        let hearing = CaseDeadlineBuilder.makeDeadlines(from: [
            wire(id: 201, type: "hearing", label: "开庭", content: "示例开庭", due: "2026-12-26T23:00:00+08:00"),
        ], now: now, calendar: calendar)
        let hearingPlan = DeadlineCalendarPlan(
            deadlines: hearing,
            accountHashPrefix: "acc7",
            caseId: 8,
            now: now,
            calendar: calendar
        )
        XCTAssertEqual(hearingPlan.items.first?.alarmOffsets, [])
        XCTAssertEqual(hearingPlan.items.first?.alarms.count, 1, "非法律期限仅保留当天 09:00 提醒")
        XCTAssertEqual(DeadlineCalendarPlan.calendarTitle, "法穿审限（只读同步）")
        XCTAssertEqual(DeadlineCalendarPlan.leadTimeOffsets, [604_800, 259_200])
    }

    func testLogoutRemovalFiltersOnlyAccountOwnedIdentifiers() {
        let identifiers = [
            "fachuan-reminder-abc123-1",
            "fachuan-reminder-abc123-42",
            "fachuan-reminder-abc1234-2",
            "fachuan-reminder-xyz999-1",
            "user-created-event",
            "fachuan-reminder--5",
        ]
        XCTAssertEqual(
            DeadlineCalendarPlan.identifiersToRemove(from: identifiers, accountHashPrefix: "abc123"),
            ["fachuan-reminder-abc123-1", "fachuan-reminder-abc123-42"]
        )
        XCTAssertTrue(DeadlineCalendarPlan.isIdentifier("fachuan-reminder-abc123-7", ownedBy: "abc123"))
        XCTAssertFalse(DeadlineCalendarPlan.isIdentifier("fachuan-reminder-abc123-7", ownedBy: "abc"))
        XCTAssertFalse(DeadlineCalendarPlan.isIdentifier("fachuan-reminder-abc123-7", ownedBy: "abc1234"))
        XCTAssertFalse(DeadlineCalendarPlan.isIdentifier("fachuan-reminder-abc123-x", ownedBy: "abc123"))
        XCTAssertFalse(DeadlineCalendarPlan.isIdentifier("other-abc123-7", ownedBy: "abc123"))
    }

    // MARK: - 快照读写 / timeline

    func testWidgetSnapshotStoreFailClosedAndFileRoundTrip() throws {
        XCTAssertNil(WidgetSnapshotStore.resolvedAppGroupIdentifier(infoPlistValue: nil))
        XCTAssertNil(WidgetSnapshotStore.resolvedAppGroupIdentifier(infoPlistValue: "  "))
        XCTAssertNil(WidgetSnapshotStore.resolvedAppGroupIdentifier(infoPlistValue: "group.top.xlaw.fachuan"))
        XCTAssertNil(WidgetSnapshotStore.resolvedAppGroupIdentifier(infoPlistValue: "team/top.xlaw.fachuan"))
        XCTAssertNil(WidgetSnapshotStore.containerURL(infoPlistValue: nil), "Info.plist 缺 FachuanAppGroupIdentifier 必须 fail-closed")
        XCTAssertNil(WidgetSnapshotStore.containerURL(infoPlistValue: "group.top.xlaw.fachuan"))
        XCTAssertEqual(
            WidgetSnapshotStore.resolvedAppGroupIdentifier(infoPlistValue: "QUD4727KNJtop.xlaw.fachuan"),
            "QUD4727KNJtop.xlaw.fachuan"
        )
        XCTAssertNil(WidgetSnapshotStore.load(from: nil), "容器不可用必须 fail-closed")

        let dir = FileManager.default.temporaryDirectory
            .appending(path: "fachuan-widget-snapshot-\(UUID().uuidString)", directoryHint: .isDirectory)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: dir) }

        let now = date("2026-12-23T10:00:00+08:00")
        let snapshot = WidgetSnapshot.make(
            deadlines: [],
            triage: MenuBarWorkbenchCounts(courtSmsManual: 1, inboxUnread: 2, financePending: 3),
            now: now
        )
        try WidgetSnapshotStore.save(snapshot, to: dir)
        XCTAssertEqual(WidgetSnapshotStore.load(from: dir), snapshot)
        XCTAssertTrue(WidgetSnapshotStore.writePrivacyShieldPlaceholder(now: now, to: dir))
        let shielded = try XCTUnwrap(WidgetSnapshotStore.load(from: dir))
        XCTAssertTrue(shielded.isPrivacyShielded)
        XCTAssertEqual(shielded.triage.courtSmsManual, 1)
        XCTAssertTrue(WidgetSnapshotStore.writeSignedOutPlaceholder(now: now, to: dir))
        let signedOut = try XCTUnwrap(WidgetSnapshotStore.load(from: dir))
        XCTAssertFalse(signedOut.isSignedIn)
        XCTAssertEqual(signedOut.triage.total, 0)
    }

    func testWidgetTimelineScheduleIncludesThirtyMinuteRefreshAndDeadlineMoments() {
        let now = date("2026-12-23T10:00:00+08:00")
        let deadlines = CaseDeadlineBuilder.makeDeadlines(from: [
            wire(id: 31, type: "appeal_deadline", label: "上诉期", content: "示例上诉期", due: "2026-12-24T23:00:00+08:00"),
        ], now: now, calendar: calendar)
        let snapshot = WidgetSnapshot.make(deadlines: deadlines, now: now)
        let dates = WidgetTimelineSchedule.entryDates(for: snapshot, now: now, calendar: calendar)

        XCTAssertEqual(dates.first, now)
        XCTAssertTrue(dates.contains(now.addingTimeInterval(30 * 60)), "每 30 分钟刷新")
        XCTAssertTrue(dates.contains(date("2026-12-24T00:00:00+08:00")), "上海日界翻桶时刻")
        XCTAssertTrue(dates.contains(date("2026-12-24T09:00:00+08:00")), "当天 09:00 强提醒时刻")
        XCTAssertTrue(dates.contains(date("2026-12-24T23:00:00+08:00")), "到期时刻")
        XCTAssertEqual(dates, dates.sorted())
        XCTAssertLessThanOrEqual(dates.count, WidgetTimelineSchedule.maxEntries)
    }

    // MARK: - 源码守卫

    func testSourceGuardsForOSIsolationEntitlementsAndInfoPlist() throws {
        let widgets = try source("Apps/Widgets/FachuanWidgetsBundle.swift")
        let importGuard = try XCTUnwrap(widgets.range(of: "#if os(iOS)"))
        let activityImport = try XCTUnwrap(widgets.range(of: "import ActivityKit"))
        XCTAssertLessThan(importGuard.lowerBound, activityImport.lowerBound)
        XCTAssertFalse(widgets[importGuard.upperBound..<activityImport.lowerBound].contains("#endif"),
                       "import ActivityKit 必须在 #if os(iOS) 内")
        let liveUsage = try XCTUnwrap(widgets.range(of: "FachuanTaskLiveActivity()"))
        let beforeUsage = String(widgets[..<liveUsage.lowerBound])
        let opens = beforeUsage.components(separatedBy: "#if os(iOS)").count - 1
        let closes = beforeUsage.components(separatedBy: "#endif").count - 1
        XCTAssertGreaterThan(opens, closes, "FachuanTaskLiveActivity() 必须在 #if os(iOS) 分支内")
        XCTAssertGreaterThanOrEqual(widgets.components(separatedBy: "#if os(iOS)").count - 1, 2)

        let macEntitlements = try source("Apps/MacWidgets/FachuanMacWidgets.entitlements")
        XCTAssertTrue(macEntitlements.contains("<string>$(TeamIdentifierPrefix)top.xlaw.fachuan</string>"))
        XCTAssertFalse(macEntitlements.contains("group."), "macOS 扩展 entitlements 严禁 group.* App Group")
        XCTAssertTrue(macEntitlements.contains("com.apple.security.app-sandbox"))

        let macInfo = try source("Apps/MacWidgets/Info.plist")
        XCTAssertTrue(macInfo.contains("com.apple.widgetkit-extension"))
        XCTAssertFalse(macInfo.contains("NSExtensionPrincipalClass"), "@main WidgetBundle 严禁再配 NSExtensionPrincipalClass")
        let macBundle = try source("Apps/MacWidgets/FachuanMacWidgetsBundle.swift")
        XCTAssertTrue(macBundle.contains("@main"))
        XCTAssertTrue(macInfo.contains("FachuanAppGroupIdentifier"))
        XCTAssertTrue(macInfo.contains("$(TeamIdentifierPrefix)top.xlaw.fachuan"))
        XCTAssertFalse(macInfo.contains("group.top.xlaw.fachuan"))

        let iosEntitlements = try source("Apps/Widgets/FachuanWidgets.entitlements")
        XCTAssertTrue(iosEntitlements.contains("group.top.xlaw.fachuan"), "iOS FachuanWidgets 保持 group.top.xlaw.fachuan")
    }

    func testMacWidgetIconsDeclareAccessibilityModifiers() throws {
        let dir = Self.appleRoot.appendingPathComponent("Apps/MacWidgets")
        let files = try FileManager.default.contentsOfDirectory(at: dir, includingPropertiesForKeys: nil)
            .filter { $0.pathExtension == "swift" }
        XCTAssertGreaterThanOrEqual(files.count, 4)

        var iconCount = 0
        for file in files {
            let lines = try String(contentsOf: file, encoding: .utf8).components(separatedBy: .newlines)
            for (index, line) in lines.enumerated() where line.contains("Image(systemName:") {
                iconCount += 1
                let chain = lines[index..<min(lines.count, index + 8)].joined(separator: "\n")
                XCTAssertTrue(
                    chain.contains(".accessibilityHidden(true)") || chain.contains(".accessibilityLabel("),
                    "\(file.lastPathComponent):\(index + 1) 图标缺少 accessibilityHidden/accessibilityLabel"
                )
            }
        }
        XCTAssertGreaterThanOrEqual(iconCount, 5)
    }
}
