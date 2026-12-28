// MAC-03：窗内左右双会话并排对照容器（⌘D / ⌘⇧W）与窗口置顶的纯值状态。
// 双端可编译；不引用 CopilotStore / AppModel，只接收 `@ViewBuilder` 内容与纯值标题/选中态。
import Foundation
import SwiftUI

/// 分屏侧别（纯值）。
public enum SplitPaneSide: String, CaseIterable, Hashable, Sendable {
    case primary
    case secondary

    public var defaultTitle: String {
        switch self {
        case .primary: return "主会话"
        case .secondary: return "对照会话"
        }
    }
}

/// 分屏布局纯值决策：宽屏（扣掉共享成果区后的内容区 `≥ 1040pt`）才双栏，否则自动退回单栏切换条。
public struct SplitPaneLayoutDecision: Equatable, Sendable {
    public static let splitThreshold: CGFloat = 1040
    public static let dividerWidth: CGFloat = 1

    public let containerWidth: CGFloat
    public let availableWidth: CGFloat
    public let usesTwoColumns: Bool
    public let showsCompactSwitcher: Bool
    public let paneWidth: CGFloat

    public init(containerWidth: CGFloat, availableWidth: CGFloat, usesTwoColumns: Bool,
                showsCompactSwitcher: Bool, paneWidth: CGFloat) {
        self.containerWidth = containerWidth
        self.availableWidth = availableWidth
        self.usesTwoColumns = usesTwoColumns
        self.showsCompactSwitcher = showsCompactSwitcher
        self.paneWidth = paneWidth
    }

    /// - Parameters:
    ///   - containerWidth: 容器总宽（含右侧共享成果区）。
    ///   - splitEnabled: 用户/菜单是否开启双会话对照。
    ///   - workspaceWidth: 右侧共享成果区宽度（0 = 未展开）。
    public static func decide(
        containerWidth: CGFloat,
        splitEnabled: Bool,
        workspaceWidth: CGFloat = 0
    ) -> SplitPaneLayoutDecision {
        let width = containerWidth.isFinite ? max(0, containerWidth) : 0
        let requestedWorkspace = workspaceWidth.isFinite ? max(0, workspaceWidth) : 0
        let resolvedWorkspace = min(requestedWorkspace, width)
        let workspaceReserve = resolvedWorkspace > 0 ? min(width, resolvedWorkspace + dividerWidth) : 0
        let available = max(0, width - workspaceReserve)
        let twoColumns = splitEnabled && available >= splitThreshold
        let paneWidth = twoColumns ? max(0, (available - dividerWidth) / 2) : available
        return SplitPaneLayoutDecision(
            containerWidth: width,
            availableWidth: available,
            usesTwoColumns: twoColumns,
            showsCompactSwitcher: splitEnabled && !twoColumns,
            paneWidth: paneWidth
        )
    }
}

/// 窗口置顶状态纯值（`NSWindow.level` 的平台无关投影，供单测；AppKit 桥在 `Apps/macOS/WindowTabbingCoordinator.swift`）。
public enum WindowPinLevel: Equatable, Sendable {
    case normal
    case floating
}

public struct WindowPinState: Equatable, Sendable {
    public let isPinned: Bool

    public init(isPinned: Bool = false) {
        self.isPinned = isPinned
    }

    public init(level: WindowPinLevel) {
        self.isPinned = level == .floating
    }

    public var level: WindowPinLevel { isPinned ? .floating : .normal }
    public var toggled: WindowPinState { WindowPinState(isPinned: !isPinned) }
    public var actionTitle: String { isPinned ? "取消置顶窗口" : "置顶当前窗口" }
    public var statusText: String { isPinned ? "已置顶" : "未置顶" }
    public var symbolName: String { isPinned ? "pin.fill" : "pin" }
}

/// 当前窗口分屏命令处理器（由 `CopilotScreen` 注入，`FachuanCommands` 经 `@FocusedValue` 路由到前台窗口）。
public struct FachuanSplitCommandHandler {
    public var isSplitEnabled: Bool
    public var selectedSide: SplitPaneSide
    public var toggleSplit: () -> Void
    public var exitSplit: () -> Void
    public var selectSide: (SplitPaneSide) -> Void

