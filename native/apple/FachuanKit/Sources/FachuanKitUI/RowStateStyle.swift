// 侧栏 / 列表行统一状态样式：rest / hover / selected / pressed / keyboardFocus。
// 状态求解是纯值逻辑（FachuanKitTests 覆盖），颜色与描边只走 FachuanColor 语义令牌，
// 避免每个列表各写一份「选中三元 / 悬停三元」导致选中、按下、键盘焦点表现不一致。
import SwiftUI

/// 一行的视觉状态（互斥，由 `FachuanRowStateResolver` 按优先级求解）。
public enum FachuanRowState: String, CaseIterable, Sendable {
    /// 静止：透明底。
    case rest
    /// 鼠标悬停：侧栏悬停色 0.7。
    case hover
    /// 当前选中（含「当前分组」高亮）：侧栏选中色。
    case selected
    /// 按下：比选中再重一档（0.85），给出即时按压反馈。
    case pressed
    /// 键盘焦点：悬停底色 + 2pt 焦点描边（描边色 `borderStrong`，WCAG 1.4.11 ≥ 3:1）。
    case keyboardFocus
}

/// 状态求解输入（来自视图：是否选中 / 悬停 / 按钮按下 / 键盘焦点）。
public struct FachuanRowStateInput: Equatable, Sendable {
    public var isSelected: Bool
    public var isHovered: Bool
    public var isPressed: Bool
    public var isKeyboardFocused: Bool

    public init(
        isSelected: Bool = false,
        isHovered: Bool = false,
        isPressed: Bool = false,
        isKeyboardFocused: Bool = false
    ) {
        self.isSelected = isSelected
        self.isHovered = isHovered
        self.isPressed = isPressed
        self.isKeyboardFocused = isKeyboardFocused
    }
}

/// 求解结果：底色状态 + 是否绘制焦点描边（焦点描边与底色正交，选中行聚焦时也要看得见）。
public struct FachuanRowAppearance: Equatable, Sendable {
    public let state: FachuanRowState
    public let showsFocusRing: Bool

    public init(state: FachuanRowState, showsFocusRing: Bool) {
        self.state = state
        self.showsFocusRing = showsFocusRing
    }
}

public enum FachuanRowStateResolver {
    /// 优先级：pressed > selected > keyboardFocus > hover > rest。
    /// - pressed 覆盖 selected：按下必须有反馈，不能因为已选中就「点下去没反应」。
    /// - selected 覆盖 hover：当前会话/当前分组不因鼠标划过而退档。
    /// - keyboardFocus 覆盖 hover：键盘焦点必须可辨，不能只剩鼠标悬停色。
    public static func resolve(_ input: FachuanRowStateInput) -> FachuanRowState {
        if input.isPressed { return .pressed }
        if input.isSelected { return .selected }
        if input.isKeyboardFocused { return .keyboardFocus }
        if input.isHovered { return .hover }
        return .rest
    }

    public static func appearance(for input: FachuanRowStateInput) -> FachuanRowAppearance {
        FachuanRowAppearance(state: resolve(input), showsFocusRing: input.isKeyboardFocused)
    }
}

public extension FachuanRowState {
    /// 行底色：全部复用 `FachuanColor` 既有侧栏令牌（对比度门禁已覆盖）。
    var background: Color {
        switch self {
        case .rest: return .clear
        case .hover: return FachuanColor.sidebarHover
        case .selected: return FachuanColor.sidebarActive
        case .pressed: return FachuanColor.sidebarActive
        case .keyboardFocus: return FachuanColor.sidebarHover
        }
    }

    /// 键盘焦点描边宽度（pt）；非键盘焦点为 0。
    var focusRingWidth: CGFloat {
        self == .keyboardFocus ? Self.keyboardFocusRingWidth : 0
    }

    static let keyboardFocusRingWidth: CGFloat = 2
}

private struct FachuanRowStateModifier: ViewModifier {
    let input: FachuanRowStateInput
    let cornerRadius: CGFloat
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    func body(content: Content) -> some View {
        let appearance = FachuanRowStateResolver.appearance(for: input)
        let shape = RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
        content
            .background {
                ZStack {
                    shape.fill(appearance.state.background)
                    if appearance.state == .pressed {
                        shape.fill(FachuanColor.foreground.opacity(0.05))
                    }
                }
            }
            .overlay {
                if appearance.showsFocusRing {
                    shape
                        .strokeBorder(
                            FachuanColor.borderStrong,
                            lineWidth: FachuanRowState.keyboardFocusRingWidth
                        )
                }
            }
            .animation(FachuanMotion.animation(.easeOut(duration: 0.12), reduceMotion: reduceMotion), value: appearance.state)
            .textSelection(.disabled)
            .contentShape(Rectangle())
            .fachuanInteractivePointer()
    }
}

private struct FachuanInteractivePointerModifier: ViewModifier {
    func body(content: Content) -> some View {
        #if os(macOS)
        if #available(macOS 15.0, *) {
            content.pointerStyle(.link)
        } else {
            content
        }
        #else
        content
        #endif
    }
}

public extension View {
    /// macOS 15+ 显式声明可点击手形指针，避免从输入区/隐藏 WebView 移入侧栏按钮时残留 IBeam 选字光标。
    func fachuanInteractivePointer() -> some View {
        modifier(FachuanInteractivePointerModifier())
    }
    /// 统一行状态样式：底色由 `FachuanRowStateResolver` 决定，键盘焦点时叠加焦点描边。
    func fachuanRowState(
        _ input: FachuanRowStateInput,
        cornerRadius: CGFloat = FachuanRadius.ctl
    ) -> some View {
        modifier(FachuanRowStateModifier(input: input, cornerRadius: cornerRadius))
    }
}

/// 侧栏行按钮样式：把 `ButtonStyle.Configuration.isPressed` 并入状态机，
/// 保持 `.plain` 的布局自由度（28pt 行高 / 自定义 padding 不变），同时补上按下态。
public struct FachuanRowButtonStyle: ButtonStyle {
    public var isSelected: Bool
    public var isHovered: Bool
    public var isKeyboardFocused: Bool
    public var cornerRadius: CGFloat

    public init(
        isSelected: Bool = false,
        isHovered: Bool = false,
        isKeyboardFocused: Bool = false,
        cornerRadius: CGFloat = FachuanRadius.ctl
    ) {
        self.isSelected = isSelected
        self.isHovered = isHovered
        self.isKeyboardFocused = isKeyboardFocused
        self.cornerRadius = cornerRadius
    }

    public func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .fachuanRowState(
                FachuanRowStateInput(
                    isSelected: isSelected,
                    isHovered: isHovered,
                    isPressed: configuration.isPressed,
                    isKeyboardFocused: isKeyboardFocused
                ),
                cornerRadius: cornerRadius
            )
    }
}
