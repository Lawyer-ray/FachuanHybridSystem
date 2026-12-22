#if os(iOS)
import ActivityKit
import Foundation

/// iOS 灵动岛 / 锁屏实时活动属性（主 App 与 `FachuanWidgets` 共享，绝不含案名与当事方敏感文本）。
struct FachuanTaskActivityAttributes: ActivityAttributes {
    public struct ContentState: Codable, Hashable {
        var runningCount: Int
        var pendingApprovals: Int
        var statusLabel: String
        var updatedAt: Date
    }

    var accountTag: String
}
#endif
