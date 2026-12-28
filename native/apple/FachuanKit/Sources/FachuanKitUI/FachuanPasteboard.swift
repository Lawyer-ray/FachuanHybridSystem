import Foundation
#if os(macOS)
import AppKit
#elseif os(iOS)
import UIKit
#endif

// MARK: - 敏感剪贴板防窃取（MAC-19）

/// 剪贴板内容敏感度分级。
public enum PasteboardSensitivity: Sendable, Equatable {
    /// 普通文本：仅在用户开启「免记入第三方剪贴板历史」时写隐形信标。
    case standard
    /// 案情敏感字段 / 脱敏前原文：强制写 nspasteboard.org 隐形信标，第三方历史工具应跳过。
    case sensitive
    /// 极高敏单次复制项（身份证号、和解底价等）：强制写隐形信标，并在 60 秒后（若未被覆盖）自动清空。
    case highlySensitive
}

/// 一次剪贴板写入的隐私动作计划（纯值，可单测钉住「敏感度 × 免记入历史开关」矩阵）。
public struct PasteboardWritePlan: Sendable, Equatable {
    /// 是否追加 `org.nspasteboard.ConcealedType` + `org.nspasteboard.TransientType` 隐形信标。
    public let writesConcealedMarkers: Bool
    /// 是否启动 60 秒自动清空倒计时（仅 `.highlySensitive`）。
    public let schedulesAutoClear: Bool

    public init(sensitivity: PasteboardSensitivity, respectHistoryOptOut: Bool) {
        writesConcealedMarkers = sensitivity != .standard || respectHistoryOptOut
        schedulesAutoClear = sensitivity == .highlySensitive
    }
}

/// 极高敏剪贴板条目自动清空的纯值判定：到点后只有剪贴板 `changeCount` 仍等于写入时快照才清空。
/// 若用户已复制别的内容（`changeCount` 变化），绝不误清用户的新内容。
public struct FachuanPasteboardAutoClear: Sendable, Equatable {
    /// 极高敏条目默认存活时长（秒）。
    public static let defaultLifetime: TimeInterval = 60

    /// 写入完成时记录的剪贴板 `changeCount`。
    public let changeCount: Int

    public init(changeCount: Int) {
        self.changeCount = changeCount
    }

    /// 到点判定：`currentChangeCount` 与写入快照一致才应清空。
    public func shouldClear(currentChangeCount: Int) -> Bool {
        currentChangeCount == changeCount
    }
}

/// 法穿统一本机剪贴板入口（MAC-19）：
/// - 敏感内容或用户开启「复制内容免记入第三方剪贴板历史」时，追加 nspasteboard.org 隐形信标
///   （`org.nspasteboard.ConcealedType` / `org.nspasteboard.TransientType`），让 Paste / Raycast / Alfred / Maccy
///   等剪贴板历史器跳过该条；
/// - `.highlySensitive` 额外启动 60 秒自动清空：只有 `changeCount` 未被覆盖才清空；
/// - iOS 侧敏感内容走 `setItems(..., options: [.localOnly: true])`，避免经通用剪贴板同步到其他设备。
@MainActor
public enum FachuanPasteboard {
    /// nspasteboard.org 约定的隐私类型名（跨端常量，写入与读取 helper 共用）。
    public static let concealedTypeName = "org.nspasteboard.ConcealedType"
    public static let transientTypeName = "org.nspasteboard.TransientType"

    /// 无设置上下文调用点（如 `fachuanCopy(_:)`）继承的全局开关镜像：
    /// 对应设置 → 通知与隐私 →「复制内容免记入第三方剪贴板历史」（默认开），由 App 层写入。
    public static var historyOptOutEnabled = true

    /// 读取 helper：粘贴板类型清单是否带 `ConcealedType` 隐形信标。
    public static func isMarkedConcealed(types: [String]) -> Bool {
        types.contains(concealedTypeName)
    }

    /// 复制文本统一入口。
    /// - Parameters:
    ///   - text: 待写入文本。
    ///   - sensitivity: 敏感度（默认 `.standard`）。
    ///   - respectHistoryOptOut: 是否遵守「免记入第三方剪贴板历史」opt-out；`true`（默认）时
    ///     即使 `.standard` 也写隐形信标，`false` 且 `.standard` 时保持普通复制。
    /// - Returns: 写入后的剪贴板 `changeCount`（用于随后判定自动清空）。
    @discardableResult
    public static func copy(
        _ text: String,
        sensitivity: PasteboardSensitivity = .standard,
        respectHistoryOptOut: Bool = true
    ) -> Int {
        let plan = PasteboardWritePlan(sensitivity: sensitivity, respectHistoryOptOut: respectHistoryOptOut)
        let changeCount: Int
        #if os(macOS)
        let pasteboard = NSPasteboard.general
        pasteboard.clearContents()
        pasteboard.setString(text, forType: .string)
        if plan.writesConcealedMarkers {
            pasteboard.setData(Data(), forType: NSPasteboard.PasteboardType(concealedTypeName))
            pasteboard.setData(Data(), forType: NSPasteboard.PasteboardType(transientTypeName))
        }
        changeCount = pasteboard.changeCount
        #elseif os(iOS)
        if plan.writesConcealedMarkers {
            UIPasteboard.general.setItems(
                [[UIPasteboard.typeAutomatic: text]],
                options: [.localOnly: true]
            )
        } else {
            UIPasteboard.general.string = text
        }
        changeCount = UIPasteboard.general.changeCount
        #else
        _ = text
        changeCount = 0
        #endif
        if plan.schedulesAutoClear {
            scheduleAutoClear(changeCount: changeCount)
        }
        return changeCount
    }

