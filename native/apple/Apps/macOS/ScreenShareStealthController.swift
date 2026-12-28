#if os(macOS)
import AppKit
import Foundation
import Observation
import SwiftUI
import FachuanKitUI

/// 线上会议「屏幕共享隐身护盾」（MAC-19）。
///
/// 开启后对 `NSApp.windows` 全部窗口施加 `NSWindow.sharingType = .none`：WindowServer 会把该窗口
/// 从腾讯会议 / Zoom / 飞书 / Teams 共享桌面与系统截屏/录屏的合成帧中直接剔除，本机物理显示器照常渲染。
/// 新窗口（主窗 / 独立办案窗 / QuickAskPanel / sheet / NSPopover / QLPreviewPanel / MenuBarExtra 宿主窗）
/// 由窗口与 App 更新通知持续补齐；关闭、隐私锁、退登、退出/关机时按账本还原改写前的 sharingType
/// （AppKit 默认 `.readOnly`），绝不在退出路径留下隐身窗口。
///
/// 本类型不直接依赖 `SettingsStore` / `AppModel`：开关、隐私锁与退登状态均由 App 层注入。
@MainActor
@Observable
public final class ScreenShareStealthController {
    /// 进程内唯一实例；App 层在设置变化 / 隐私锁 / 退登 / 退出时驱动它。
    public static let shared = ScreenShareStealthController()

    /// 用户是否开启护盾（由 `SettingsStore.screenShareStealthEnabled` 注入）。
    public private(set) var isEnabled: Bool = false

    /// 系统通知横幅临时抑制信号（通知桥在 `willPresent` 读取）：护盾开启且未退出时为 `true`。
    public private(set) var isSuppressingSystemBanners: Bool = false

    @ObservationIgnored private var isPrivacyShielded = false
    @ObservationIgnored private var isSignedOut = false
    @ObservationIgnored private var isTerminating = false

    /// 被护盾改写过的窗口：windowNumber → 窗口弱引用（防强引用泄漏）。
    @ObservationIgnored private var trackedWindows: [Int: WeakWindowBox] = [:]
    /// 每个被改写窗口在改写前的 sharingType 存档。
    @ObservationIgnored private var ledger = ScreenShareStealthLedger()
    @ObservationIgnored private let windowsProvider: @MainActor () -> [NSWindow]
    @ObservationIgnored private let observerBag = ScreenShareObserverBag()
    @ObservationIgnored private let notificationCenter: NotificationCenter

    /// - Parameters:
    ///   - windowsProvider: 窗口清单来源；默认 `NSApp?.windows ?? []`，无宿主单测可注入自建 `NSWindow`。
    ///   - notificationCenter: 窗口/退出通知中心（默认 `.default`）。
    ///   - installsSystemObservers: 是否订阅窗口/退出/关机通知（无宿主单测可传 `false`）。
    public init(
        windowsProvider: (@MainActor () -> [NSWindow])? = nil,
        notificationCenter: NotificationCenter = .default,
        installsSystemObservers: Bool = true
    ) {
        self.windowsProvider = windowsProvider ?? { NSApp?.windows ?? [] }
        self.notificationCenter = notificationCenter
        if installsSystemObservers {
            installObservers()
        }
    }

    // MARK: - 驱动入口

    /// 设置开关变化（启动时以持久化值初始化一次）。
    public func setEnabled(_ enabled: Bool) {
        if isEnabled != enabled {
            isEnabled = enabled
        }
        applyToAllWindows()
    }

    /// 菜单 / 快捷键（⌃⌥⌘H）一键翻转护盾。
    public func toggle() {
        setEnabled(!isEnabled)
    }

    /// 隐私锁 / 系统锁屏遮罩变化（App 层从 `AppModel.isPrivacyShielded` 注入）：
    /// 生效时自动 restore，解锁后再按开关重新施加。
    public func updatePrivacyShielded(_ shielded: Bool) {
        guard isPrivacyShielded != shielded else { return }
        isPrivacyShielded = shielded
        applyToAllWindows()
    }

    /// 退登 / 切换账号（App 层注入）：退出登录态自动 restore，避免隐身态带进登录页。
    public func updateSignedOut(_ signedOut: Bool) {
        guard isSignedOut != signedOut else { return }
        isSignedOut = signedOut
        applyToAllWindows()
    }

    /// 退出 / 关机前同步还原全部窗口（`applicationWillTerminate` 与 `willPowerOff` 均会触发；幂等）。
    public func restoreBeforeTermination() {
        guard !isTerminating else { return }
        isTerminating = true
        applyToAllWindows()
    }

