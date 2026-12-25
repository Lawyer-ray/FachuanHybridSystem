import Foundation

/// 菜单栏休憩剧场的空闲判定与超时约束（纯函数，可单测）。
public enum MenuBarIdlePolicy {
    public static let defaultTimeoutSeconds = 15
    public static let timeoutRange = 5...120

    public static func clampedTimeout(_ raw: Int) -> Int {
        min(max(raw, timeoutRange.lowerBound), timeoutRange.upperBound)
    }

    /// 进入休憩态的全部条件：设置开启 + 已登录 + 当前不在剧场 + 无输入焦点 + 空闲达到阈值。
    public static func shouldEnterTheatre(
        enabled: Bool,
        isTheatreVisible: Bool,
        isLoggedIn: Bool,
        hasTextInputFocus: Bool,
        idleSeconds: Double,
        timeoutSeconds: Int
    ) -> Bool {
        guard enabled, isLoggedIn, !isTheatreVisible, !hasTextInputFocus else { return false }
        let timeout = Double(clampedTimeout(timeoutSeconds))
        return idleSeconds.isFinite && idleSeconds >= timeout
    }
}
