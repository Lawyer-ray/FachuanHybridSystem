import Foundation
import Observation
import SwiftUI
import FachuanKit

// 菜单栏三页签共用的轻量按钮样式、标签、空态、搜索框、Toast 与焦点追踪。
// 只依赖 FachuanKit 值类型 + `MenuBarTheme`，不依赖 AppModel。

// MARK: - Buttons

public struct MenuBarPrimaryButtonStyle: ButtonStyle {
    public let theme: MenuBarTheme
    public var compact: Bool

    public init(theme: MenuBarTheme, compact: Bool = false) {
        self.theme = theme
        self.compact = compact
    }

    public func makeBody(configuration: Configuration) -> some View {
        MenuBarButtonBody(configuration: configuration, theme: theme, style: .primary, compact: compact)
    }
}

public struct MenuBarSecondaryButtonStyle: ButtonStyle {
    public let theme: MenuBarTheme
    public var compact: Bool

    public init(theme: MenuBarTheme, compact: Bool = false) {
        self.theme = theme
        self.compact = compact
    }

    public func makeBody(configuration: Configuration) -> some View {
        MenuBarButtonBody(configuration: configuration, theme: theme, style: .secondary, compact: compact)
    }
}

public struct MenuBarQuietButtonStyle: ButtonStyle {
    public let theme: MenuBarTheme
    public var compact: Bool

    public init(theme: MenuBarTheme, compact: Bool = false) {
        self.theme = theme
        self.compact = compact
    }

    public func makeBody(configuration: Configuration) -> some View {
        MenuBarButtonBody(configuration: configuration, theme: theme, style: .quiet, compact: compact)
    }
}

/// 原型 `.btn` / `.btn-primary` / `.btn-sm` / `.btn-text` 四种按钮口径（数值取自 prototype-v10.html CSS）。
private struct MenuBarButtonBody: View {
    let configuration: ButtonStyleConfiguration
    let theme: MenuBarTheme
    enum Kind { case primary, secondary, quiet }
    let style: Kind
    let compact: Bool

    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.accessibilityReduceTransparency) private var reduceTransparency
    @Environment(\.colorSchemeContrast) private var colorSchemeContrast
    @Environment(\.isEnabled) private var isEnabled

    var body: some View {
        configuration.label
            .font(.system(size: compact ? 11.5 : 12, weight: style == .primary ? .semibold : .medium))
            .lineLimit(1)
            .foregroundStyle(foreground)
            .padding(.horizontal, style == .quiet ? (compact ? 7 : 9) : (compact ? 9 : 12))
            .frame(height: compact ? 26 : 32)
            .background { background }
            .overlay { overlay }
            .contentShape(shape)
            .opacity(isEnabled ? (configuration.isPressed ? 0.82 : 1) : 0.5)
    }

    private var shape: RoundedRectangle {
        RoundedRectangle(cornerRadius: style == .quiet ? 6 : (compact ? 7 : 10), style: .continuous)
    }

    private var foreground: Color {
        switch style {
        case .primary: return theme.accentForeground(for: colorScheme)
        case .secondary: return theme.fg(for: colorScheme)
        case .quiet: return theme.fgMuted(for: colorScheme)
        }
    }

    @ViewBuilder private var background: some View {
        switch style {
        case .primary:
            if reduceTransparency {
                shape.fill(theme.accent(for: colorScheme))
            } else {
                shape.fill(theme.accentGradient(for: colorScheme))
                    .shadow(color: theme.accentRing(for: colorScheme), radius: 7, x: 0, y: 4)
            }
        case .secondary:
            if reduceTransparency {
                shape.fill(FachuanColor.card)
            } else if configuration.isPressed {
                shape.fill(theme.surfaceActive(for: colorScheme))
            } else {
                shape.fill(theme.cardFillStrong(for: colorScheme))
            }
        case .quiet:
            if configuration.isPressed {
                shape.fill(theme.surfaceFill(for: colorScheme))
            } else {
                shape.fill(Color.clear)
            }
        }
    }

    @ViewBuilder private var overlay: some View {
        let strong = colorSchemeContrast == .increased
        switch style {
        case .primary:
            if strong {
                shape.strokeBorder(FachuanColor.borderStrong, lineWidth: 1.5)
            } else {
                shape.strokeBorder(Color(hex: 0xE4C88C).opacity(0.45), lineWidth: 1)
            }
        case .secondary:
            shape.strokeBorder(
                strong ? FachuanColor.borderStrong : theme.borderColor(for: colorScheme),
                lineWidth: strong ? 1.5 : 1
            )
        case .quiet:
            EmptyView()
        }
    }
}