    public init(
        isSplitEnabled: Bool = false,
        selectedSide: SplitPaneSide = .primary,
        toggleSplit: @escaping () -> Void = {},
        exitSplit: @escaping () -> Void = {},
        selectSide: @escaping (SplitPaneSide) -> Void = { _ in }
    ) {
        self.isSplitEnabled = isSplitEnabled
        self.selectedSide = selectedSide
        self.toggleSplit = toggleSplit
        self.exitSplit = exitSplit
        self.selectSide = selectSide
    }
}

public struct FachuanSplitCommandHandlerKey: FocusedValueKey {
    public typealias Value = FachuanSplitCommandHandler
}

public extension FocusedValues {
    var fachuanSplitCommands: FachuanSplitCommandHandler? {
        get { self[FachuanSplitCommandHandlerKey.self] }
        set { self[FachuanSplitCommandHandlerKey.self] = newValue }
    }
}

public extension Notification.Name {
    /// 当前窗口切换同窗双会话分屏（⌘D）；`object`/`userInfo["fachuanWindowToken"]` 可选窗口令牌。
    static let fachuanToggleSplitConversation = Notification.Name("fachuanToggleSplitConversation")
    /// 退出当前窗口双会话分屏（⌘⇧W）。
    static let fachuanExitSplitConversation = Notification.Name("fachuanExitSplitConversation")
}

/// 左右双会话容器：宽屏并排（每栏独立内容闭包 + 活跃侧高亮），窄于阈值退回单栏切换条。
/// 右侧共享成果区通过 `workspace` 闭包传入，由父层按 `selectedSide` 路由两边引用；本容器不持有业务 Store。
public struct SplitConversationContainer<Primary: View, Secondary: View, Workspace: View>: View {
    private let isSplitEnabled: Bool
    private let workspaceWidth: CGFloat
    private let primaryTitle: String
    private let secondaryTitle: String
    @Binding private var selectedSide: SplitPaneSide
    private let onSelectedSideChange: ((SplitPaneSide) -> Void)?
    private let primary: () -> Primary
    private let secondary: () -> Secondary
    private let workspace: () -> Workspace

    public init(
        isSplitEnabled: Bool,
        workspaceWidth: CGFloat = 0,
        primaryTitle: String = SplitPaneSide.primary.defaultTitle,
        secondaryTitle: String = SplitPaneSide.secondary.defaultTitle,
        selectedSide: Binding<SplitPaneSide>,
        onSelectedSideChange: ((SplitPaneSide) -> Void)? = nil,
        @ViewBuilder primary: @escaping () -> Primary,
        @ViewBuilder secondary: @escaping () -> Secondary,
        @ViewBuilder workspace: @escaping () -> Workspace
    ) {
        self.isSplitEnabled = isSplitEnabled
        self.workspaceWidth = workspaceWidth
        self.primaryTitle = primaryTitle
        self.secondaryTitle = secondaryTitle
        self._selectedSide = selectedSide
        self.onSelectedSideChange = onSelectedSideChange
        self.primary = primary
        self.secondary = secondary
        self.workspace = workspace
    }

    /// 无右侧共享成果区的便捷构造（`Workspace == EmptyView`）。
    public init(
        isSplitEnabled: Bool,
        workspaceWidth: CGFloat = 0,
        primaryTitle: String = SplitPaneSide.primary.defaultTitle,
        secondaryTitle: String = SplitPaneSide.secondary.defaultTitle,
        selectedSide: Binding<SplitPaneSide>,
        onSelectedSideChange: ((SplitPaneSide) -> Void)? = nil,
        @ViewBuilder primary: @escaping () -> Primary,
        @ViewBuilder secondary: @escaping () -> Secondary
    ) where Workspace == EmptyView {
        self.init(
            isSplitEnabled: isSplitEnabled,
            workspaceWidth: workspaceWidth,
            primaryTitle: primaryTitle,
            secondaryTitle: secondaryTitle,
            selectedSide: selectedSide,
            onSelectedSideChange: onSelectedSideChange,
            primary: primary,
            secondary: secondary,
            workspace: { EmptyView() }
        )
    }

