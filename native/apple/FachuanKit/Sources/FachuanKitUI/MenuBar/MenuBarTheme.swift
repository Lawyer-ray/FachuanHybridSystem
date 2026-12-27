import SwiftUI
import FachuanKit

// MARK: - 统一缩放字号（QUALITY §5 P2 / BENCHMARK NOW-7）

/// 菜单栏工作台字号倍率纯函数：把静态基准字号按「设置 → 界面字号」(`fachuanTextScale`) 等比缩放。
/// - 防御性走 `FachuanTextScale.clamped`（0.85...1.65；NaN/非有限值回退 1.0），与根视图注入口径一致；
/// - 默认 1.0 时原样返回 `baseSize`（11.5/12.5/10.5 等半值不取整），视觉与既有静态系统字号完全一致；
/// - 其他倍率复用 `FachuanType.scaledSize` 的 `(base * scale).rounded()` 取整口径。
public enum MenuBarFontMetrics {
    public static func scaledSize(
        baseSize: CGFloat,
        textScale: CGFloat = FachuanTextScale.defaultValue
    ) -> CGFloat {
        let applied = textScale.isFinite ? FachuanTextScale.clamped(textScale) : FachuanTextScale.defaultValue
        return FachuanType.scaledSize(baseSize: baseSize, textScale: applied)
    }
}

/// 菜单栏工作台统一字号修饰器：读取环境 `fachuanTextScale`（由 `FachuanMenuBarContainer` 注入），
/// 1.0 时完全等价于既有的静态系统字号（weight/design/monospacedDigit 保持一致），1.6 时等比放大（含图标字形）。
/// 不叠加 `@ScaledMetric` / 系统 Dynamic Type：菜单栏是 macOS 沉浸式面板，只响应应用内界面字号。
public struct MenuBarScaledFont: ViewModifier {
    public let baseSize: CGFloat
    public let weight: Font.Weight
    public let design: Font.Design
    public let monospacedDigit: Bool

    @Environment(\.fachuanTextScale) private var textScale

    public init(
        baseSize: CGFloat,
        weight: Font.Weight = .regular,
        design: Font.Design = .default,
        monospacedDigit: Bool = false
    ) {
        self.baseSize = baseSize
        self.weight = weight
        self.design = design
        self.monospacedDigit = monospacedDigit
    }

    public func body(content: Content) -> some View {
        let size = MenuBarFontMetrics.scaledSize(baseSize: baseSize, textScale: textScale)
        let baseFont = Font.system(size: size, weight: weight, design: design)
        content.font(monospacedDigit ? baseFont.monospacedDigit() : baseFont)
    }
}

public extension View {
    /// 菜单栏统一字号入口：替换静态系统字号，自动随 `fachuanTextScale` 缩放。
    func menuBarFont(
        _ size: CGFloat,
        weight: Font.Weight = .regular,
        design: Font.Design = .default,
        monospacedDigit: Bool = false
    ) -> some View {
        modifier(MenuBarScaledFont(
            baseSize: size,
            weight: weight,
            design: design,
            monospacedDigit: monospacedDigit
        ))
    }
}

// 菜单栏工作台视觉令牌：三种点缀色风味、古金边框、左纳乌角饰与无障碍兜底。
// 颜色不取代 `FachuanColor` 语义色，只在空岛/夜境主题层内使用；正文仍走既有可读性令牌。

/// 菜单栏工作台 hex 唯一真源：`MenuBarTheme` 渲染与 `MenuBarContrastTests` 对比度门禁共用。
enum MenuBarPalette {
    static let fgLight: UInt32 = 0x182330
    static let fgDark: UInt32 = 0xEEF4F2
    static let fgMutedLight: UInt32 = 0x495B6C
    static let fgMutedDark: UInt32 = 0xA2B6C0
    /// 原亮色 #708394 对白 3.92 / 对 surfaceFill 3.43、原暗色 #728894 对 surfaceFill 3.85 / surfaceActive 2.74 均低于 AA；
    /// 现亮色 #596876（对白 5.73、最差表面 surfaceHover 4.68），暗色 #9EB2BC（最差表面 surfaceActive 4.61）。
    static let fgSubtleLight: UInt32 = 0x596876
    static let fgSubtleDark: UInt32 = 0x9EB2BC

