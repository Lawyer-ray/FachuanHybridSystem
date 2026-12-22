// 设计令牌：映射 frontend/DESIGN.md 与 frontend/src/index.css（:root / .dark）。
// 字号 8 档、圆角 5 档为封闭集合，不得新增。
import SwiftUI

// MARK: - Typography (8 档：10/11/12/13/14/18/21/26，支持 Dynamic Type 等比缩放)

public enum FachuanTypeStyle: Sendable {
    case micro, meta, small, body, lead, title, display, hero

    public var baseSize: CGFloat {
        switch self {
        case .micro: return 10
        case .meta: return 11
        case .small: return 12
        case .body: return 13
        case .lead: return 14
        case .title: return 18
        case .display: return 21
        case .hero: return 26
        }
    }

    public var weight: Font.Weight {
        switch self {
        case .micro, .meta, .small, .body: return .regular
        case .lead: return .medium
        case .title, .display: return .semibold
        case .hero: return .bold
        }
    }

    public var textStyle: Font.TextStyle {
        switch self {
        case .micro, .meta: return .caption2
        case .small: return .caption
        case .body: return .callout
        case .lead: return .body
        case .title: return .title3
        case .display: return .title2
        case .hero: return .title
        }
    }
}

public enum FachuanType {
    public static let micro = Font.system(size: 10, weight: .regular)
    public static let meta = Font.system(size: 11, weight: .regular)
    public static let small = Font.system(size: 12, weight: .regular)
    public static let body = Font.system(size: 13, weight: .regular)
    public static let lead = Font.system(size: 14, weight: .medium)
    public static let title = Font.system(size: 18, weight: .semibold)
    public static let display = Font.system(size: 21, weight: .semibold)
    public static let hero = Font.system(size: 26, weight: .bold)

    /// 供真实 Dynamic Type 缩放使用（配合 `.fachuanFont(.body)` 修饰器）。
    public static func scaled(_ style: FachuanTypeStyle, scale: CGFloat) -> Font {
        Font.system(size: (style.baseSize * scale).rounded(), weight: style.weight)
    }
}

/// 真正随系统 Dynamic Type 缩放的字号修饰器（修正固定 `Font.system(size:)` 不响应辅助功能字号的问题）。
public struct FachuanScaledFontModifier: ViewModifier {
    private let style: FachuanTypeStyle
    private let weightOverride: Font.Weight?
    @ScaledMetric private var scaledSize: CGFloat

    public init(style: FachuanTypeStyle, weight: Font.Weight? = nil) {
        self.style = style
        self.weightOverride = weight
        _scaledSize = ScaledMetric(wrappedValue: style.baseSize, relativeTo: style.textStyle)
    }

    public func body(content: Content) -> some View {
        let clamped = min(max(scaledSize, style.baseSize * 0.85), style.baseSize * 1.65)
        content.font(.system(size: clamped, weight: weightOverride ?? style.weight))
    }
}

public extension View {
    func fachuanFont(_ style: FachuanTypeStyle, weight: Font.Weight? = nil) -> some View {
        modifier(FachuanScaledFontModifier(style: style, weight: weight))
    }
}

/// 平台自适应原生材质（macOS 侧栏/浮窗支持 Vibrancy 磨砂，iOS 保持干净语义色）。
public enum FachuanMaterial {
    @ViewBuilder
    public static func sidebarBackground() -> some View {
        #if os(macOS)
        ZStack {
            Rectangle().fill(.ultraThinMaterial)
            FachuanColor.sidebar.opacity(0.72)
        }
        #else
        FachuanColor.sidebar
        #endif
    }
}

// MARK: - Radius (5 档：4/6/8/12/999)

public enum FachuanRadius {
    public static let tag: CGFloat = 4
    public static let ctl: CGFloat = 6
    public static let card: CGFloat = 8
    public static let panel: CGFloat = 12
    public static let pill: CGFloat = 999
}

// MARK: - Spacing (4 的倍数：4/8/12/16/24/32)

public enum FachuanSpacing {
    public static let xs: CGFloat = 4
    public static let sm: CGFloat = 8
    public static let md: CGFloat = 12
    public static let lg: CGFloat = 16
    public static let xl: CGFloat = 24
    public static let xxl: CGFloat = 32
}

// MARK: - Dynamic color plumbing

#if os(iOS)
import UIKit

private func fachuanComponents(_ hex: UInt32) -> (CGFloat, CGFloat, CGFloat) {
    (
        CGFloat((hex >> 16) & 0xFF) / 255,
        CGFloat((hex >> 8) & 0xFF) / 255,
        CGFloat(hex & 0xFF) / 255
    )
}

private func fachuanDynamic(_ light: UInt32, _ dark: UInt32) -> Color {
    let lightValue = fachuanComponents(light)
    let darkValue = fachuanComponents(dark)
    return Color(uiColor: UIColor { traits in
        let c = traits.userInterfaceStyle == .dark ? darkValue : lightValue
        return UIColor(red: c.0, green: c.1, blue: c.2, alpha: 1)
    })
}
#else
import AppKit

