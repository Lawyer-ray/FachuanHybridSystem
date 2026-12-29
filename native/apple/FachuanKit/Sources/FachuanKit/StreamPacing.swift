import Foundation

/// 流式正文发布节奏策略（纯值 + 可注入时钟，不依赖 UI / RunLoop）：
/// - 三档间隔：正常 `33ms`（默认 30Hz 流式重绘）/ 流动 `100ms`（逐字渐显由显示链路推进时，重排无需 30Hz）/
///   让路 `250ms`（用户正在打字 或 主线程已忙，给键盘与主线程让路）；
/// - 键入窗口 `1.2s`：距最后一次 `noteTyping(now:)` 不足 1.2s 即进入让路档；
/// - 主线程负载迟滞：`0.3s` 结算窗，忙占比 `≥ 0.7` 进入忙态、`≤ 0.4` 才退出，阈值之间保持原状态不抖动。
///
/// 只提供纯值逻辑：主线程负载由外部喂入（`interval(now:mainThreadBusy:)` 直接接布尔状态；
/// 也可用 `noteMainThread(busyShare:now:)` 让本策略按 0.3s 窗自行做迟滞）。
/// 跨平台编译（无 CoreFoundation / SwiftUI 依赖）。
public struct StreamPacingPolicy {
    /// 当前发布节奏档位（供测试与调试断言）。
    public enum Mode: String, Sendable, Equatable {
        /// 正常流式：33ms。
        case normal
        /// 流动档：100ms（仅在 `prefersFlowing` 为真且未让路时使用）。
        case flowing
        /// 让路档：250ms（键入窗口内或主线程忙）。
        case held
    }

    /// 正常档：33ms。
    public static let normalInterval: Duration = .milliseconds(33)
    /// 流动档：100ms。
    public static let flowingInterval: Duration = .milliseconds(100)
    /// 让路档：250ms。
    public static let heldInterval: Duration = .milliseconds(250)
    /// 键入窗口：最后一次键入后 1.2s 内让路。
    public static let typingWindow: Duration = .milliseconds(1200)
    /// 主线程负载结算窗：0.3s。
    public static let loadWindow: Duration = .milliseconds(300)
    /// 迟滞进入阈值：忙占比 ≥ 0.7 进入忙态。
    public static let enterBusyShare: Double = 0.7
    /// 迟滞退出阈值：忙占比 ≤ 0.4 退出忙态。
    public static let leaveBusyShare: Double = 0.4

    /// 最后一次键入时间（`nil` 表示从未键入）。
    public private(set) var lastTypingAt: ContinuousClock.Instant?
    /// 主线程负载迟滞状态（由 `noteMainThread(busyShare:now:)` 维护；也可由外部直接喂 `mainThreadBusy`）。
    public private(set) var isMainThreadLoaded = false
    /// 流动档开关：仅在确实有逐帧渐显/显示链路推进时由调用方打开；默认 `false`，空闲时仍走 33ms。
    public var prefersFlowing = false

    private var loadWindowStart: ContinuousClock.Instant?

    public init(prefersFlowing: Bool = false) {
        self.prefersFlowing = prefersFlowing
    }

    /// 键入上报：刷新 1.2s 键入窗口。
    public mutating func noteTyping(now: ContinuousClock.Instant) {
        lastTypingAt = now
    }

    /// 纯函数迟滞推进：`enter ≥ 0.7` 进入、`leave ≤ 0.4` 退出，阈值之间保持原状态；
    /// 非有限数（NaN / ±inf）视为非法样本，保持原状态。
    public static func nextLoaded(current: Bool, busyShare: Double) -> Bool {
        guard busyShare.isFinite else { return current }
        let share = min(max(busyShare, 0), 1)
        if current { return !(share <= leaveBusyShare) }
        return share >= enterBusyShare
    }