    // 表面基色（半透明填充前的 hex；对比度测试用不透明基色作保守下界）。
    static let cardFillLight: UInt32 = 0xFFFFFF
    static let cardFillDark: UInt32 = 0x0F1821
    static let cardFillStrongLight: UInt32 = 0xFFFFFF
    static let cardFillStrongDark: UInt32 = 0x131E29
    static let surfaceFillLight: UInt32 = 0xE8F1FA
    static let surfaceFillDark: UInt32 = 0x1E2C38
    static let surfaceHoverLight: UInt32 = 0xDCEAF8
    static let surfaceHoverDark: UInt32 = 0x283A4A
    static let surfaceActiveLight: UInt32 = 0xFFFFFF
    static let surfaceActiveDark: UInt32 = 0x2E4454
    static let inputFillLight: UInt32 = 0xFFFFFF
    static let inputFillDark: UInt32 = 0x0B1219
    static let headFillLight: UInt32 = 0xFCFEFF
    static let headFillDark: UInt32 = 0x0F1720

    static func accentTextHex(for flavor: MenuBarFlavor, dark: Bool) -> UInt32 {
        switch flavor {
        case .hyrule: return dark ? 0x85C5FF : 0x1A54A6
        case .jade: return dark ? 0x62EEC0 : 0x1D6454
        case .ruins: return dark ? 0xEAD093 : 0x7A5A24
        }
    }
}

public struct MenuBarTheme: Equatable, Sendable {
    public var flavor: MenuBarFlavor

    public init(flavor: MenuBarFlavor = .hyrule) {
        self.flavor = flavor
    }

    /// 主按钮/选中态渐变（亮/暗两套 hex 与设计规格 §2.2 一致）。
    public func accentPair(for scheme: ColorScheme) -> (top: Color, bottom: Color) {
        let dark = scheme == .dark
        switch flavor {
        case .hyrule:
            return dark
                ? (Color(hex: 0x317BE0), Color(hex: 0x1F58AA))
                : (Color(hex: 0x2266C4), Color(hex: 0x164896))
        case .jade:
            return dark
                ? (Color(hex: 0x2EA884), Color(hex: 0x1D7A5F))
                : (Color(hex: 0x2A7F6B), Color(hex: 0x1C5E50))
        case .ruins:
            return dark
                ? (Color(hex: 0xC8A461), Color(hex: 0x9B793C))
                : (Color(hex: 0x9C793E), Color(hex: 0x785A28))
        }
    }

    public func accent(for scheme: ColorScheme) -> Color {
        accentPair(for: scheme).top
    }

    public func accentGradient(for scheme: ColorScheme) -> LinearGradient {
        let pair = accentPair(for: scheme)
        return LinearGradient(colors: [pair.top, pair.bottom], startPoint: .top, endPoint: .bottom)
    }

    public func goldBorder(for scheme: ColorScheme) -> Color {
        scheme == .dark ? Color(hex: 0xCDAE72).opacity(0.52) : Color(hex: 0xBA985C).opacity(0.62)
    }

    public func goldDecorative(for scheme: ColorScheme) -> Color {
        scheme == .dark ? Color(hex: 0xCDAE72).opacity(0.75) : Color(hex: 0xBA985C).opacity(0.82)
    }

    // 以下令牌数值与 docs/analysis/apple-menubar-redesign-2026-12-24/assets/prototype-v10.html 的 CSS 变量一一对应；
    // hex 值集中在 `MenuBarPalette`，`MenuBarContrastTests` 与渲染读同一份，避免测试与视觉漂移。

    public func cardFill(for scheme: ColorScheme) -> Color {
        scheme == .dark ? Color(hex: MenuBarPalette.cardFillDark).opacity(0.68) : Color(hex: MenuBarPalette.cardFillLight).opacity(0.68)
    }

    public func cardFillStrong(for scheme: ColorScheme) -> Color {
        scheme == .dark ? Color(hex: MenuBarPalette.cardFillStrongDark).opacity(0.86) : Color(hex: MenuBarPalette.cardFillStrongLight).opacity(0.88)
    }