private func fachuanComponents(_ hex: UInt32) -> (CGFloat, CGFloat, CGFloat) {
    (
        CGFloat((hex >> 16) & 0xFF) / 255,
        CGFloat((hex >> 8) & 0xFF) / 255,
        CGFloat(hex & 0xFF) / 255
    )
}

private func fachuanDynamic(_ light: UInt32, _ dark: UInt32) -> Color {
    let lightValue = fachuanComponents(light)
    let darkValue = fachuanComponents(dark)
    return Color(nsColor: NSColor(name: nil) { appearance in
        let isDark = appearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua
        let c = isDark ? darkValue : lightValue
        return NSColor(srgbRed: c.0, green: c.1, blue: c.2, alpha: 1)
    })
}
#endif

// MARK: - Semantic colors (亮/暗两套)

public enum FachuanColor {
    // 基础语义令牌
    public static let background = fachuanDynamic(0xFAFAFA, 0x17171B)
    public static let foreground = fachuanDynamic(0x18181B, 0xECECF0)
    public static let card = fachuanDynamic(0xFFFFFF, 0x212126)
    public static let cardForeground = fachuanDynamic(0x18181B, 0xECECF0)
    public static let muted = fachuanDynamic(0xF4F4F5, 0x26262B)
    public static let mutedForeground = fachuanDynamic(0x71717A, 0x8C8C96)
    public static let border = fachuanDynamic(0xE4E4E7, 0x3A3A42)
    public static let borderLight = fachuanDynamic(0xF4F4F5, 0x26262B)
    // 侧栏略深于主画布（亮）/ 更暗（暗），对齐 Claude / Codex；选中与悬停再深一档。
    public static let sidebar = fachuanDynamic(0xF6F6F7, 0x141417)
    public static let sidebarHover = fachuanDynamic(0xECECEE, 0x1F1F24)
    public static let sidebarActive = fachuanDynamic(0xE6E6E9, 0x2C2C32)
    public static let primary = fachuanDynamic(0x18181B, 0xECECF0)
    public static let primaryForeground = fachuanDynamic(0xFFFFFF, 0x111114)
    public static let secondary = fachuanDynamic(0xF4F4F5, 0x26262B)
    public static let destructive = fachuanDynamic(0xEF4444, 0xE05A5A)

    // 原生登录：呼应图标的深紫底，输入焦点和主操作共用一组色相。
    static let loginAction = fachuanDynamic(0x321E4B, 0x68499C)
    static let loginFocus = fachuanDynamic(0x744BA1, 0xBF9BEC)

    // 状态五色：主色 / 浅背景 / 文字档
    public static let statusGreen = fachuanDynamic(0x22C55E, 0x22C55E)
    public static let statusGreenBg = fachuanDynamic(0xF0FDF4, 0x1C3527)
    public static let statusGreenFg = fachuanDynamic(0x15803D, 0x4ADE80)

    public static let statusYellow = fachuanDynamic(0xEAB308, 0xEAB308)
    public static let statusYellowBg = fachuanDynamic(0xFEFCE8, 0x35301B)
    public static let statusYellowFg = fachuanDynamic(0xA16207, 0xFACC15)

    public static let statusRed = fachuanDynamic(0xEF4444, 0xEF4444)
    public static let statusRedBg = fachuanDynamic(0xFEF2F2, 0x38201F)
    public static let statusRedFg = fachuanDynamic(0xB91C1C, 0xF87171)

    public static let statusBlue = fachuanDynamic(0x2563EB, 0x2563EB)
    public static let statusBlueBg = fachuanDynamic(0xEFF6FF, 0x1E2940)
    public static let statusBlueFg = fachuanDynamic(0x1D4ED8, 0x60A5FA)

    public static let statusPurple = fachuanDynamic(0x7C3AED, 0x7C3AED)
    public static let statusPurpleBg = fachuanDynamic(0xF3E8FF, 0x2C2242)
    public static let statusPurpleFg = fachuanDynamic(0x6D28D9, 0xC084FC)
}

#Preview("Theme tokens") {
    VStack(alignment: .leading, spacing: FachuanSpacing.md) {
        Text("法穿 Bot").font(FachuanType.title).foregroundStyle(FachuanColor.foreground)
        Text("正文 body 13").font(FachuanType.body)
        HStack(spacing: FachuanSpacing.sm) {
            Text("低风险").font(FachuanType.micro).foregroundStyle(FachuanColor.statusBlueFg)
                .padding(.horizontal, 8).padding(.vertical, 2)
                .background(FachuanColor.statusBlueBg, in: Capsule())
            Text("高风险").font(FachuanType.micro).foregroundStyle(FachuanColor.statusRedFg)
                .padding(.horizontal, 8).padding(.vertical, 2)
                .background(FachuanColor.statusRedBg, in: Capsule())
        }
    }
    .padding()
    .background(FachuanColor.background)
}
