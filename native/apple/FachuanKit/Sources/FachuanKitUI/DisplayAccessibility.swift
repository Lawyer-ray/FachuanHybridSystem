// 系统外观 / 辅助显示开关的统一入口（Wave 2 · W23-02）。
// 只收拢「读什么、听什么通知、映射到哪个外观名」三件事；具体 token 仍在 Theme.swift。
import SwiftUI
#if os(macOS)
import AppKit
import Combine
#endif

/// 系统辅助显示开关的统一快照：把 Increase Contrast / Reduce Transparency /
/// Differentiate Without Color 收拢成一个可注入的值，渲染函数接收它后成为可用纯值单测的纯函数。
/// SwiftUI 侧优先读环境键（`\.colorSchemeContrast` / `\.accessibilityReduceTransparency`），
/// AppKit 侧读 `NSWorkspace.shared`。
public struct DisplayAccessibilityOptions: Equatable, Sendable {
    public var increaseContrast: Bool
    public var reduceTransparency: Bool
    public var differentiateWithoutColor: Bool

    public init(
        increaseContrast: Bool = false,
        reduceTransparency: Bool = false,
        differentiateWithoutColor: Bool = false
    ) {
        self.increaseContrast = increaseContrast
        self.reduceTransparency = reduceTransparency
        self.differentiateWithoutColor = differentiateWithoutColor
    }

    /// 当前系统设置（iOS 无对应系统开关，恒为 false）。
    public static var current: Self {
        #if os(macOS)
        let workspace = NSWorkspace.shared
        return Self(
            increaseContrast: workspace.accessibilityDisplayShouldIncreaseContrast,
            reduceTransparency: workspace.accessibilityDisplayShouldReduceTransparency,
            differentiateWithoutColor: workspace.accessibilityDisplayShouldDifferentiateWithoutColor
        )
        #else
        return Self()
        #endif
    }

    #if os(macOS)
    /// 任意一项辅助显示设置变化时由 workspace 发出（公开通知，不用私有名）。
    public static let didChangeNotification = NSWorkspace.accessibilityDisplayOptionsDidChangeNotification
    #endif
}

public extension View {
    /// 辅助显示开关变化时回调（目前只在 macOS 有系统通知；iOS 是空操作）。
    @ViewBuilder
    func onDisplayAccessibilityOptionsChange(perform action: @escaping () -> Void) -> some View {
        #if os(macOS)
        // NSWorkspace 把通知发到自己的 notificationCenter，不是 .default——订阅错中心会永远收不到。
        onReceive(NSWorkspace.shared.notificationCenter.publisher(for: DisplayAccessibilityOptions.didChangeNotification)) { _ in
            action()
        }
        #else
        self
        #endif
    }
}

/// 手动浅/深覆盖的外观名映射（W23-02 实践 3）：高对比度开关开启时保留
/// `.accessibilityHighContrast*` 变体，而不是写死 `.aqua` / `.darkAqua`。纯函数，便于单测。
public enum FachuanSystemAppearance {
    #if os(macOS)
    /// - Parameter setting: `SettingsStore.appearance` 的原始值："system" / "light" / "dark"。
    /// - Returns: 需要设到 `NSApp.appearance` 的外观名；`nil` 表示跟随系统。
    public static func name(for setting: String, increaseContrast: Bool) -> NSAppearance.Name? {
        switch setting {
        case "light":
            return increaseContrast ? .accessibilityHighContrastAqua : .aqua
        case "dark":
            return increaseContrast ? .accessibilityHighContrastDarkAqua : .darkAqua
        default:
            return nil
        }
    }
    #endif
}

#if os(macOS)
/// 系统强调色策略（W23-02 实践 4）：
/// - 原生控件（Toggle / Picker / 列表选中 / NSTextView 选区）永远保留系统强调色，本仓不覆盖 `selectedTextAttributes`；
/// - 品牌自绘按钮 / 选中条统一走 `FachuanColor.primary`（或 status* 语义色），不读 `controlAccentColor`；
/// - 若自绘 chrome 需要跟随系统强调色，用下面的 `FachuanSystemAccent.resolvedColor`，并在收到公开通知
///   `NSColor.systemColorsDidChangeNotification` 后重新解析。
public enum FachuanSystemAccent {
    /// 解析到 sRGB 的系统强调色。`controlAccentColor` 的色空间随系统变化（不能假设是 sRGB），
    /// 且要在当前绘制外观里解析（`performAsCurrentDrawingAppearance`）。
    public static func resolvedColor(for appearance: NSAppearance? = nil) -> NSColor {
        let accent = NSColor.controlAccentColor
        var resolved = accent
        let resolve = { resolved = accent.usingColorSpace(.sRGB) ?? accent }
        if let appearance {
            appearance.performAsCurrentDrawingAppearance(resolve)
        } else {
            resolve()
        }
        return resolved
    }

    /// 系统强调色变化时由系统发出的公开通知（不要用私有名 `AppleColorPreferencesChangedNotification`）。
    public static let didChangeNotification = NSColor.systemColorsDidChangeNotification
}
#endif