    /// 按当前注入条件把策略施加到全部窗口：开启 → 全部 `.none`；关闭 / 被阻断 → 按账本还原。
    public func applyToAllWindows() {
        updateBannerSuppression()
        let windows = windowsProvider()
        dropReusedWindows(windows)
        pruneClosedWindows(liveWindows: windows)
        switch ScreenShareStealthPlan.windowVisibility(currentConditions) {
        case .hidden:
            applyStealth(to: windows)
        case .visible:
            restoreTrackedWindows(liveWindows: windows)
        }
    }

    /// 立即还原全部被改写过的窗口并销账（不改变用户开关偏好）。
    public func restoreAllWindows() {
        let windows = windowsProvider()
        dropReusedWindows(windows)
        restoreTrackedWindows(liveWindows: windows)
        updateBannerSuppression()
    }

    // MARK: - 策略落地

    private var currentConditions: ScreenShareStealthPlan.Conditions {
        ScreenShareStealthPlan.Conditions(
            isEnabled: isEnabled,
            isPrivacyShielded: isPrivacyShielded,
            isSignedOut: isSignedOut,
            isTerminating: isTerminating
        )
    }

    private func updateBannerSuppression() {
        let shouldSuppress = ScreenShareStealthPlan.bannerPolicy(currentConditions) == .suppress
        if isSuppressingSystemBanners != shouldSuppress {
            isSuppressingSystemBanners = shouldSuppress
        }
    }

    private func applyStealth(to windows: [NSWindow]) {
        let numbers = ScreenShareStealthPlan.windowNumbersNeedingWrite(
            targetVisibility: .hidden,
            snapshots: Self.snapshots(for: windows),
            ledger: ledger
        )
        guard !numbers.isEmpty else { return }
        let windowsByNumber = Self.indexByWindowNumber(windows)
        for number in numbers {
            guard let window = windowsByNumber[number] else { continue }
            ledger.recordPriorIfNeeded(windowNumber: number, current: Self.sharingKind(of: window))
            if window.sharingType != .none {
                window.sharingType = .none
            }
            trackedWindows[number] = WeakWindowBox(window)
        }
    }

    private func restoreTrackedWindows(liveWindows: [NSWindow]) {
        let numbers = ScreenShareStealthPlan.windowNumbersNeedingWrite(
            targetVisibility: .visible,
            snapshots: Self.snapshots(for: liveWindows),
            ledger: ledger
        )
        guard !numbers.isEmpty else { return }
        let windowsByNumber = Self.indexByWindowNumber(liveWindows)
        for number in numbers {
            guard let prior = ledger.takeRestoreTarget(windowNumber: number) else { continue }
            if let window = windowsByNumber[number] ?? trackedWindows[number]?.window {
                Self.apply(prior, to: window)
            }
            trackedWindows.removeValue(forKey: number)
        }
    }

    /// `windowNumber` 被新窗口复用时，先还原仍存活的旧对象，再丢弃旧账面，避免还原到错误窗口。
    private func dropReusedWindows(_ windows: [NSWindow]) {
        for window in windows {
            let number = window.windowNumber
            guard let tracked = trackedWindows[number], tracked.window !== window else { continue }
            if let prior = ledger.takeRestoreTarget(windowNumber: number), let old = tracked.window {
                Self.apply(prior, to: old)
            }
            trackedWindows.removeValue(forKey: number)
        }
    }

    /// 已从窗口清单消失的窗口：弱引用还在就先还原再销账（关窗未释放），已释放则只销账。
    private func pruneClosedWindows(liveWindows: [NSWindow]) {
        let stale = ledger.prune(keeping: Set(liveWindows.map(\.windowNumber)))
        for (number, prior) in stale {
            if let window = trackedWindows[number]?.window {
                Self.apply(prior, to: window)
            }
            trackedWindows.removeValue(forKey: number)
        }
    }

    private static func snapshots(for windows: [NSWindow]) -> [WindowCaptureSnapshot] {
        windows.map {
            WindowCaptureSnapshot(
                windowNumber: $0.windowNumber,
                isHiddenFromCapture: $0.sharingType == .none
            )
        }
    }

    private static func indexByWindowNumber(_ windows: [NSWindow]) -> [Int: NSWindow] {
        var map: [Int: NSWindow] = [:]
        for window in windows where map[window.windowNumber] == nil {
            map[window.windowNumber] = window
        }
        return map
    }

    private static func sharingKind(of window: NSWindow) -> ScreenShareStealthLedger.SharingKind {
        window.sharingType == .none ? .none : .readOnly
    }

    private static func apply(_ kind: ScreenShareStealthLedger.SharingKind, to window: NSWindow) {
        let target: NSWindow.SharingType = kind == .none ? .none : .readOnly
        if window.sharingType != target {
            window.sharingType = target
        }
    }

