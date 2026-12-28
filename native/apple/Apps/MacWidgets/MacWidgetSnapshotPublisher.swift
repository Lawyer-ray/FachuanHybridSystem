import Foundation
import WidgetKit
import FachuanKit

/// 主 App 侧写入 App Group 快照并刷新所有小组件时间线的唯一发布口（MAC-13）。
/// 隐私锁 / 退登时调用下方占位发布方法，禁止把案名写入共享容器。
@MainActor
enum MacWidgetSnapshotPublisher {
    @discardableResult
    static func publish(
        deadlines: [CaseDeadline],
        triage: MenuBarWorkbenchCounts,
        isPrivacyShielded: Bool,
        isSignedIn: Bool,
        now: Date = Date()
    ) -> Bool {
        let snapshot = WidgetSnapshot.make(
            deadlines: deadlines,
            triage: triage,
            isPrivacyShielded: isPrivacyShielded,
            isSignedIn: isSignedIn,
            now: now
        )
        do {
            try WidgetSnapshotStore.save(snapshot)
            WidgetCenter.shared.reloadAllTimelines()
            return true
        } catch {
            return false
        }
    }

    @discardableResult
    static func publishPrivacyShieldPlaceholder(now: Date = Date()) -> Bool {
        guard WidgetSnapshotStore.writePrivacyShieldPlaceholder(now: now) else { return false }
        WidgetCenter.shared.reloadAllTimelines()
        return true
    }

    @discardableResult
    static func publishSignedOutPlaceholder(now: Date = Date()) -> Bool {
        guard WidgetSnapshotStore.writeSignedOutPlaceholder(now: now) else { return false }
        WidgetCenter.shared.reloadAllTimelines()
        return true
    }
}
