import Foundation

/// 启动自动检查更新的节流策略（纯函数，便于单测 24h 边界）。
///
/// 口径：
/// - 开关关闭 → 永不自动检查；
/// - 从未检查（`lastCheckAt == nil`）→ 立即允许；
/// - 距上次检查已满 `minimumInterval`（24 小时）→ 允许；
/// - 上次检查时间晚于当前时间（时钟回拨 / 跨时区）→ 保守跳过；
/// - 当前时间非法（NaN / 无穷大）→ 保守跳过；损坏的上次时间按「从未检查」处理。
public enum AppAutoUpdatePolicy {
    /// 两次自动检查之间的最小间隔：24 小时。
    public static let minimumInterval: TimeInterval = 24 * 60 * 60

    public static func shouldCheck(
        now: Date,
        lastCheckAt: Date?,
        autoCheckUpdates: Bool
    ) -> Bool {
        guard autoCheckUpdates else { return false }
        let nowTimestamp = now.timeIntervalSinceReferenceDate
        guard nowTimestamp.isFinite else { return false }
        guard let lastCheckAt else { return true }
        let lastTimestamp = lastCheckAt.timeIntervalSinceReferenceDate
        guard lastTimestamp.isFinite else { return true }
        let elapsed = nowTimestamp - lastTimestamp
        // 未来时间（elapsed < 0）或未满 24h 均跳过。
        return elapsed >= minimumInterval
    }
}
