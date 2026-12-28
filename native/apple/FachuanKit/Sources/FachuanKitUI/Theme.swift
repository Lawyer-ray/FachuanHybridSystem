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

    /// 分角色缩放曲线：正文/说明类线性放大保证可读性；展示型大标题阻尼，
    /// 避免 160% 时首页问候/文档标题等整棵等比 1.6 硬放大显得笨重。
    public var scaleRole: FachuanTypeScaleRole {
        switch self {
        case .micro, .meta, .small, .body, .lead: return .readable
        case .title, .display, .hero: return .headline
        }
    }
}

/// 字号缩放角色：`readable` 线性到 1.6；`headline` 阻尼（仅取线性增量的 42%）。
public enum FachuanTypeScaleRole: Sendable {
    case readable
    case headline
}

/// 分角色字号缩放纯函数（Theme / Markdown builder / 单测共用）。
public enum FachuanTypeScaleCurve {
    /// 大标题类阻尼系数：`base + (base*scale - base) * headlineDamping`。
    /// 1.6 时：hero 26 → 33、display 21 → 26、title 18 → 23（线性本会是 42/34/29）；
    /// 同时保住 Markdown h1(23) > h2(22) > body(21) 的层级。
    public static let headlineDamping: CGFloat = 0.42

    /// 非样式入口（Markdown 标题 18 等）按基准字号推断角色：>=18 视作标题类。
    public static func role(forBaseSize baseSize: CGFloat) -> FachuanTypeScaleRole {
        baseSize >= FachuanTypeStyle.title.baseSize ? .headline : .readable
    }

    public static func resolved(
        baseSize: CGFloat,
        scale: CGFloat,
        role: FachuanTypeScaleRole
    ) -> CGFloat {
        let linear = baseSize * scale
        switch role {
        case .readable:
            return linear.rounded()
        case .headline:
            let damped = baseSize + (linear - baseSize) * headlineDamping
            return damped.rounded()
        }
    }
}

/// 布局几何（行高/内边距/按钮尺寸）随界面字号的小步放大曲线：
/// 1.0 恒为 1.0，1.6 最多 ×1.25——文字变大但不把信息密度拉垮。
public enum FachuanGeometryScale {
    public static let maximum: CGFloat = 1.25
    public static let damping: CGFloat = 0.45

    public static func resolved(_ textScale: CGFloat) -> CGFloat {
        let applied = textScale.isFinite ? FachuanTextScale.clamped(textScale) : FachuanTextScale.defaultValue
        guard applied > 1 else { return 1 }
        return min(maximum, 1 + (applied - 1) * damping)
    }

    public static func scaled(_ base: CGFloat, textScale: CGFloat) -> CGFloat {
        guard base.isFinite else { return base }
        return base * resolved(textScale)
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

    /// 字号倍率纯函数：`textScale == 1.0` 原样返回 baseSize（保住 12.5pt 等非整数基准的既有视觉），
    /// 其他倍率按分角色曲线取整：正文/说明线性，标题类（base >= 18）阻尼；NaN/非有限值回退 1.0。
    public static func scaledSize(
        baseSize: CGFloat,
        textScale: CGFloat = FachuanTextScale.defaultValue
    ) -> CGFloat {
        let applied = textScale.isFinite ? textScale : FachuanTextScale.defaultValue
        if abs(applied - FachuanTextScale.defaultValue) < 0.0001 { return baseSize }
        return FachuanTypeScaleCurve.resolved(
            baseSize: baseSize,
            scale: applied,
            role: FachuanTypeScaleCurve.role(forBaseSize: baseSize)
        )
    }

    public static func scaledSize(
        _ style: FachuanTypeStyle,
        textScale: CGFloat = FachuanTextScale.defaultValue
    ) -> CGFloat {
        let applied = textScale.isFinite ? textScale : FachuanTextScale.defaultValue
        if abs(applied - FachuanTextScale.defaultValue) < 0.0001 { return style.baseSize }
        return FachuanTypeScaleCurve.resolved(
            baseSize: style.baseSize,
            scale: applied,
            role: style.scaleRole
        )
    }

    /// 非 View 路径（NSFont / headingFont / 缓存键）与单测用；默认 `textScale == 1.0` 时与上方 8 个静态令牌同值。
    public static func font(
        _ style: FachuanTypeStyle,
        weight: Font.Weight? = nil,
        design: Font.Design = .default,
        textScale: CGFloat = FachuanTextScale.defaultValue
    ) -> Font {
        let size = scaledSize(style, textScale: textScale)
        return Font.system(size: size, weight: weight ?? style.weight, design: design)
    }

    /// 供真实 Dynamic Type 缩放使用（配合 `.fachuanFont(.body)` 修饰器）。
    public static func scaled(_ style: FachuanTypeStyle, scale: CGFloat) -> Font {
        font(style, textScale: scale)
    }
}

// MARK: - 应用内字号倍率（B0：默认 1.0 与现状一致；1.0 落在 0.1 步进网格上）

public enum FachuanTextScale {
    public static let defaultValue: CGFloat = 1.0
    /// 用户可调区间：下限 0.9 保住 `micro=10pt` 不跌破 HIG macOS 最小 10pt。
    public static let range: ClosedRange<CGFloat> = 0.9...1.6
    /// 防御性 clamp（吸收越界持久化值 / NaN / iOS 系统 Dynamic Type 叠加）。
    public static let clampRange: ClosedRange<CGFloat> = 0.85...1.65
    public static let step: CGFloat = 0.1