// MARK: - Pills / labels

/// 原型 `.src-tag`：10px/650、padding 1px 6px、圆角 5px（一张网/邮箱/收款/发票/红票）。
public struct MenuBarTag: View {
    public let text: String
    public let foreground: Color
    public let background: Color
    public let border: Color

    public init(text: String, foreground: Color, background: Color, border: Color? = nil) {
        self.text = text
        self.foreground = foreground
        self.background = background
        self.border = border ?? .clear
    }

    public var body: some View {
        Text(text)
            .font(.system(size: 10, weight: .bold))
            .lineLimit(1)
            .foregroundStyle(foreground)
            .padding(.horizontal, 6)
            .padding(.vertical, 1)
            .background(background, in: RoundedRectangle(cornerRadius: 5, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: 5, style: .continuous).strokeBorder(border, lineWidth: 0.75))
    }
}

/// 原型 `.status-text`：11px/650 纯文字状态（待配案 amber / 已归档 jade），不带底托。
public struct MenuBarStatusText: View {
    public let text: String
    public let color: Color

    public init(text: String, color: Color) {
        self.text = text
        self.color = color
    }

    public var body: some View {
        Text(text)
            .font(.system(size: 11, weight: .semibold))
            .lineLimit(1)
            .foregroundStyle(color)
            .fixedSize()
    }
}

public struct MenuBarErrorBanner: View {
    public let message: String?
    public let onDismiss: (() -> Void)?
    /// 失败重试（AUDIT P2-7）：传入时在错误文案右侧显示「重试」按钮，点按重放最近失败动作。
    public let onRetry: (() -> Void)?

    public init(message: String?, onDismiss: (() -> Void)? = nil, onRetry: (() -> Void)? = nil) {
        self.message = message
        self.onDismiss = onDismiss
        self.onRetry = onRetry
    }

    public var body: some View {
        if let message, !message.isEmpty {
            HStack(alignment: .top, spacing: 6) {
                Image(systemName: "exclamationmark.triangle.fill")
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundStyle(FachuanColor.statusRedFg)
                    .accessibilityHidden(true)
                Text(message)
                    .font(.system(size: 11))
                    .foregroundStyle(FachuanColor.statusRedFg)
                    .lineLimit(3)
                    .fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 0)
                if let onRetry {
                    Button(action: onRetry) {
                        Text("重试")
                            .font(.system(size: 11, weight: .semibold))
                            .foregroundStyle(FachuanColor.statusRedFg)
                            .padding(.horizontal, 6)
                            .frame(height: 20)
                            .contentShape(RoundedRectangle(cornerRadius: 5, style: .continuous))
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel("重试")
                    .accessibilityIdentifier("menubar.error.retry")
                }
                if let onDismiss {
                    Button(action: onDismiss) {
                        Image(systemName: "xmark")
                            .font(.system(size: 9, weight: .bold))
                            .foregroundStyle(FachuanColor.statusRedFg)
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel("关闭提示")
                }
            }
            .padding(.horizontal, 8)
            .padding(.vertical, 6)
            .background(FachuanColor.statusRedBg, in: RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
                    .strokeBorder(FachuanColor.statusRed.opacity(0.35), lineWidth: 0.75)
            )
            .accessibilityElement(children: .combine)
        }
    }
}

public struct MenuBarEmptyState: View {
    public let symbol: String
    public let title: String
    public let detail: String?

    public init(symbol: String, title: String, detail: String? = nil) {
        self.symbol = symbol
        self.title = title
        self.detail = detail
    }

    public var body: some View {
        VStack(spacing: 6) {
            Image(systemName: symbol)
                .font(.system(size: 22, weight: .light))
                .foregroundStyle(FachuanColor.mutedForeground)
                .accessibilityHidden(true)
            Text(title)
                .font(.system(size: 12, weight: .medium))
                .foregroundStyle(FachuanColor.mutedForeground)
            if let detail, !detail.isEmpty {
                Text(detail)
                    .font(.system(size: 11))
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .multilineTextAlignment(.center)
            }
        }
        .padding(20)
        .frame(maxWidth: .infinity)
    }
}

/// 搜索输入框（统一外观）。
/// 原型 `.search-wrap`：29pt 高、圆角 8、pane-card-strong 底 + border 描边。
public struct MenuBarSearchField: View {
    public let placeholder: String
    @Binding public var text: String

    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.accessibilityReduceTransparency) private var reduceTransparency

