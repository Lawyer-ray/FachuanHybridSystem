import SwiftUI
import FachuanKit

// 菜单栏工作台视觉令牌：三种点缀色风味、古金边框、左纳乌角饰与无障碍兜底。
// 颜色不取代 `FachuanColor` 语义色，只在空岛/夜境主题层内使用；正文仍走既有可读性令牌。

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
        return LinearGradient(colors: [pair.top, pair.bottom], startPoint: .topLeading, endPoint: .bottomTrailing)
    }

    public func goldBorder(for scheme: ColorScheme) -> Color {
        scheme == .dark ? Color(hex: 0xCDAE72).opacity(0.52) : Color(hex: 0xBA985C).opacity(0.62)
    }

    public func goldDecorative(for scheme: ColorScheme) -> Color {
        scheme == .dark ? Color(hex: 0xCDAE72).opacity(0.75) : Color(hex: 0xBA985C).opacity(0.82)
    }

    public func cardFill(for scheme: ColorScheme) -> Color {
        scheme == .dark ? Color(hex: 0x0F1821).opacity(0.78) : Color.white.opacity(0.76)
    }

    public func cardFillStrong(for scheme: ColorScheme) -> Color {
        scheme == .dark ? Color(hex: 0x0F1821).opacity(0.88) : Color.white.opacity(0.90)
    }

    public func surfaceFill(for scheme: ColorScheme) -> Color {
        scheme == .dark ? Color(hex: 0x172331).opacity(0.72) : Color(hex: 0xE8F1FA).opacity(0.72)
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

public struct MenuBarCardModifier: ViewModifier {
    public let theme: MenuBarTheme
    public let cornerRadius: CGFloat
    public let selected: Bool
    public let strong: Bool

    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.accessibilityReduceTransparency) private var reduceTransparency
    @Environment(\.colorSchemeContrast) private var colorSchemeContrast

    public init(theme: MenuBarTheme, cornerRadius: CGFloat = FachuanRadius.card, selected: Bool = false, strong: Bool = false) {
        self.theme = theme
        self.cornerRadius = cornerRadius
        self.selected = selected
        self.strong = strong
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
                    shape.strokeBorder(theme.accent(for: colorScheme).opacity(0.72), lineWidth: 1.2)
                } else {
                    shape.strokeBorder(theme.goldBorder(for: colorScheme), lineWidth: 1)
                }
            }
    }
}

public extension View {
    func menuBarCard(
        theme: MenuBarTheme,
        cornerRadius: CGFloat = FachuanRadius.card,
        selected: Bool = false,
        strong: Bool = false
    ) -> some View {
        modifier(MenuBarCardModifier(theme: theme, cornerRadius: cornerRadius, selected: selected, strong: strong))
    }
}

// MARK: - 顶栏 / 面板通用小部件

/// 菜单栏三页签的圆角计数徽章（0 自动隐藏）。
public struct MenuBarCountBadge: View {
    public let count: Int
    public let tint: Color
    public let background: Color

    public init(count: Int, tint: Color, background: Color) {
        self.count = count
        self.tint = tint
        self.background = background
    }

    public var body: some View {
        if count > 0 {
            Text(count > 99 ? "99+" : "\(count)")
                .font(.system(size: 10, weight: .semibold).monospacedDigit())
                .foregroundStyle(tint)
                .padding(.horizontal, 5)
                .padding(.vertical, 1)
                .background(background, in: Capsule())
                .accessibilityLabel("\(count)")
        }
    }
}

/// 顶栏明确的两段/三段胶囊切换器（带选中态与键盘选中语义）。
public struct MenuBarSegmentedPicker<Value: Hashable>: View {
    public let options: [(value: Value, title: String, count: Int)]
    public let selection: Value
    public let theme: MenuBarTheme
    public let onSelect: (Value) -> Void

    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    public init(
        options: [(value: Value, title: String, count: Int)],
        selection: Value,
        theme: MenuBarTheme,
        onSelect: @escaping (Value) -> Void
    ) {
        self.options = options
        self.selection = selection
        self.theme = theme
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
                    HStack(spacing: 4) {
                        Text(option.title)
                            .font(.system(size: 12, weight: selected ? .semibold : .medium))
                            .lineLimit(1)
                        if option.count > 0 {
                            Text(option.count > 99 ? "99+" : "\(option.count)")
                                .font(.system(size: 10, weight: .semibold).monospacedDigit())
                                .foregroundStyle(selected ? Color.white.opacity(0.92) : theme.accent(for: colorScheme))
                                .padding(.horizontal, 4)
                                .padding(.vertical, 1)
                                .background(
                                    selected ? Color.white.opacity(0.22) : theme.accent(for: colorScheme).opacity(0.14),
                                    in: Capsule()
                                )
                        }
                    }
                    .foregroundStyle(selected ? Color.white : FachuanColor.foreground)
                    .padding(.horizontal, 12)
                    .frame(height: 28)
                    .background {
                        if selected {
                            Capsule().fill(theme.accentGradient(for: colorScheme))
                        }
                    }
                    .contentShape(Capsule())
                }
                .buttonStyle(.plain)
                .accessibilityAddTraits(selected ? [.isSelected] : [])
                .animation(FachuanMotion.animation(.easeOut(duration: 0.16), reduceMotion: reduceMotion), value: selected)
            }
        }
        .padding(3)
        .background(theme.surfaceFill(for: colorScheme), in: Capsule())
        .overlay(Capsule().strokeBorder(theme.goldBorder(for: colorScheme), lineWidth: 1))
    }
}

/// 轻量分区标题 + 可选右侧操作。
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
                .font(.system(size: 12, weight: .semibold))
                .foregroundStyle(FachuanColor.mutedForeground)
            Spacer(minLength: 0)
            trailing
        }
    }
}

public extension MenuBarSectionHeader where Trailing == EmptyView {
    init(_ title: String) {
        self.init(title) { EmptyView() }
    }
}