    public static func clamped(_ value: CGFloat) -> CGFloat {
        guard value.isFinite else { return defaultValue }
        return min(max(value, clampRange.lowerBound), clampRange.upperBound)
    }

    public static func stepped(_ value: CGFloat, by delta: CGFloat) -> CGFloat {
        let snapped = ((value + delta) / step).rounded() * step
        return min(max(snapped, range.lowerBound), range.upperBound)
    }

    public static func percent(_ value: CGFloat) -> Int {
        Int((value * 100).rounded())
    }

    public static func isDefault(_ value: CGFloat) -> Bool {
        abs(value - defaultValue) < 0.001
    }
}

private struct FachuanTextScaleKey: EnvironmentKey {
    static let defaultValue: CGFloat = FachuanTextScale.defaultValue
}

public extension EnvironmentValues {
    /// 应用内字号乘数（`FachuanKitUI` 是独立 SwiftPM 包，不依赖 App 层 `SettingsStore`；由 App 根注入）。
    var fachuanTextScale: CGFloat {
        get { self[FachuanTextScaleKey.self] }
        set { self[FachuanTextScaleKey.self] = newValue }
    }
}

public extension View {
    func fachuanTextScale(_ scale: CGFloat) -> some View {
        environment(\.fachuanTextScale, FachuanTextScale.clamped(scale))
    }
}

/// 真正随系统 Dynamic Type 缩放的字号修饰器（修正固定 `Font.system(size:)` 不响应辅助功能字号的问题）。
/// 应用内乘数来自环境 `\.fachuanTextScale`（默认 1.0）；clamp 锚在 `scaledSize` 上，
/// 保留 iOS 辅助功能字号的系统放大，同时把应用内倍率限制在 `FachuanTextScale.clampRange`。
public struct FachuanScaledFontModifier: ViewModifier {
    private let style: FachuanTypeStyle
    private let weightOverride: Font.Weight?
    private let design: Font.Design
    @ScaledMetric private var dynamicBaseSize: CGFloat
    @Environment(\.fachuanTextScale) private var textScale

    public init(style: FachuanTypeStyle, weight: Font.Weight? = nil, design: Font.Design = .default) {
        self.style = style
        self.weightOverride = weight
        self.design = design
        _dynamicBaseSize = ScaledMetric(wrappedValue: style.baseSize, relativeTo: style.textStyle)
    }

