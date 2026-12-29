import Foundation

/// 停止 ↔ 发送按钮的防误触状态机（纯值，时间可注入）。
///
/// 规则：
/// 1. 点按停止立刻进入「停止中」并吞掉连点，最长 `stopPatience`（10 秒）；超时后恢复可点，
///    避免 abort 回执丢失时按钮永久卡死（liveness）。
/// 2. 一轮生成结束后（用户停止或自然结束），刚在同一位置变形的发送球在 `stopGuard`（0.45 秒）/
///    `naturalEndGuard`（0.35 秒）内吞掉指针点击，防止尚未离开的手指误发。
/// 3. 硬件键盘的回车 / ⌘↩ 不走本守卫，由调用方在键盘路径直接放行。
public struct StopSendGuard: Sendable, Equatable {
    /// 点按停止后「停止中」状态的最长保持时间。
    public static let stopPatience: TimeInterval = 10
    /// 用户停止结束后的发送位误触窗口。
    public static let stopGuard: TimeInterval = 0.45
    /// 自然结束后的发送位误触窗口。
    public static let naturalEndGuard: TimeInterval = 0.35

    private var stopStartedAt: Date?
    private var endedAt: Date?
    private var endedByStop = false

    public init() {}

    /// 记录一次停止动作。
    /// - Parameters:
    ///   - isStopping: 调用方当前是否已观测到停止中（store 的 `.stopping` 等）。
    ///   - now: 注入时钟。
    /// - Returns: true 表示应向上层发起一次新的停止请求；false 表示已在耐心窗内（或仅补种计时），调用方不得重复触发。
    @discardableResult
    public mutating func beginStop(isStopping: Bool, now: Date = Date()) -> Bool {
        if let started = stopStartedAt, now.timeIntervalSince(started) < Self.stopPatience {
            return false
        }
        let seedOnly = isStopping && stopStartedAt == nil
        stopStartedAt = now
        endedAt = nil
        endedByStop = false
        return !seedOnly
    }

    /// 同步「是否仍有进行中的轮次（生成中或停止中）」的跳变。
    /// 活跃 → 不活跃时记录结束时刻，并据是否由用户停止决定误触窗口长度；不活跃 → 活跃时清空守卫。
    public mutating func generationChanged(wasGenerating: Bool, isGenerating: Bool, now: Date = Date()) {
        if isGenerating {
            if !wasGenerating {
                endedAt = nil
                endedByStop = false
                stopStartedAt = nil
            }
            return
        }
        guard wasGenerating else { return }
        endedAt = now
        endedByStop = stopStartedAt != nil
        stopStartedAt = nil
    }

    /// 停止请求是否仍在耐心窗内（按钮保持「停止中」且不可重复点）。
    public func isStopping(isGenerating: Bool, now: Date = Date()) -> Bool {
        guard isGenerating, let started = stopStartedAt else { return false }
        return now.timeIntervalSince(started) < Self.stopPatience
    }

    /// 距离耐心窗结束还剩多少秒（nil 表示当前不在停止中）；供到期重绘排程使用。
    public func remainingPatience(isGenerating: Bool, now: Date = Date()) -> TimeInterval? {
        guard isGenerating, let started = stopStartedAt else { return nil }
        let remaining = Self.stopPatience - now.timeIntervalSince(started)
        return remaining > 0 ? remaining : nil
    }

    /// 刚变形的发送位是否应吞掉这一次指针点击。
    public func isTapGuarded(isGenerating: Bool, now: Date = Date()) -> Bool {
        remainingGuard(isGenerating: isGenerating, now: now) != nil
    }

    /// 误触窗口剩余秒数（nil 表示当前无守卫）。
    public func remainingGuard(isGenerating: Bool, now: Date = Date()) -> TimeInterval? {
        guard !isGenerating, let ended = endedAt else { return nil }
        let window = endedByStop ? Self.stopGuard : Self.naturalEndGuard
        let remaining = window - now.timeIntervalSince(ended)
        return remaining > 0 ? remaining : nil
    }

    /// 清空全部状态（切会话 / 视图销毁）。
    public mutating func reset() {
        stopStartedAt = nil
        endedAt = nil
        endedByStop = false
    }
}