    public func surfaceFill(for scheme: ColorScheme) -> Color {
        scheme == .dark ? Color(hex: MenuBarPalette.surfaceFillDark).opacity(0.70) : Color(hex: MenuBarPalette.surfaceFillLight).opacity(0.72)
    }

    public func surfaceHover(for scheme: ColorScheme) -> Color {
        scheme == .dark ? Color(hex: MenuBarPalette.surfaceHoverDark).opacity(0.82) : Color(hex: MenuBarPalette.surfaceHoverLight).opacity(0.86)
    }

    public func surfaceActive(for scheme: ColorScheme) -> Color {
        scheme == .dark ? Color(hex: MenuBarPalette.surfaceActiveDark).opacity(0.88) : Color(hex: MenuBarPalette.surfaceActiveLight).opacity(0.94)
    }

    public func inputFill(for scheme: ColorScheme) -> Color {
        scheme == .dark ? Color(hex: MenuBarPalette.inputFillDark).opacity(0.64) : Color(hex: MenuBarPalette.inputFillLight).opacity(0.70)
    }

    public func headFill(for scheme: ColorScheme) -> Color {
        scheme == .dark ? Color(hex: MenuBarPalette.headFillDark).opacity(0.82) : Color(hex: MenuBarPalette.headFillLight).opacity(0.82)
    }

    public func fg(for scheme: ColorScheme) -> Color {
        Color(hex: scheme == .dark ? MenuBarPalette.fgDark : MenuBarPalette.fgLight)
    }

    public func fgMuted(for scheme: ColorScheme) -> Color {
        Color(hex: scheme == .dark ? MenuBarPalette.fgMutedDark : MenuBarPalette.fgMutedLight)
    }

    /// 10–11pt 辅助小字令牌：亮/暗两态对 `cardFill`/`headFill`/`surfaceFill`/`surfaceHover`/`surfaceActive`
    /// 的 WCAG 2.1 对比度均 ≥ 4.5（`MenuBarContrastTests` 门禁）。
    public func fgSubtle(for scheme: ColorScheme) -> Color {
        Color(hex: scheme == .dark ? MenuBarPalette.fgSubtleDark : MenuBarPalette.fgSubtleLight)
    }

    public func hairline(for scheme: ColorScheme) -> Color {
        scheme == .dark ? Color(hex: 0xCDAE72).opacity(0.22) : Color(hex: 0xA4926E).opacity(0.25)
    }

    public func borderColor(for scheme: ColorScheme) -> Color {
        scheme == .dark ? Color(hex: 0x82A8BA).opacity(0.24) : Color(hex: 0x7C94AE).opacity(0.28)
    }

    public func borderSubtle(for scheme: ColorScheme) -> Color {
        scheme == .dark ? Color(hex: 0x82A8BA).opacity(0.14) : Color(hex: 0x7C94AE).opacity(0.18)
    }

    public func borderStrongColor(for scheme: ColorScheme) -> Color {
        scheme == .dark ? Color(hex: 0xCDAE72).opacity(0.56) : Color(hex: 0x3A76C4).opacity(0.56)
    }

    /// 面板卡片描边：原型亮色用白色半透明，暗色退到 border-subtle。
    public func paneBorder(for scheme: ColorScheme, strong: Bool) -> Color {
        if scheme == .dark { return borderSubtle(for: scheme) }
        return strong ? Color.white.opacity(0.50) : Color.white.opacity(0.44)
    }

    public func accentText(for scheme: ColorScheme) -> Color {
        Color(hex: MenuBarPalette.accentTextHex(for: flavor, dark: scheme == .dark))
    }

    public func accentSoft(for scheme: ColorScheme) -> Color {
        Color(hex: accentSoftHex(for: scheme), opacity: accentSoftOpacity(for: scheme))
    }

    func accentSoftHex(for scheme: ColorScheme) -> UInt32 {
        let dark = scheme == .dark
        switch flavor {
        case .hyrule: return dark ? 0x60B0FF : 0x2266C4
        case .jade: return dark ? 0x4EE4B3 : 0x2A7F6B
        case .ruins: return dark ? 0xCDAE72 : 0x9C793E
        }
    }