    public func body(content: Content) -> some View {
        let applied = textScale.isFinite ? textScale : FachuanTextScale.defaultValue
        let clampedApplied = min(max(applied, FachuanTextScale.clampRange.lowerBound), FachuanTextScale.clampRange.upperBound)
        // 系统 Dynamic Type 的缩放比例叠到应用倍率上，再统一走分角色曲线
        // （1.0 且系统默认时精确等于 baseSize；大标题 1.6 走阻尼）。
        let systemRatio = style.baseSize > 0 && dynamicBaseSize.isFinite ? dynamicBaseSize / style.baseSize : 1
        let combined = systemRatio.isFinite ? clampedApplied * systemRatio : clampedApplied
        let size = FachuanType.scaledSize(style, textScale: combined)
        content.font(.system(size: size, weight: weightOverride ?? style.weight, design: design))
    }
}

public extension View {
    func fachuanFont(_ style: FachuanTypeStyle, weight: Font.Weight? = nil, design: Font.Design = .default) -> some View {
        modifier(FachuanScaledFontModifier(style: style, weight: weight, design: design))
    }
}

/// 浮窗/侧栏 chrome 的纯值决策（W23-02 实践 5）：显式接收「降低透明度 × 增强对比度」两档，可单测。
public struct FachuanChromePlan: Equatable, Sendable {
    /// true = 用系统材质（磨砂）；false = 退回不透明实色（Reduce Transparency 兜底）。
    public let usesMaterial: Bool
    public let borderWidth: CGFloat
    public let borderOpacity: Double
    /// true = 描边改用过 SC 1.4.11 的 `borderStrong`（不再叠 0.8 alpha）。
    public let usesStrongBorder: Bool

    public init(usesMaterial: Bool, borderWidth: CGFloat, borderOpacity: Double, usesStrongBorder: Bool) {
        self.usesMaterial = usesMaterial
        self.borderWidth = borderWidth
        self.borderOpacity = borderOpacity
        self.usesStrongBorder = usesStrongBorder
    }
}

/// 平台自适应原生材质（macOS 侧栏/浮窗支持 Vibrancy 磨砂，iOS 保持干净语义色）。
public enum FachuanMaterial {
    /// Reduce Transparency 开启时退回不透明实色（`.ultraThinMaterial` 上的 0.72 叠色必须自己兜底）。
    @ViewBuilder
    public static func sidebarBackground(reduceTransparency: Bool = false) -> some View {
        #if os(macOS)
        if reduceTransparency {
            FachuanColor.sidebar
        } else {
            ZStack {
                Rectangle().fill(.ultraThinMaterial)
                FachuanColor.sidebar.opacity(0.72)
            }
        }
        #else
        FachuanColor.sidebar
        #endif
    }