    // MARK: - 通知订阅

    private func installObservers() {
        for name in Self.windowEventNotifications {
            observerBag.add(notificationCenter, name: name) { [weak self] _ in
                Self.windowEventOccurred(self)
            }
        }
        observerBag.add(notificationCenter, name: NSApplication.willTerminateNotification) { [weak self] _ in
            Self.terminationOccurred(self)
        }
        observerBag.add(NSWorkspace.shared.notificationCenter, name: NSWorkspace.willPowerOffNotification) { [weak self] _ in
            Self.terminationOccurred(self)
        }
    }

    /// AppKit 通知回调在非隔离闭包里执行：统一抽到 `nonisolated static`，再回 MainActor 处理（Swift 6 严格并发）。
    nonisolated private static func windowEventOccurred(_ controller: ScreenShareStealthController?) {
        guard let controller else { return }
        Task { @MainActor in
            controller.handleWindowEvent()
        }
    }

    nonisolated private static func terminationOccurred(_ controller: ScreenShareStealthController?) {
        guard let controller else { return }
        Task { @MainActor in
            controller.restoreBeforeTermination()
        }
    }

    private func handleWindowEvent() {
        guard ScreenShareStealthPlan.isActive(currentConditions) else { return }
        applyToAllWindows()
    }

    /// 新窗口与窗口形态变化的通知清单：AppKit 没有 `didBecomeVisibleNotification`，窗口首次上屏/更新由
    /// `NSWindow.didUpdateNotification` 与 `NSApplication.didUpdateNotification` 覆盖；另补成为 key/main、
    /// 遮挡态、换屏、取消最小化、暴露，确保 sheet / popover / QLPreviewPanel / MenuBarExtra 宿主窗无死角。
    private static let windowEventNotifications: [Notification.Name] = [
        NSWindow.didUpdateNotification,
        NSWindow.didBecomeKeyNotification,
        NSWindow.didBecomeMainNotification,
        NSWindow.didChangeOcclusionStateNotification,
        NSWindow.didChangeScreenNotification,
        NSWindow.didDeminiaturizeNotification,
        NSWindow.didExposeNotification,
        NSApplication.didUpdateNotification,
        NSApplication.didChangeScreenParametersNotification,
    ]
}

// MARK: - 顶栏徽标

/// 顶栏常驻琥珀色胶囊徽标：屏幕共享隐身护盾开启时显示，明确告知律师「已对屏幕共享隐身」。
public struct ScreenShareStealthBadge: View {
    public init() {}

    public var body: some View {
        HStack(spacing: FachuanSpacing.xs) {
            Image(systemName: "eye.slash.fill")
                .fachuanFont(.micro)
                .accessibilityHidden(true)
            Text("已对屏幕共享隐身")
                .fachuanFont(.micro, weight: .medium)
                .lineLimit(1)
        }
        .foregroundStyle(FachuanColor.statusYellowFg)
        .padding(.horizontal, FachuanSpacing.sm)
        .padding(.vertical, FachuanSpacing.xs)
        .background(FachuanColor.statusYellowBg, in: Capsule())
        .overlay { Capsule().strokeBorder(FachuanColor.statusYellow, lineWidth: 1) }
        .accessibilityElement(children: .combine)
        .accessibilityLabel(Text("已对屏幕共享隐身"))
        .help("已对屏幕共享隐身：窗口已从屏幕共享与录屏中剔除（⌃⌥⌘H 可关闭）")
    }
}

// MARK: - 弱引用与通知句柄

/// 被护盾改写过的窗口只留弱引用，绝不因账本强持有而延长窗口生命周期。
@MainActor
private final class WeakWindowBox {
    weak var window: NSWindow?

    init(_ window: NSWindow) {
        self.window = window
    }
}

/// 系统通知 observer 句柄盒（与 `AppSystemObserverBag` 同款）：控制器是 @MainActor 类，
/// 由锁保护的盒子在自身 deinit 统一 `removeObserver`，避免 Swift 6 在非隔离 deinit 访问主线程状态。
private final class ScreenShareObserverBag: @unchecked Sendable {
    private let lock = NSLock()
    private var removals: [() -> Void] = []

    func add(
        _ center: NotificationCenter,
        name: Notification.Name,
        object: Any? = nil,
        handler: @escaping @Sendable (Notification) -> Void
    ) {
        let token = center.addObserver(forName: name, object: object, queue: .main, using: handler)
        lock.withLock { removals.append { [center] in center.removeObserver(token) } }
    }

    func removeAll() {
        let actions = lock.withLock { () -> [() -> Void] in
            let current = removals
            removals.removeAll()
            return current
        }
        for remove in actions { remove() }
    }

    deinit { removeAll() }
}
#endif
