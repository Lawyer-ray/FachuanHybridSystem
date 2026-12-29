import Foundation
import FachuanKit
#if canImport(CoreFoundation)
import CoreFoundation
#endif

/// 主线程负载计（UI 侧，惰性安装）：
/// - 监听主 RunLoop 的 `afterWaiting` / `beforeWaiting`（`.commonModes`）：
///   `afterWaiting` 记忙起点，`beforeWaiting` 累计 `now - busySince`；
/// - 每 `0.3s` 结算一次忙占比（`busy / span`），`busyShare` 实时暴露最近估算；
/// - 用 `StreamPacingPolicy.nextLoaded` 做 `0.7 进 / 0.4 出` 迟滞，避免阈值附近抖动。
///
/// 不主动启动 RunLoop；首次键入上报或读取属性时才安装 observer（惰性）。
/// macOS / iOS 均有 CoreFoundation；无 CoreFoundation 平台降级为恒空闲（0 / false）。
@MainActor
public final class MainThreadLoadMeter {
    public static let shared = MainThreadLoadMeter()

    /// 结算窗口（与策略同口径：0.3s）。
    public static let window: Duration = StreamPacingPolicy.loadWindow

    private var windowStart: ContinuousClock.Instant?
    private var busySince: ContinuousClock.Instant?
    private var busyAccumulated: Duration = .zero
    private var latestShare: Double = 0
    private var loaded = false
    private var installed = false
    #if canImport(CoreFoundation)
    private var observer: CFRunLoopObserver?
    #endif

    private init() {}

    /// 最近一个窗口估算的主线程忙占比（0…1）；读取会惰性安装观测器。
    public var busyShare: Double {
        installIfNeeded()
        return latestShare
    }

    /// 主线程是否处于迟滞「忙」态（≥0.7 进入，≤0.4 退出）。
    public var isBusy: Bool {
        installIfNeeded()
        return loaded
    }

    /// 惰性安装主 RunLoop observer；重复调用幂等。
    public func installIfNeeded() {
        guard !installed else { return }
        installed = true
        wirePacingProvider()
        windowStart = ContinuousClock.now
        busySince = nil
        busyAccumulated = .zero
        #if canImport(CoreFoundation)
        let activities = CFRunLoopActivity.afterWaiting.rawValue | CFRunLoopActivity.beforeWaiting.rawValue
        let observer = CFRunLoopObserverCreateWithHandler(nil, activities, true, Int.max) { [weak self] _, activity in
            // 主 RunLoop 回调必在主线程，与 `@MainActor` 隔离吻合；弱引用避免与 RunLoop 形成持有环。
            MainActor.assumeIsolated { self?.tick(activity) }
        }
        if let observer {
            self.observer = observer
            CFRunLoopAddObserver(CFRunLoopGetMain(), observer, .commonModes)
        }
        #endif
    }

    /// Composer 键入上报：刷新策略的键入窗口，同时确保负载计已惰性安装。
    public func noteTyping(now: ContinuousClock.Instant = ContinuousClock.now) {
        installIfNeeded()
        StreamPacing.noteTyping(now: now)
    }

    /// 把忙状态注入 FachuanKit 的全局策略 provider（provider 在主线程读取内部 `loaded`）。
    private func wirePacingProvider() {
        StreamPacing.mainThreadBusyProvider = { [weak self] in
            self?.loaded ?? false
        }
    }

    #if canImport(CoreFoundation)
    /// RunLoop 活动回调：`afterWaiting` 记起点；`beforeWaiting` 累计忙时并按 0.3s 窗结算。
    private func tick(_ activity: CFRunLoopActivity) {
        let now = ContinuousClock.now
        if activity.contains(.afterWaiting) {
            if windowStart == nil { windowStart = now }
            busySince = now
            return
        }
        guard activity.contains(.beforeWaiting) else { return }
        guard let start = windowStart else {
            windowStart = now
            return
        }
        if let since = busySince {
            let delta = now - since
            if delta > .zero { busyAccumulated += delta }
            busySince = nil
        }
        let span = now - start
        guard span > .zero else { return }
        let share = Self.share(of: busyAccumulated, in: span)
        latestShare = share
        guard span >= Self.window else { return }
        loaded = StreamPacingPolicy.nextLoaded(current: loaded, busyShare: share)
        busyAccumulated = .zero
        windowStart = now
    }
    #endif

    private static func share(of busy: Duration, in span: Duration) -> Double {
        func seconds(_ duration: Duration) -> Double {
            Double(duration.components.seconds) + Double(duration.components.attoseconds) / 1e18
        }
        let total = seconds(span)
        guard total > 0 else { return 0 }
        return min(max(seconds(busy) / total, 0), 1)
    }

    #if DEBUG
    /// 测试注入：直接覆盖忙占比与迟滞状态，并接入策略 provider；不安装真实 observer（不启动 RunLoop）。
    public func injectForTesting(busyShare share: Double, isBusy busy: Bool) {
        installed = true
        wirePacingProvider()
        latestShare = share.isFinite ? min(max(share, 0), 1) : 0
        loaded = busy
    }

    /// 测试清理：归零状态并保持 provider 仍指向本计（不安装 observer）。
    public func resetForTesting() {
        installed = true
        latestShare = 0
        loaded = false
        busyAccumulated = .zero
        busySince = nil
        windowStart = nil
        wirePacingProvider()
    }
    #endif
}

/// UI 侧流式节奏入口（Composer 与调试共用）：
/// 键入 → 刷新 1.2s 窗口 + 惰性安装主线程负载计；发布间隔 → 由 `StreamPacing` 按策略与负载计输出。
@MainActor
public enum StreamPacingUI {
    /// 输入框文本变化时调用：刷新键入窗口并确保主线程负载计已启动。
    public static func noteTyping(now: ContinuousClock.Instant = ContinuousClock.now) {
        MainThreadLoadMeter.shared.noteTyping(now: now)
    }

    /// 当前节奏档位。
    public static func mode(now: ContinuousClock.Instant = ContinuousClock.now) -> StreamPacingPolicy.Mode {
        StreamPacing.mode(now: now)
    }

    /// 当前流式发布间隔（默认 33ms；键入/主线程忙时 250ms）。
    public static func interval(now: ContinuousClock.Instant = ContinuousClock.now) -> Duration {
        StreamPacing.interval(now: now)
    }
}