    /// 浮窗材质/描边决策（QuickAsk 等）：降低透明度 → 实色；增强对比度 → 加粗描边 + 过检强描边。
    public static func panelChrome(reduceTransparency: Bool, increaseContrast: Bool) -> FachuanChromePlan {
        FachuanChromePlan(
            usesMaterial: !reduceTransparency,
            borderWidth: increaseContrast ? 1.5 : 1,
            borderOpacity: increaseContrast ? 1.0 : 0.8,
            usesStrongBorder: increaseContrast
        )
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

/// 动态色解析决策（纯值，可单测）：把系统外观归约为「深/浅 × 普通/高对比」四象限，
/// 对应 `FachuanHexPair.hex(isDark:isHighContrast:)` 选出的 hex。
/// - macOS：`NSAppearance.bestMatch(from:)` 的候选把 `accessibilityHighContrast*` 放在普通变体之前；
///   同时参考 `NSWorkspace.accessibilityDisplayShouldIncreaseContrast`，因为显式设置
///   `NSApp.appearance = NSAppearance(named: .accessibilityHighContrastAqua)` 在部分系统上会折叠成普通 aqua 名。
/// - iOS：`UITraitCollection.accessibilityContrast == .high`。
struct FachuanContrastDecision: Equatable, Sendable {
    let isDark: Bool
    let isHighContrast: Bool

    static func resolve(isDark: Bool, isHighContrast: Bool) -> FachuanContrastDecision {
        FachuanContrastDecision(isDark: isDark, isHighContrast: isHighContrast)
    }

    /// iOS `UIColor` trait 映射。
    static func iOS(userInterfaceStyleIsDark: Bool, accessibilityContrastIsHigh: Bool) -> FachuanContrastDecision {
        resolve(isDark: userInterfaceStyleIsDark, isHighContrast: accessibilityContrastIsHigh)
    }

    #if os(macOS)
    /// 交给 `NSAppearance.bestMatch(from:)` 的候选顺序：高对比变体必须排在普通变体之前。
    static let macOSAppearanceCandidates: [NSAppearance.Name] = [
        .accessibilityHighContrastDarkAqua,
        .accessibilityHighContrastAqua,
        .accessibilityHighContrastVibrantDark,
        .accessibilityHighContrastVibrantLight,
        .darkAqua,
        .aqua,
        .vibrantDark,
        .vibrantLight,
    ]

    private static let highContrastNames: Set<NSAppearance.Name> = [
        .accessibilityHighContrastAqua,
        .accessibilityHighContrastDarkAqua,
        .accessibilityHighContrastVibrantLight,
        .accessibilityHighContrastVibrantDark,
    ]

    private static let darkNames: Set<NSAppearance.Name> = [
        .darkAqua,
        .accessibilityHighContrastDarkAqua,
        .vibrantDark,
        .accessibilityHighContrastVibrantDark,
    ]

    /// macOS 外观判定：优先信 `bestMatch`（系统开启 Increase Contrast 时返回 HC 变体）；
    /// 名字集合兜底 + 原始名子串兜底（`HighContrast` / `Dark`）；`systemIncreaseContrast`
    /// 兜底「系统已开启增强对比度，但当前 composite 外观名被折叠成 aqua/darkAqua」的情况。
    static func macOS(
        appearanceName: NSAppearance.Name,
        bestMatch: NSAppearance.Name?,
        systemIncreaseContrast: Bool
    ) -> FachuanContrastDecision {
        let matched = bestMatch ?? appearanceName
        let isHighContrast = systemIncreaseContrast
            || highContrastNames.contains(matched)
            || highContrastNames.contains(appearanceName)
            || appearanceName.rawValue.contains("HighContrast")
        let isDark = darkNames.contains(matched)
            || darkNames.contains(appearanceName)
            || appearanceName.rawValue.contains("Dark")
        return FachuanContrastDecision(isDark: isDark, isHighContrast: isHighContrast)
    }
    #endif
}

#if os(iOS)
import UIKit

private func fachuanComponents(_ hex: UInt32) -> (CGFloat, CGFloat, CGFloat) {
    (
        CGFloat((hex >> 16) & 0xFF) / 255,
        CGFloat((hex >> 8) & 0xFF) / 255,
        CGFloat(hex & 0xFF) / 255
    )
}

private func fachuanDynamic(_ pair: FachuanHexPair) -> Color {
    return Color(uiColor: UIColor { traits in
        let decision = FachuanContrastDecision.iOS(
            userInterfaceStyleIsDark: traits.userInterfaceStyle == .dark,
            accessibilityContrastIsHigh: traits.accessibilityContrast == .high
        )
        let c = fachuanComponents(pair.hex(isDark: decision.isDark, isHighContrast: decision.isHighContrast))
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

private func fachuanDynamic(_ pair: FachuanHexPair) -> Color {
    return Color(nsColor: NSColor(name: nil) { appearance in
        let decision = FachuanContrastDecision.macOS(
            appearanceName: appearance.name,
            bestMatch: appearance.bestMatch(from: FachuanContrastDecision.macOSAppearanceCandidates),
            systemIncreaseContrast: NSWorkspace.shared.accessibilityDisplayShouldIncreaseContrast
        )
        let c = fachuanComponents(pair.hex(isDark: decision.isDark, isHighContrast: decision.isHighContrast))
        return NSColor(srgbRed: c.0, green: c.1, blue: c.2, alpha: 1)
    })
}
#endif

// MARK: - Contrast seam（WCAG 对比度门禁的唯一真源）

/// 一枚语义色的「浅色 / 深色」hex 对，外加可选的高对比度（Increase Contrast）覆盖值。
/// 单测断言这份值、`FachuanColor` 也引用这份值，保证「测的值 == 渲染的值」。
/// 高对比覆盖值为 nil 时沿用普通 light/dark（不改变任何普通模式色值）。
struct FachuanHexPair: Sendable, Equatable {
    let light: UInt32
    let dark: UInt32
    let highContrastLight: UInt32?
    let highContrastDark: UInt32?

    init(
        light: UInt32,
        dark: UInt32,
        highContrastLight: UInt32? = nil,
        highContrastDark: UInt32? = nil
    ) {
        self.light = light
        self.dark = dark
        self.highContrastLight = highContrastLight
        self.highContrastDark = highContrastDark
    }

    /// 按「深/浅 × 普通/高对比」取 hex；高对比未覆盖时回退普通值。
    func hex(isDark: Bool, isHighContrast: Bool = false) -> UInt32 {
        switch (isDark, isHighContrast) {
        case (false, false): return light
        case (true, false): return dark
        case (false, true): return highContrastLight ?? light
        case (true, true): return highContrastDark ?? dark
        }
    }
}

/// WCAG 2.1 相对亮度 / 对比度（零依赖）。
/// 公式：https://www.w3.org/TR/WCAG21/#dfn-relative-luminance
enum WCAGContrast {
    /// SC 1.4.3 AA 正文阈值；仓内字号 10–14pt 全属小字，不能吃 large-text 的 3:1。
    static let textThreshold = 4.5
    /// SC 1.4.11 非文本（控件描边/图形）阈值。
    static let nonTextThreshold = 3.0

    static func linearize(_ channel: UInt32) -> Double {
        let v = Double(channel) / 255.0
        return v <= 0.04045 ? v / 12.92 : pow((v + 0.055) / 1.055, 2.4)
    }

    static func luminance(_ hex: UInt32) -> Double {
        0.2126 * linearize((hex >> 16) & 0xFF)
            + 0.7152 * linearize((hex >> 8) & 0xFF)
            + 0.0722 * linearize(hex & 0xFF)
    }

    static func ratio(_ a: UInt32, _ b: UInt32) -> Double {
        let (la, lb) = (luminance(a), luminance(b))
        return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)
    }
}

/// 语义色 hex 表（唯一真源）。改色只改这里，`FachuanColor` 与单测自动同步。
enum FachuanPalette {
    // 表面（克制精致的 macOS 层次：侧栏微冷灰 < 主画布纯净白 < 卡片纯白浮层）
    // 高对比度不覆盖表面：现有表面已贴近白/黑（foreground 纯黑/纯白后 14–21:1），
    // 避免增强对比度时出现大面积纯黑/纯白刺眼块。
    static let background = FachuanHexPair(light: 0xFCFCFD, dark: 0x17171B)
    static let card = FachuanHexPair(light: 0xFFFFFF, dark: 0x202026)
    static let muted = FachuanHexPair(light: 0xF4F4F6, dark: 0x26262D)
    static let secondary = FachuanHexPair(light: 0xF4F4F6, dark: 0x26262D)
    // 高对比度：border/borderLight 从装饰发丝线升到 SC 1.4.11 非文本档（对全部 7 个表面 ≥ 3:1）
    static let border = FachuanHexPair(
        light: 0xE5E5EA, dark: 0x363640,
        highContrastLight: 0x6B6B78, highContrastDark: 0x8E8E9A
    )
    static let borderLight = FachuanHexPair(
        light: 0xF1F1F5, dark: 0x26262D,
        highContrastLight: 0x7A7A86, highContrastDark: 0x7A7A86
    )
    static let sidebar = FachuanHexPair(light: 0xF5F5F7, dark: 0x131317)
    static let sidebarHover = FachuanHexPair(light: 0xEBEBF0, dark: 0x1F1F26)
    static let sidebarActive = FachuanHexPair(light: 0xE5E5EC, dark: 0x2B2B34)
    static let userBubble = FachuanHexPair(light: 0xEFEFF5, dark: 0x272731)
    // 前景（高对比度：纯黑/纯白，对全部 7 个表面 ≥ 14:1）
    static let foreground = FachuanHexPair(
        light: 0x18181B, dark: 0xECECF0,
        highContrastLight: 0x000000, highContrastDark: 0xFFFFFF
    )
    static let cardForeground = FachuanHexPair(
        light: 0x18181B, dark: 0xECECF0,
        highContrastLight: 0x000000, highContrastDark: 0xFFFFFF
    )
    static let primary = FachuanHexPair(
        light: 0x18181B, dark: 0xECECF0,
        highContrastLight: 0x000000, highContrastDark: 0xFFFFFF
    )
    // primaryForeground 不设高对比覆盖：高对比 primary 为纯黑/纯白，#FFFFFF 对纯黑 21:1、#111114 对纯白 18.85:1。
    static let primaryForeground = FachuanHexPair(light: 0xFFFFFF, dark: 0x111114)
    static let white = FachuanHexPair(light: 0xFFFFFF, dark: 0xFFFFFF)
    // 对比度修正：mutedForeground 原 #71717A/#8C8C96 在 6 个底色上挂 10/14 个状态 → zinc-600/zinc-400
    // 高对比度：加深/提亮到对全部 7 个表面 ≥ 8:1（普通模式最弱 sidebarActive 仅 6.17/5.47）
    static let mutedForeground = FachuanHexPair(
        light: 0x52525B, dark: 0xA1A1AA,
        highContrastLight: 0x3F3F46, highContrastDark: 0xD4D4D8
    )
    // 对比度修正：destructive 改为「文字/描边」角色，复用既有 statusRedFg 的 red-700/red-400
    // 高对比度：red-900/red-300，对全部 7 个表面 ≥ 7:1
    static let destructive = FachuanHexPair(
        light: 0xB91C1C, dark: 0xF87171,
        highContrastLight: 0x7F1D1D, highContrastDark: 0xFCA5A5
    )
    // 新增：白字实底角色（白字对比 6.47 / 5.47），替代 destructive 兼任实底
    // 高对比度：浅色白字 10.02:1、深色白字 4.62:1，同时底块对全部深色表面 ≥ 3:1（普通深色仅 2.56:1）
    static let destructiveSolid = FachuanHexPair(
        light: 0xB91C1C, dark: 0xC53030,
        highContrastLight: 0x7F1D1D, highContrastDark: 0xD63B3B
    )
    // 新增：控件描边角色（SC 1.4.11 非文本 3:1），装饰分隔线继续用 border
    // 高对比度：对全部 7 个表面 ≥ 6:1（比普通模式的 3.38/3.31 高一档）
    static let borderStrong = FachuanHexPair(
        light: 0x7A7A86, dark: 0x7A7A86,
        highContrastLight: 0x52525B, highContrastDark: 0xB4B4BF
    )
    // 状态五色：主色 / 浅背景 / 文字档
    // 高对比度：主色（圆点/进度环/描边）浅色用深版、深色用亮版，对全部表面 ≥ 3:1；
    // 浅背景色保持（与增强后的 fg 档对比 7.6–10:1）；fg 档（小字）高对比覆盖到 ≥ 7:1。
    static let statusGreen = FachuanHexPair(
        light: 0x22C55E, dark: 0x22C55E,
        highContrastLight: 0x15803D, highContrastDark: 0x4ADE80
    )
    static let statusGreenBg = FachuanHexPair(light: 0xF0FDF4, dark: 0x1C3527)
    static let statusGreenFg = FachuanHexPair(
        light: 0x15803D, dark: 0x4ADE80,
        highContrastLight: 0x14532D, highContrastDark: 0x86EFAC
    )
    static let statusYellow = FachuanHexPair(
        light: 0xEAB308, dark: 0xEAB308,
        highContrastLight: 0x854D0E, highContrastDark: 0xFACC15
    )
    static let statusYellowBg = FachuanHexPair(light: 0xFEFCE8, dark: 0x35301B)
    static let statusYellowFg = FachuanHexPair(
        light: 0xA16207, dark: 0xFACC15,
        highContrastLight: 0x6B3A10, highContrastDark: 0xFDE047
    )
    static let statusRed = FachuanHexPair(
        light: 0xEF4444, dark: 0xEF4444,
        highContrastLight: 0xB91C1C, highContrastDark: 0xF87171
    )
    static let statusRedBg = FachuanHexPair(light: 0xFEF2F2, dark: 0x38201F)
    static let statusRedFg = FachuanHexPair(
        light: 0xB91C1C, dark: 0xF87171,
        highContrastLight: 0x8F1717, highContrastDark: 0xFCA5A5
    )
    static let statusBlue = FachuanHexPair(
        light: 0x2563EB, dark: 0x2563EB,
        highContrastLight: 0x1D4ED8, highContrastDark: 0x60A5FA
    )
    static let statusBlueBg = FachuanHexPair(light: 0xEFF6FF, dark: 0x1E2940)
    static let statusBlueFg = FachuanHexPair(
        light: 0x1D4ED8, dark: 0x60A5FA,
        highContrastLight: 0x1D3A9E, highContrastDark: 0x93C5FD
    )
    static let statusPurple = FachuanHexPair(
        light: 0x7C3AED, dark: 0x7C3AED,
        highContrastLight: 0x6D28D9, highContrastDark: 0xC084FC
    )
    static let statusPurpleBg = FachuanHexPair(light: 0xF3E8FF, dark: 0x2C2242)
    static let statusPurpleFg = FachuanHexPair(
        light: 0x6D28D9, dark: 0xC084FC,
        highContrastLight: 0x5B21B6, highContrastDark: 0xD8B4FE
    )
}

// MARK: - Semantic colors (亮/暗两套)

/// 强调色策略（W23-02 实践 4）：
/// - 原生语义控件（Toggle / Picker / 列表选中 / NSTextView 选区）保留系统强调色，本仓不覆盖 selectedTextAttributes；
/// - 品牌自绘按钮 / 选中条统一用 `FachuanColor.primary`（或 status* 语义色），不读 `controlAccentColor`；
/// - 若自绘 chrome 需要跟随系统强调色，用 `FachuanSystemAccent.resolvedColor`（DisplayAccessibility.swift），
///   并监听公开通知 `NSColor.systemColorsDidChangeNotification`，不要用私有 `AppleColorPreferencesChangedNotification`。
public enum FachuanColor {
    // 基础语义令牌（hex 唯一真源在 FachuanPalette）
    public static let background = fachuanDynamic(FachuanPalette.background)
    public static let foreground = fachuanDynamic(FachuanPalette.foreground)
    public static let card = fachuanDynamic(FachuanPalette.card)
    public static let cardForeground = fachuanDynamic(FachuanPalette.cardForeground)
    public static let muted = fachuanDynamic(FachuanPalette.muted)
    public static let mutedForeground = fachuanDynamic(FachuanPalette.mutedForeground)
    public static let border = fachuanDynamic(FachuanPalette.border)
    public static let borderLight = fachuanDynamic(FachuanPalette.borderLight)
    public static let borderStrong = fachuanDynamic(FachuanPalette.borderStrong)
    // 侧栏略深于主画布（亮）/ 更暗（暗），对齐 Claude / Codex；选中与悬停再深一档。
    public static let sidebar = fachuanDynamic(FachuanPalette.sidebar)
    public static let sidebarHover = fachuanDynamic(FachuanPalette.sidebarHover)
    public static let sidebarActive = fachuanDynamic(FachuanPalette.sidebarActive)
    /// 柔和用户气泡底色：替代高对比纯黑块，保持主阅读画布轻盈克制。
    public static let userBubble = fachuanDynamic(FachuanPalette.userBubble)
    /// 侧栏计数徽章 / 技能徽章的轻柔薰衣草语义色（复用过 WCAG AA 的紫色对）。
    public static let accentPillBg = fachuanDynamic(FachuanPalette.statusPurpleBg)
    public static let accentPillFg = fachuanDynamic(FachuanPalette.statusPurpleFg)
    /// 底部悬浮输入框顶部状态条的清透薄荷底色（复用过 WCAG AA 的绿色对）。
    public static let composerStripBg = fachuanDynamic(FachuanPalette.statusGreenBg)
    public static let composerStripFg = fachuanDynamic(FachuanPalette.statusGreenFg)
    public static let primary = fachuanDynamic(FachuanPalette.primary)
    public static let primaryForeground = fachuanDynamic(FachuanPalette.primaryForeground)
    public static let secondary = fachuanDynamic(FachuanPalette.secondary)
    // 文字/描边角色：原 #EF4444/#E05A5A 两态均挂 4.5
    public static let destructive = fachuanDynamic(FachuanPalette.destructive)
    // 白字实底角色：与 destructive 拆开，避免一值两用数学上不可能同时达标
    public static let destructiveSolid = fachuanDynamic(FachuanPalette.destructiveSolid)

    // 状态五色：主色 / 浅背景 / 文字档
    public static let statusGreen = fachuanDynamic(FachuanPalette.statusGreen)
    public static let statusGreenBg = fachuanDynamic(FachuanPalette.statusGreenBg)
    public static let statusGreenFg = fachuanDynamic(FachuanPalette.statusGreenFg)

    public static let statusYellow = fachuanDynamic(FachuanPalette.statusYellow)
    public static let statusYellowBg = fachuanDynamic(FachuanPalette.statusYellowBg)
    public static let statusYellowFg = fachuanDynamic(FachuanPalette.statusYellowFg)

    public static let statusRed = fachuanDynamic(FachuanPalette.statusRed)
    public static let statusRedBg = fachuanDynamic(FachuanPalette.statusRedBg)
    public static let statusRedFg = fachuanDynamic(FachuanPalette.statusRedFg)

    public static let statusBlue = fachuanDynamic(FachuanPalette.statusBlue)
    public static let statusBlueBg = fachuanDynamic(FachuanPalette.statusBlueBg)
    public static let statusBlueFg = fachuanDynamic(FachuanPalette.statusBlueFg)

    public static let statusPurple = fachuanDynamic(FachuanPalette.statusPurple)
    public static let statusPurpleBg = fachuanDynamic(FachuanPalette.statusPurpleBg)
    public static let statusPurpleFg = fachuanDynamic(FachuanPalette.statusPurpleFg)
}

// MARK: - Floating Card Surface (macOS 精细层级：双层环境影 + 发丝描边 + 暗色顶边微高光)

/// 悬浮卡片表面修饰器（用于底部输入卡片、内联审批条、快捷胶囊与浮层面板）。
/// 遵循高对比度无障碍模式（`colorSchemeContrast == .increased` 自动切换 1.5pt `borderStrong`）。
public struct FachuanFloatingCardModifier: ViewModifier {
    private let cornerRadius: CGFloat
    private let isFocused: Bool
    private let accentBorder: Color?
    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.colorSchemeContrast) private var colorSchemeContrast

    public init(
        cornerRadius: CGFloat = FachuanRadius.panel,
        isFocused: Bool = false,
        accentBorder: Color? = nil
    ) {
        self.cornerRadius = cornerRadius
        self.isFocused = isFocused
        self.accentBorder = accentBorder
    }

    public func body(content: Content) -> some View {
        let shape = RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
        let increaseContrast = colorSchemeContrast == .increased
        let strokeColor: Color = {
            if increaseContrast { return FachuanColor.borderStrong }
            if let accentBorder { return accentBorder }
            return isFocused ? FachuanColor.borderStrong.opacity(0.65) : FachuanColor.border.opacity(0.9)
        }()
        let lineWidth: CGFloat = increaseContrast ? 1.5 : (isFocused ? 1.0 : 0.75)

        content
            .background(FachuanColor.card, in: shape)
            .clipShape(shape)
            .overlay(
                shape.strokeBorder(strokeColor, lineWidth: lineWidth)
            )
            .overlay {
                if colorScheme == .dark && !increaseContrast {
                    shape.strokeBorder(
                        LinearGradient(
                            colors: [Color.white.opacity(0.08), Color.clear],
                            startPoint: .top,
                            endPoint: .center
                        ),
                        lineWidth: 0.5
                    )
                }
            }
            .shadow(
                color: Color.black.opacity(colorScheme == .dark ? 0.34 : 0.045),
                radius: colorScheme == .dark ? 14 : 3,
                x: 0,
                y: colorScheme == .dark ? 6 : 1
            )
            .shadow(
                color: Color.black.opacity(colorScheme == .dark ? 0.18 : 0.065),
                radius: colorScheme == .dark ? 4 : 16,
                x: 0,
                y: colorScheme == .dark ? 2 : 6
            )
    }
}

public extension View {
    func fachuanFloatingCard(
        cornerRadius: CGFloat = FachuanRadius.panel,
        isFocused: Bool = false,
        accentBorder: Color? = nil
    ) -> some View {
        modifier(FachuanFloatingCardModifier(
            cornerRadius: cornerRadius,
            isFocused: isFocused,
            accentBorder: accentBorder
        ))
    }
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