    /// 到点自动清空（可注入 `probe` / `clear`，便于单测用短延迟钉住「未覆盖才清空」）。
    @discardableResult
    public static func scheduleAutoClear(
        changeCount: Int,
        delay: TimeInterval = FachuanPasteboardAutoClear.defaultLifetime,
        probe: @escaping @MainActor @Sendable () -> Int,
        clear: @escaping @MainActor @Sendable () -> Void
    ) -> Task<Void, Never> {
        let rule = FachuanPasteboardAutoClear(changeCount: changeCount)
        return Task { @MainActor in
            try? await Task.sleep(for: .seconds(delay))
            guard !Task.isCancelled else { return }
            guard rule.shouldClear(currentChangeCount: probe()) else { return }
            clear()
        }
    }

    /// 系统剪贴板默认实现：60 秒（或注入延迟）后 changeCount 未变才清空。
    @discardableResult
    public static func scheduleAutoClear(
        changeCount: Int,
        delay: TimeInterval = FachuanPasteboardAutoClear.defaultLifetime
    ) -> Task<Void, Never> {
        scheduleAutoClear(
            changeCount: changeCount,
            delay: delay,
            probe: { systemChangeCount },
            clear: { clearSystemPasteboard() }
        )
    }

    /// 系统剪贴板当前 `changeCount`（写入后快照与单测校验共用）。
    public static var systemChangeCount: Int {
        #if os(macOS)
        return NSPasteboard.general.changeCount
        #elseif os(iOS)
        return UIPasteboard.general.changeCount
        #else
        return 0
        #endif
    }

    /// 清空系统剪贴板（极高敏自动清空与退登/隐私清理共用）。
    public static func clearSystemPasteboard() {
        #if os(macOS)
        NSPasteboard.general.clearContents()
        #elseif os(iOS)
        UIPasteboard.general.items = []
        #endif
    }
}

// MARK: - 屏幕共享隐身计划（MAC-19）

/// 屏幕共享隐身护盾的纯值计划（不依赖 AppKit，双端可编译、无宿主可单测）。
/// `Apps/macOS/ScreenShareStealthController` 负责把这里的决策落到 `NSWindow.sharingType`。
public enum ScreenShareStealthPlan {
    /// 窗口对屏幕捕获/录屏流的可见性语义。
    public enum WindowVisibility: Sendable, Equatable {
        /// 可被其他进程读取窗口内容（映射 `NSWindow.SharingType.readOnly`，AppKit 默认值）。
        case visible
        /// 从一切屏幕捕获/录屏合成帧中剔除（映射 `NSWindow.SharingType.none`）。
        case hidden

        /// `true` 表示窗口必须对屏幕捕获隐身（`sharingType` 应为 `.none`）。
        public var sharingTypeIsHidden: Bool { self == .hidden }
    }

    /// 系统通知横幅策略。
    public enum BannerPolicy: Sendable, Equatable {
        /// 正常弹出系统横幅。
        case allow
        /// 临时抑制系统横幅，防止通知内容在共享屏幕上泄露（改走窗内静默轻提示）。
        case suppress
    }

    /// 护盾生效的输入条件（全部由 App 层注入，不依赖 `SettingsStore` / `AppModel`）。
    public struct Conditions: Sendable, Equatable {
        public var isEnabled: Bool
        public var isPrivacyShielded: Bool
        public var isSignedOut: Bool
        public var isTerminating: Bool

        public init(
            isEnabled: Bool,
            isPrivacyShielded: Bool = false,
            isSignedOut: Bool = false,
            isTerminating: Bool = false
        ) {
            self.isEnabled = isEnabled
            self.isPrivacyShielded = isPrivacyShielded
            self.isSignedOut = isSignedOut
            self.isTerminating = isTerminating
        }
    }

    /// 护盾是否真正生效：开启且未被隐私锁 / 退登 / 退出阻断。
    public static func isActive(_ conditions: Conditions) -> Bool {
        conditions.isEnabled
            && !conditions.isPrivacyShielded
            && !conditions.isSignedOut
            && !conditions.isTerminating
    }

    /// 全窗口目标可见性：生效 → `.hidden`（`sharingType = .none`）；其余一律 `.visible`（按账本还原）。
    public static func windowVisibility(_ conditions: Conditions) -> WindowVisibility {
        isActive(conditions) ? .hidden : .visible
    }