    /// 上报主线程忙占比样本并推进迟滞：首样本只开窗、不结算；之后每满 0.3s 结算一次。
    /// - 非有限值 / 乱序时间戳（早于当前窗口起点）返回 `false` 且不改状态；
    /// - 越界值（<0 或 >1）按合法区间钳制；
    /// - 返回本次是否完成了一次迟滞结算。
    @discardableResult
    public mutating func noteMainThread(busyShare: Double, now: ContinuousClock.Instant) -> Bool {
        guard busyShare.isFinite else { return false }
        guard let start = loadWindowStart else {
            loadWindowStart = now
            return false
        }
        let elapsed = now - start
        guard elapsed >= .zero, elapsed >= Self.loadWindow else { return false }
        loadWindowStart = now
        let share = min(max(busyShare, 0), 1)
        isMainThreadLoaded = Self.nextLoaded(current: isMainThreadLoaded, busyShare: share)
        return true
    }

    /// 是否处于让路态：键入窗口内 或 主线程忙（外部喂入或策略内部迟滞状态）。
    public func isHolding(now: ContinuousClock.Instant, mainThreadBusy: Bool) -> Bool {
        if mainThreadBusy || isMainThreadLoaded { return true }
        if let last = lastTypingAt, now - last < Self.typingWindow { return true }
        return false
    }

    /// 当前节奏档位。
    public func mode(now: ContinuousClock.Instant, mainThreadBusy: Bool) -> Mode {
        if isHolding(now: now, mainThreadBusy: mainThreadBusy) { return .held }
        return prefersFlowing ? .flowing : .normal
    }

    /// 当前两次流式正文发布之间应等待的间隔。
    public func interval(now: ContinuousClock.Instant, mainThreadBusy: Bool) -> Duration {
        Self.interval(for: mode(now: now, mainThreadBusy: mainThreadBusy))
    }

    /// 档位 → 间隔。
    public static func interval(for mode: Mode) -> Duration {
        switch mode {
        case .normal: return normalInterval
        case .flowing: return flowingInterval
        case .held: return heldInterval
        }
    }

    /// 复位全部状态（测试隔离 / 登出清理）。
    public mutating func reset() {
        lastTypingAt = nil
        isMainThreadLoaded = false
        loadWindowStart = nil
        prefersFlowing = false
    }
}

/// 全局流式节奏门面（FachuanKit 侧）：`CopilotStore+Events` 每次入队时取 `interval(now:)`。
///
/// FachuanKit 无 UI 依赖，主线程忙状态由 UI 层（`MainThreadLoadMeter`）通过
/// `mainThreadBusyProvider` 注入；未注入时恒为 `false`，即保持默认 33ms 行为不变。
@MainActor
public enum StreamPacing {
    private static var policy = StreamPacingPolicy()

    /// 主线程忙状态提供者（`@MainActor` 隔离）。FachuanKitUI 的 `MainThreadLoadMeter` 在惰性安装时挂上。
    public static var mainThreadBusyProvider: @MainActor () -> Bool = { false }

    /// 键入上报（刷新 1.2s 键入窗口）。
    public static func noteTyping(now: ContinuousClock.Instant = ContinuousClock.now) {
        policy.noteTyping(now: now)
    }

    /// 主线程负载迟滞推进（可选：外部直接喂忙占比时使用）。
    @discardableResult
    public static func noteMainThread(busyShare: Double, now: ContinuousClock.Instant = ContinuousClock.now) -> Bool {
        policy.noteMainThread(busyShare: busyShare, now: now)
    }

    /// 当前节奏档位（默认 `.normal`）。
    public static func mode(now: ContinuousClock.Instant = ContinuousClock.now) -> StreamPacingPolicy.Mode {
        policy.mode(now: now, mainThreadBusy: mainThreadBusyProvider())
    }

    /// 当前流式发布间隔：默认 33ms；键入/主线程忙时 250ms。
    public static func interval(now: ContinuousClock.Instant = ContinuousClock.now) -> Duration {
        policy.interval(now: now, mainThreadBusy: mainThreadBusyProvider())
    }

    /// 是否处于让路态。
    public static func isHolding(now: ContinuousClock.Instant = ContinuousClock.now) -> Bool {
        policy.isHolding(now: now, mainThreadBusy: mainThreadBusyProvider())
    }

    /// 复位全局策略状态（不动已注入的 provider；测试用）。
    public static func reset() {
        policy.reset()
    }
}
