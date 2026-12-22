#if os(iOS)
import ActivityKit
import Foundation
import FachuanKit

/// iOS 灵动岛与锁屏实时活动协调器：由 `TaskMonitor` 驱动，后台长任务或待审批出现时自动启停实时活动。
@MainActor
final class LiveActivityCoordinator {
    static let shared = LiveActivityCoordinator()
    private var currentActivity: Activity<FachuanTaskActivityAttributes>?

    func sync(runningCount: Int, pendingApprovals: Int, accountTag: String) {
        guard ActivityAuthorizationInfo().areActivitiesEnabled else { return }

        if runningCount == 0 && pendingApprovals == 0 {
            endAll()
            return
        }

        let label: String
        if pendingApprovals > 0 {
            label = "\(pendingApprovals) 项待审批"
        } else {
            label = "\(runningCount) 个任务运行中"
        }
        let state = FachuanTaskActivityAttributes.ContentState(
            runningCount: runningCount,
            pendingApprovals: pendingApprovals,
            statusLabel: label,
            updatedAt: Date()
        )
        let content = ActivityContent(state: state, staleDate: Date().addingTimeInterval(15 * 60))

        if let existing = currentActivity ?? Activity<FachuanTaskActivityAttributes>.activities.first {
            currentActivity = existing
            let activityID = existing.id
            Task.detached(priority: .utility) {
                if let target = Activity<FachuanTaskActivityAttributes>.activities.first(where: { $0.id == activityID }) {
                    await target.update(content)
                }
            }
        } else {
            let attributes = FachuanTaskActivityAttributes(accountTag: accountTag)
            do {
                currentActivity = try Activity.request(
                    attributes: attributes,
                    content: content,
                    pushType: nil
                )
                FachuanLog.record(.ecosystem, level: .info, event: "live_activity_started")
            } catch {
                FachuanLog.record(.ecosystem, level: .warning, event: "live_activity_start_failed")
            }
        }
    }

    func endAll() {
        let ids = Activity<FachuanTaskActivityAttributes>.activities.map(\.id)
        currentActivity = nil
        guard !ids.isEmpty else { return }
        Task.detached(priority: .utility) {
            for activity in Activity<FachuanTaskActivityAttributes>.activities where ids.contains(activity.id) {
                await activity.end(nil, dismissalPolicy: .immediate)
            }
        }
    }
}
#endif