    func accentSoftOpacity(for scheme: ColorScheme) -> Double {
        let dark = scheme == .dark
        switch flavor {
        case .hyrule: return dark ? 0.18 : 0.12
        case .jade: return dark ? 0.18 : 0.13
        case .ruins: return dark ? 0.18 : 0.15
        }
    }

    public func accentRing(for scheme: ColorScheme) -> Color {
        let dark = scheme == .dark
        switch flavor {
        case .hyrule: return dark ? Color(hex: 0x60B0FF).opacity(0.42) : Color(hex: 0x3884E8).opacity(0.42)
        case .jade: return dark ? Color(hex: 0x4EE4B3).opacity(0.45) : Color(hex: 0x42B894).opacity(0.40)
        case .ruins: return dark ? Color(hex: 0xCDAE72).opacity(0.44) : Color(hex: 0xCCA866).opacity(0.44)
        }
    }

    public func accentForeground(for scheme: ColorScheme) -> Color {
        let dark = scheme == .dark
        switch flavor {
        case .hyrule: return .white
        case .jade: return dark ? Color(hex: 0x071B15) : Color(hex: 0xFDFCF7)
        case .ruins: return dark ? Color(hex: 0x18130A) : Color(hex: 0xFFFCF5)
        }
    }

    public func jadeBg(for scheme: ColorScheme) -> Color {
        scheme == .dark ? Color(hex: 0x4EE4B3).opacity(0.16) : Color(hex: 0x229C7A).opacity(0.13)
    }
    public func jadeFg(for scheme: ColorScheme) -> Color {
        scheme == .dark ? Color(hex: 0x66F0C3) : Color(hex: 0x167358)
    }
    public func skyBg(for scheme: ColorScheme) -> Color {
        scheme == .dark ? Color(hex: 0x60B0FF).opacity(0.18) : Color(hex: 0x2266C4).opacity(0.13)
    }
    public func skyFg(for scheme: ColorScheme) -> Color {
        scheme == .dark ? Color(hex: 0x85C5FF) : Color(hex: 0x1953A3)
    }
    public func amberBg(for scheme: ColorScheme) -> Color {
        scheme == .dark ? Color(hex: 0xE8BC58).opacity(0.18) : Color(hex: 0xC4861A).opacity(0.15)
    }
    public func amberFg(for scheme: ColorScheme) -> Color {
        scheme == .dark ? Color(hex: 0xF3CF78) : Color(hex: 0x945D06)
    }
    public func redBg(for scheme: ColorScheme) -> Color {
        scheme == .dark ? Color(hex: 0xF46E64).opacity(0.18) : Color(hex: 0xCC4034).opacity(0.13)
    }
    public func redFg(for scheme: ColorScheme) -> Color {
        scheme == .dark ? Color(hex: 0xFA9890) : Color(hex: 0xA92E24)
    }

    public func skyAssetName(for scheme: ColorScheme) -> String {
        scheme == .dark ? "MenuBarSkyNight" : "MenuBarSkyDay"
    }

    public static let linkAssetName = "MenuBarLink"
    public static let emerald = Color(hex: 0x4EE4B3)
    public static let deepEmerald = Color(hex: 0x1E8F72)
    public static let nightInk = Color(hex: 0x0C131B)
    public static let dayMist = Color(hex: 0xF4FAFF)
}

public extension Color {
    init(hex: UInt32, opacity: Double = 1) {
        self.init(
            .sRGB,
            red: Double((hex >> 16) & 0xFF) / 255,
            green: Double((hex >> 8) & 0xFF) / 255,
            blue: Double(hex & 0xFF) / 255,
            opacity: opacity
        )
    }
}

// MARK: - 左纳乌角饰

/// 单个 20×20 的左纳乌几何角饰：内侧细折线 + 小菱形点。
public struct MenuBarZonaiCornerShape: Shape {
    public init() {}