    public init(_ placeholder: String, text: Binding<String>) {
        self.placeholder = placeholder
        self._text = text
    }

    private var subtle: Color {
        MenuBarTheme().fgSubtle(for: colorScheme)
    }

    public var body: some View {
        HStack(spacing: 6) {
            Image(systemName: "magnifyingglass")
                .font(.system(size: 11))
                .foregroundStyle(subtle)
                .accessibilityHidden(true)
            TextField("", text: $text, prompt: Text(placeholder).foregroundStyle(subtle))
                .textFieldStyle(.plain)
                .font(.system(size: 12))
                .foregroundStyle(MenuBarTheme().fg(for: colorScheme))
            if !text.isEmpty {
                Button {
                    text = ""
                } label: {
                    Image(systemName: "xmark.circle.fill")
                        .font(.system(size: 11))
                        .foregroundStyle(subtle)
                }
                .buttonStyle(.plain)
                .accessibilityLabel("清除搜索")
            }
        }
        .padding(.horizontal, 9)
        .frame(height: 29)
        .background {
            let shape = RoundedRectangle(cornerRadius: 8, style: .continuous)
            if reduceTransparency {
                shape.fill(FachuanColor.card)
            } else {
                shape.fill(colorScheme == .dark ? Color(hex: 0x131E29).opacity(0.86) : Color.white.opacity(0.88))
            }
        }
        .overlay(
            RoundedRectangle(cornerRadius: 8, style: .continuous)
                .strokeBorder(
                    colorScheme == .dark ? Color(hex: 0x82A8BA).opacity(0.24) : Color(hex: 0x7C94AE).opacity(0.28),
                    lineWidth: 1
                )
        )
    }
}

// MARK: - Toast & Focus

/// 悬浮 toast 消息（窗口底部覆盖层，不参与布局）。
public struct MenuBarToastMessage: Equatable, Identifiable, Sendable {
    public enum Style: Equatable, Sendable {
        case success
        case error
        case info
    }

    public let id = UUID()
    public let text: String
    public let style: Style

    public init(text: String, style: Style = .success) {
        self.text = text
        self.style = style
    }

    public static func == (lhs: MenuBarToastMessage, rhs: MenuBarToastMessage) -> Bool {
        lhs.text == rhs.text && lhs.style == rhs.style
    }
}

public struct MenuBarToastView: View {
    public let toast: MenuBarToastMessage?
    public let theme: MenuBarTheme

    @Environment(\.colorScheme) private var colorScheme

    public init(toast: MenuBarToastMessage?, theme: MenuBarTheme) {
        self.toast = toast
        self.theme = theme
    }

    public var body: some View {
        if let toast {
            Text(toast.text)
                .font(.system(size: 12, weight: .medium))
                .foregroundStyle(Color(hex: 0xF4F7F5))
                .lineLimit(1)
                .padding(.horizontal, 15)
                .padding(.vertical, 8)
                .background(Color(hex: 0x101A24).opacity(0.94), in: Capsule())
                .overlay(Capsule().strokeBorder(theme.goldBorder(for: colorScheme), lineWidth: 1))
                .shadow(color: Color.black.opacity(0.28), radius: 15, x: 0, y: 10)
                .transition(.opacity)
                .accessibilityElement(children: .combine)
        }
    }
}

/// 通用「复制下载文件到剪贴板」状态文案：成功 / 不支持降级文件名 / 失败。
@MainActor
public enum MenuBarCopyOutcome {
    case copied
    case fallback(filename: String)
    case failed
}

/// 菜单栏内所有文本输入框/文本编辑区共用同一焦点标志：任一处持有焦点时禁止自动进入休憩态。
@MainActor
@Observable
public final class MenuBarFocusTracker {
    public var textInputFocused: Bool = false

    public init() {}

    public func setTextInputFocused(_ focused: Bool) {
        textInputFocused = focused
    }
}