    /// 是否必须还原全部窗口（关闭护盾 / 隐私锁 / 退登 / 退出）。
    public static func requiresRestore(_ conditions: Conditions) -> Bool {
        !isActive(conditions)
    }

    /// 系统通知横幅策略：护盾开关开启且未退出时抑制（隐私锁时仍保持抑制，避免锁屏态通知内容泄露）。
    public static func bannerPolicy(_ conditions: Conditions) -> BannerPolicy {
        (conditions.isEnabled && !conditions.isTerminating) ? .suppress : .allow
    }

    /// 给定窗口快照与账本，返回本次需要写入 `sharingType` 的窗口编号：
    /// - 目标 `.hidden`：按首次出现顺序去重，返回尚未隐身的有效窗口编号
    ///   （已隐身的窗口不重复写 WindowServer，也不覆盖它原本的 prior 存档；编号 0 表示窗口设备尚未上屏，
    ///   上屏后随窗口通知以有效编号补齐）；
    /// - 目标 `.visible`：返回账本中所有待还原的窗口编号（升序；未触碰过的窗口绝不擅改）；
    /// - 不按可见性过滤：隐藏 / 最小化 / sheet / popover / 宿主窗随时可能上屏，必须无死角覆盖。
    public static func windowNumbersNeedingWrite(
        targetVisibility: WindowVisibility,
        snapshots: [WindowCaptureSnapshot],
        ledger: ScreenShareStealthLedger
    ) -> [Int] {
        switch targetVisibility {
        case .hidden:
            var seen = Set<Int>()
            var numbers: [Int] = []
            for snapshot in snapshots where snapshot.windowNumber > 0 && !snapshot.isHiddenFromCapture {
                if seen.insert(snapshot.windowNumber).inserted {
                    numbers.append(snapshot.windowNumber)
                }
            }
            return numbers
        case .visible:
            return ledger.priorSharingByWindow.keys.sorted()
        }
    }
}

/// 单个窗口的纯值快照：控制器把 `NSWindow` 映射成它交给 `ScreenShareStealthPlan`。
public struct WindowCaptureSnapshot: Sendable, Equatable {
    /// `NSWindow.windowNumber`。
    public let windowNumber: Int
    /// 当前是否已对屏幕捕获隐身（`window.sharingType == .none`）。
    public let isHiddenFromCapture: Bool

    public init(windowNumber: Int, isHiddenFromCapture: Bool) {
        self.windowNumber = windowNumber
        self.isHiddenFromCapture = isHiddenFromCapture
    }
}

/// 屏幕共享隐身账本（纯值）：按 `windowNumber` 记录每个被护盾改写过的窗口在改写前的 `sharingType`，
/// 还原时按最早存档恢复（AppKit 默认 `.readOnly`）；关窗 / 编号复用后经 `takeRestoreTarget` / `prune` 销账。
public struct ScreenShareStealthLedger: Sendable, Equatable {
    /// 窗口共享类型的纯值表示（对应 AppKit `NSWindowSharingType` 原始值；已废弃的 `.readWrite` 按 `.readOnly` 处理）。
    public enum SharingKind: UInt, Sendable, Equatable {
        case none = 0
        case readOnly = 1

        /// 映射回窗口可见性语义。
        public var windowVisibility: ScreenShareStealthPlan.WindowVisibility {
            self == .none ? .hidden : .visible
        }
    }

    /// `windowNumber` → 护盾改写前的 `sharingType`。
    public private(set) var priorSharingByWindow: [Int: SharingKind] = [:]

    public init() {}

    /// 首次触达某窗口时存档改写前的 `sharingType`；重复调用保留最早存档（幂等，不覆盖 prior）。
    @discardableResult
    public mutating func recordPriorIfNeeded(windowNumber: Int, current: SharingKind) -> SharingKind {
        if let existing = priorSharingByWindow[windowNumber] { return existing }
        priorSharingByWindow[windowNumber] = current
        return current
    }

    /// 还原某窗口时取出应恢复的 `sharingType` 并销账；不在册返回 `nil`（无需动作）。
    public mutating func takeRestoreTarget(windowNumber: Int) -> SharingKind? {
        priorSharingByWindow.removeValue(forKey: windowNumber)
    }

    /// 清理已不存在窗口的存档，防止 `windowNumber` 复用串账；返回被移出的存档供调用方按需还原本机弱引用窗口。
    @discardableResult
    public mutating func prune(keeping windowNumbers: Set<Int>) -> [Int: SharingKind] {
        let stale = priorSharingByWindow.filter { !windowNumbers.contains($0.key) }
        for number in stale.keys {
            priorSharingByWindow.removeValue(forKey: number)
        }
        return stale
    }

    /// 在册窗口数（单测断言用）。
    public var trackedWindowCount: Int { priorSharingByWindow.count }
}