    public func path(in rect: CGRect) -> Path {
        let sx = rect.width / 20
        let sy = rect.height / 20
        var path = Path()
        path.move(to: CGPoint(x: 2 * sx, y: 14 * sy))
        path.addLine(to: CGPoint(x: 2 * sx, y: 6 * sy))
        path.addCurve(
            to: CGPoint(x: 6 * sx, y: 2 * sy),
            control1: CGPoint(x: 2 * sx, y: 3.8 * sy),
            control2: CGPoint(x: 3.8 * sx, y: 2 * sy)
        )
        path.addLine(to: CGPoint(x: 14 * sx, y: 2 * sy))
        var diamond = Path()
        diamond.move(to: CGPoint(x: 5.5 * sx, y: 4.5 * sy))
        diamond.addLine(to: CGPoint(x: 6.5 * sx, y: 5.5 * sy))
        diamond.addLine(to: CGPoint(x: 5.5 * sx, y: 6.5 * sy))
        diamond.addLine(to: CGPoint(x: 4.5 * sx, y: 5.5 * sy))
        diamond.closeSubpath()
        return path
    }
}

/// 四角极细左纳乌角饰叠加层（不改动内容，只做装饰）。
public struct MenuBarZonaiCorners: View {
    public let color: Color
    public let lineWidth: CGFloat
    public let inset: CGFloat
    public let size: CGFloat

    public init(color: Color, lineWidth: CGFloat = 1, inset: CGFloat = 7, size: CGFloat = 18) {
        self.color = color
        self.lineWidth = lineWidth
        self.inset = inset
        self.size = size
    }

    public var body: some View {
        ZStack {
            corner(.topLeading)
            corner(.topTrailing)
            corner(.bottomLeading)
            corner(.bottomTrailing)
        }
        .allowsHitTesting(false)
        .accessibilityHidden(true)
    }

    private func corner(_ corner: Alignment) -> some View {
        MenuBarZonaiCornerShape()
            .stroke(color, lineWidth: lineWidth)
            .frame(width: size, height: size)
            .rotationEffect(rotation(for: corner))
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: corner)
            .padding(inset)
    }

    private func rotation(for corner: Alignment) -> Angle {
        switch corner {
        case .topLeading: return .degrees(0)
        case .topTrailing: return .degrees(90)
        case .bottomLeading: return .degrees(-90)
        case .bottomTrailing: return .degrees(180)
        default: return .zero
        }
    }
}

// MARK: - 卡片外观（Reduce Transparency / Increase Contrast 兜底）

public enum MenuBarCardBorder: Equatable, Sendable {
    /// 面板级卡片：亮色白色半透明描边，暗色 border-subtle。
    case glass
    /// 内层条目卡片：border（rgba(124,148,174,0.28)）。
    case subtle
    /// 金线强调：gold-border。
    case gold
    case none
}

public struct MenuBarCardModifier: ViewModifier {
    public let theme: MenuBarTheme
    public let cornerRadius: CGFloat
    public let selected: Bool
    public let strong: Bool
    public let border: MenuBarCardBorder

    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.accessibilityReduceTransparency) private var reduceTransparency
    @Environment(\.colorSchemeContrast) private var colorSchemeContrast

    public init(
        theme: MenuBarTheme,
        cornerRadius: CGFloat = FachuanRadius.card,
        selected: Bool = false,
        strong: Bool = false,
        border: MenuBarCardBorder = .glass
    ) {
        self.theme = theme
        self.cornerRadius = cornerRadius
        self.selected = selected
        self.strong = strong
        self.border = border
    }

    public func body(content: Content) -> some View {
        let shape = RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
        let increaseContrast = colorSchemeContrast == .increased
        content
            .background {
                if reduceTransparency {
                    shape.fill(FachuanColor.card)
                } else {
                    ZStack {
                        shape.fill(.ultraThinMaterial)
                        shape.fill(strong ? theme.cardFillStrong(for: colorScheme) : theme.cardFill(for: colorScheme))
                    }
                }
            }
            .clipShape(shape)
            .overlay {
                if increaseContrast {
                    shape.strokeBorder(FachuanColor.borderStrong, lineWidth: 1.5)
                } else if selected {
                    shape.strokeBorder(theme.accent(for: colorScheme), lineWidth: 1)
                } else {
                    switch border {
                    case .glass:
                        shape.strokeBorder(theme.paneBorder(for: colorScheme, strong: strong), lineWidth: 1)
                    case .subtle:
                        shape.strokeBorder(theme.borderColor(for: colorScheme), lineWidth: 1)
                    case .gold:
                        shape.strokeBorder(theme.goldBorder(for: colorScheme), lineWidth: 1)
                    case .none:
                        shape.strokeBorder(Color.clear, lineWidth: 0)
                    }
                }
            }
            .shadow(
                color: selected ? theme.accentSoft(for: colorScheme) : .clear,
                radius: selected ? 1.5 : 0
            )
    }
}

