import Foundation
import SwiftUI
import WidgetKit
import FachuanKit

/// 两个小组件共用的 timeline 条目：时间点 + 已脱敏/已刷新的只读快照。
struct MacWidgetEntry: TimelineEntry {
    let date: Date
    let snapshot: WidgetSnapshot
}

/// 小组件深链常量（`menubar` 路由由主 App 深链入口统一接管）。
enum MacWidgetLinks {
    static let taskCenter = URL(string: "fachuan://task-center")!
    static let cases = URL(string: "fachuan://web/cases")!
    static let courtSms = URL(string: "fachuan://menubar/court-sms")!
    static let inbox = URL(string: "fachuan://menubar/inbox")!
    static let finance = URL(string: "fachuan://menubar/finance")!
}

/// 读取 App Group 容器里的 `WidgetSnapshot.json`；容器配置缺失/不可读时 fail-closed 为未登录占位。
enum MacWidgetSnapshotReader {
    static func currentSnapshot(now: Date) -> WidgetSnapshot {
        guard let stored = WidgetSnapshotStore.load() else {
            return .signedOut(at: now)
        }
        return stored.refreshed(at: now)
    }

    /// 仅用于 Widget 画廊预览：全部使用虚构名称，不含真实客户信息。
    static func previewSnapshot(now: Date = Date()) -> WidgetSnapshot {
        let base = CaseDeadlineBuilder.shanghaiCalendar().startOfDay(for: now)
        let deadlines = [
            CaseDeadline(
                id: 1,
                content: "示例甲公司合同纠纷上诉期",
                reminderType: "appeal_deadline",
                typeLabel: "上诉期",
                dueAt: base.addingTimeInterval(-86_400),
                daysLeft: -1,
                bucket: .overdue,
                tone: .red,
                countdownText: "逾期 1 天"
            ),
            CaseDeadline(
                id: 2,
                content: "示例乙公司买卖合同举证",
                reminderType: "evidence_deadline",
                typeLabel: "举证期限",
                dueAt: base.addingTimeInterval(86_400),
                daysLeft: 1,
                bucket: .within3,
                tone: .red,
                countdownText: "剩 1 天"
            ),
            CaseDeadline(
                id: 3,
                content: "示例丙公司开庭",
                reminderType: "hearing",
                typeLabel: "开庭",
                dueAt: base.addingTimeInterval(5 * 86_400),
                daysLeft: 5,
                bucket: .within7,
                tone: .blue,
                countdownText: "剩 5 天"
            ),
        ]
        return WidgetSnapshot.make(
            deadlines: deadlines,
            triage: MenuBarWorkbenchCounts(courtSmsManual: 2, inboxUnread: 5, financePending: 3),
            now: now
        )
    }
}

enum MacWidgetDate {
    /// 按上海日历日显示 `MM-dd`，不随设备时区漂移。
    static func monthDayLabel(_ date: Date) -> String {
        let parts = CaseDeadlineBuilder.shanghaiCalendar().dateComponents([.month, .day], from: date)
        return String(format: "%02d-%02d", parts.month ?? 0, parts.day ?? 0)
    }
}

enum MacWidgetTone {
    static func color(for tone: CaseDeadlineTone) -> Color {
        switch tone {
        case .red: return .red
        case .blue: return .blue
        case .amber: return .orange
        case .neutral: return .secondary
        }
    }
}