    public var body: some View {
        GeometryReader { proxy in
            let decision = SplitPaneLayoutDecision.decide(
                containerWidth: proxy.size.width,
                splitEnabled: isSplitEnabled,
                workspaceWidth: workspaceWidth
            )
            HStack(spacing: 0) {
                conversations(decision: decision)
                    .frame(width: decision.availableWidth)
                    .frame(maxHeight: .infinity)
                if workspaceWidth > 0 {
                    verticalDivider
                    workspace()
                        .frame(width: workspaceWidth)
                        .frame(maxHeight: .infinity)
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .leading)
        }
        .background(FachuanColor.background)
    }

    @ViewBuilder
    private func conversations(decision: SplitPaneLayoutDecision) -> some View {
        if decision.usesTwoColumns {
            HStack(spacing: 0) {
                pane(primary, side: .primary, isActive: selectedSide == .primary)
                    .frame(width: decision.paneWidth)
                    .frame(maxHeight: .infinity)
                verticalDivider
                pane(secondary, side: .secondary, isActive: selectedSide == .secondary)
                    .frame(width: decision.paneWidth)
                    .frame(maxHeight: .infinity)
            }
        } else if decision.showsCompactSwitcher {
            VStack(spacing: 0) {
                compactSwitcher
                horizontalDivider
                if selectedSide == .primary {
                    primary()
                } else {
                    secondary()
                }
            }
        } else {
            primary()
        }
    }

    private func pane<Content: View>(_ content: () -> Content, side: SplitPaneSide, isActive: Bool) -> some View {
        content()
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
            .overlay(alignment: .top) {
                Rectangle()
                    .fill(isActive ? FachuanColor.primary : Color.clear)
                    .frame(height: 2)
                    .accessibilityHidden(true)
            }
            .accessibilityIdentifier("split.pane.\(side.rawValue)")
    }

    private var compactSwitcher: some View {
        HStack(spacing: FachuanSpacing.xs) {
            ForEach(SplitPaneSide.allCases, id: \.self) { side in
                let active = side == selectedSide
                Button {
                    select(side)
                } label: {
                    Text(title(for: side))
                        .fachuanFont(.small, weight: active ? .semibold : .regular)
                        .foregroundStyle(active ? FachuanColor.foreground : FachuanColor.mutedForeground)
                        .padding(.horizontal, FachuanSpacing.md)
                        .padding(.vertical, FachuanSpacing.xs)
                        .background(
                            RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
                                .fill(active ? FachuanColor.sidebarActive : Color.clear)
                        )
                        .contentShape(RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous))
                }
                .buttonStyle(.plain)
                .accessibilityLabel(title(for: side))
                .accessibilityAddTraits(active ? [.isSelected] : [])
                .accessibilityIdentifier("split.switcher.\(side.rawValue)")
                .help(title(for: side))
            }
            Spacer(minLength: 0)
        }
        .padding(.horizontal, FachuanSpacing.sm)
        .padding(.vertical, FachuanSpacing.xs)
        .background(FachuanColor.muted)
        .accessibilityIdentifier("split.compactSwitcher")
    }

    private var verticalDivider: some View {
        Rectangle()
            .fill(FachuanColor.border)
            .frame(width: SplitPaneLayoutDecision.dividerWidth)
            .frame(maxHeight: .infinity)
            .accessibilityHidden(true)
    }

    private var horizontalDivider: some View {
        Rectangle()
            .fill(FachuanColor.border)
            .frame(height: SplitPaneLayoutDecision.dividerWidth)
            .accessibilityHidden(true)
    }

    private func title(for side: SplitPaneSide) -> String {
        let raw = side == .primary ? primaryTitle : secondaryTitle
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? side.defaultTitle : trimmed
    }

    private func select(_ side: SplitPaneSide) {
        guard side != selectedSide else { return }
        selectedSide = side
        onSelectedSideChange?(side)
    }
}