public extension View {
    func menuBarCard(
        theme: MenuBarTheme,
        cornerRadius: CGFloat = FachuanRadius.card,
        selected: Bool = false,
        strong: Bool = false,
        border: MenuBarCardBorder = .glass
    ) -> some View {
        modifier(MenuBarCardModifier(theme: theme, cornerRadius: cornerRadius, selected: selected, strong: strong, border: border))
    }
}

// MARK: - 顶栏 / 面板通用小部件

/// 菜单栏计数文字（原型 `.tab-dot`：纯数字，无底托）。
public struct MenuBarCountBadge: View {
    public let count: Int
    public let tint: Color
    public let background: Color

    public init(count: Int, tint: Color, background: Color = .clear) {
        self.count = count
        self.tint = tint
        self.background = background
    }

    public var body: some View {
        if count > 0 {
            Text(count > 99 ? "99+" : "\(count)")
                .menuBarFont(10.5, weight: .bold, monospacedDigit: true)
                .foregroundStyle(tint)
                .accessibilityLabel("\(count)")
        }
    }
}

public enum MenuBarSegmentedStyle: Equatable, Sendable {
    /// 顶栏 `.nav-seg`：浅底圆角容器 + 选中项白底细金框，计数为纯数字。
    case nav
    /// 左栏 `.sub-seg`：等宽两/三段，选中项白底细金线。
    case sub
}

/// 原型两套分段控件：`.nav-seg`（顶栏）与 `.sub-seg`（左栏子模式）。
public struct MenuBarSegmentedPicker<Value: Hashable>: View {
    public let options: [(value: Value, title: String, count: Int)]
    public let selection: Value
    public let theme: MenuBarTheme
    public let style: MenuBarSegmentedStyle
    public let onSelect: (Value) -> Void

    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    public init(
        options: [(value: Value, title: String, count: Int)],
        selection: Value,
        theme: MenuBarTheme,
        style: MenuBarSegmentedStyle = .nav,
        onSelect: @escaping (Value) -> Void
    ) {
        self.options = options
        self.selection = selection
        self.theme = theme
        self.style = style
        self.onSelect = onSelect
    }

    public var body: some View {
        HStack(spacing: 2) {
            ForEach(options.indices, id: \.self) { index in
                let option = options[index]
                let selected = option.value == selection
                Button {
                    onSelect(option.value)
                } label: {
                    label(option: option, selected: selected)
                }
                .buttonStyle(.plain)
                .accessibilityAddTraits(selected ? [.isSelected] : [])
                .animation(FachuanMotion.animation(.easeOut(duration: 0.16), reduceMotion: reduceMotion), value: selected)
            }
        }
        .padding(style == .nav ? 3 : 2.5)
        .background(
            style == .nav ? theme.surfaceFill(for: colorScheme) : theme.cardFill(for: colorScheme),
            in: RoundedRectangle(cornerRadius: style == .nav ? 10 : 9, style: .continuous)
        )
        .overlay(
            RoundedRectangle(cornerRadius: style == .nav ? 10 : 9, style: .continuous)
                .strokeBorder(
                    style == .nav ? theme.hairline(for: colorScheme) : theme.hairline(for: colorScheme),
                    lineWidth: 1
                )
        )
    }

    @ViewBuilder
    private func label(option: (value: Value, title: String, count: Int), selected: Bool) -> some View {
        let nav = style == .nav
        let itemShape = RoundedRectangle(cornerRadius: nav ? 7 : 6.5, style: .continuous)
        HStack(spacing: nav ? 5 : 0) {
            Text(option.title)
                .menuBarFont(nav ? 12 : 11.5, weight: selected ? .semibold : .medium)
                .lineLimit(1)
            if option.count > 0 {
                Text(option.count > 99 ? "99+" : "\(option.count)")
                    .menuBarFont(10.5, weight: .bold, monospacedDigit: true)
                    .foregroundStyle(selected ? theme.accentText(for: colorScheme) : theme.fgSubtle(for: colorScheme))
            }
        }
        .foregroundStyle(selected ? theme.fg(for: colorScheme) : theme.fgMuted(for: colorScheme))
        .padding(.horizontal, nav ? 13 : 8)
        .frame(maxWidth: nav ? nil : .infinity)
        .frame(height: 26)
        .background {
            if selected {
                itemShape.fill(theme.cardFillStrong(for: colorScheme))
                    .shadow(color: Color.black.opacity(nav ? 0.08 : 0.06), radius: nav ? 3 : 1.5, x: 0, y: nav ? 2 : 1)
            }
        }
        .overlay {
            if selected {
                itemShape.strokeBorder(
                    nav ? theme.goldBorder(for: colorScheme) : theme.hairline(for: colorScheme),
                    lineWidth: 1
                )
            }
        }
        .contentShape(itemShape)
    }
}

/// 原型 `.f-pill`：收件箱来源筛选 / 收款发票筛选 / 未读开关。
public struct MenuBarFilterPill: View {
    public let title: String
    public let selected: Bool
    /// `.accent-active`：柔和强调底 + accent 文字（未读开关开启态）。
    public let accented: Bool
    public let theme: MenuBarTheme
    public let action: () -> Void

    @Environment(\.colorScheme) private var colorScheme

    public init(title: String, selected: Bool, accented: Bool = false, theme: MenuBarTheme, action: @escaping () -> Void) {
        self.title = title
        self.selected = selected
        self.accented = accented
        self.theme = theme
        self.action = action
    }

    public var body: some View {
        let shape = RoundedRectangle(cornerRadius: 6, style: .continuous)
        Button(action: action) {
            Text(title)
                .menuBarFont(11.5, weight: (selected || accented) ? .semibold : .medium)
                .foregroundStyle(
                    accented ? theme.accentText(for: colorScheme)
                        : (selected ? theme.fg(for: colorScheme) : theme.fgMuted(for: colorScheme))
                )
                .padding(.horizontal, 8)
                .frame(height: 23)
                .background {
                    if accented {
                        shape.fill(theme.accentSoft(for: colorScheme))
                    } else if selected {
                        shape.fill(theme.cardFillStrong(for: colorScheme))
                            .shadow(color: Color.black.opacity(0.06), radius: 1, x: 0, y: 1)
                    }
                }
                .overlay {
                    if selected && !accented {
                        shape.strokeBorder(theme.hairline(for: colorScheme), lineWidth: 1)
                    }
                }
                .contentShape(shape)
        }
        .buttonStyle(.plain)
        .accessibilityAddTraits(selected ? [.isSelected] : [])
    }
}

/// 轻量分区标题（原型 `.sec-label` 11px/600 subtle）+ 可选右侧操作。
public struct MenuBarSectionHeader<Trailing: View>: View {
    public let title: String
    public let trailing: Trailing

    public init(_ title: String, @ViewBuilder trailing: () -> Trailing) {
        self.title = title
        self.trailing = trailing()
    }

    public var body: some View {
        HStack(spacing: 8) {
            Text(title)
                .menuBarFont(11, weight: .semibold)
                .foregroundStyle(themeSubtle)
            Spacer(minLength: 0)
            trailing
        }
    }

    @Environment(\.colorScheme) private var colorScheme
    private var themeSubtle: Color {
        MenuBarTheme().fgSubtle(for: colorScheme)
    }
}

public extension MenuBarSectionHeader where Trailing == EmptyView {
    init(_ title: String) {
        self.init(title) { EmptyView() }
    }
}
