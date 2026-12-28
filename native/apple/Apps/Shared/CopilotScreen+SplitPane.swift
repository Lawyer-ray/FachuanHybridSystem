// W3-D / MAC-03：⌘D 同窗双会话对照接线（`SplitConversationContainer` 驱动的控制器 + 视图包装）。
//
// 本文件不改 `CopilotScreen.swift`（不在白名单）：主控只需在 `CopilotScreen.body` 里
// 用 `withSheets.splitPaneHost(controller: splitPane, ...) { ... }` 包住会话视图，
// 并在 `Commands.swift` 给 `FachuanSplitCommandHandler` 挂 ⌘D 菜单项（见回报 snippet）。
import Foundation
import Observation
import SwiftUI
import FachuanKit
import FachuanKitUI

/// 同窗双会话对照控制器：纯状态 + 动作（主控用 `@State` 持有在 `CopilotScreen` 内）。
@MainActor
@Observable
final class SplitPaneController {
    var isEnabled: Bool
    var selectedSide: SplitPaneSide
    /// 对照栏当前选中的会话 id（由主控维护；控制器本身不持有 Store）。
    var secondarySessionID: String?

    init(
        isEnabled: Bool = false,
        selectedSide: SplitPaneSide = .primary,
        secondarySessionID: String? = nil
    ) {
        self.isEnabled = isEnabled
        self.selectedSide = selectedSide
        self.secondarySessionID = secondarySessionID
    }

    /// 当前窗口分屏命令处理器：经 `.focusedSceneValue(\.fachuanSplitCommands, ...)` 路由给菜单（⌘D / ⌘⇧W）。
    var commandHandler: FachuanSplitCommandHandler {
        FachuanSplitCommandHandler(
            isSplitEnabled: isEnabled,
            selectedSide: selectedSide,
            toggleSplit: { self.toggle() },
            exitSplit: { self.exit() },
            selectSide: { side in self.select(side) }
        )
    }

    func toggle() {
        isEnabled.toggle()
        if !isEnabled { selectedSide = .primary }
    }

    func exit() {
        isEnabled = false
        selectedSide = .primary
    }

    func select(_ side: SplitPaneSide) {
        guard side != selectedSide else { return }
        selectedSide = side
    }

    /// 与容器共用的宽/窄布局判定（扣掉共享成果区后不足 1040pt 退回单栏切换条）。
    func layoutDecision(containerWidth: CGFloat, workspaceWidth: CGFloat = 0) -> SplitPaneLayoutDecision {
        SplitPaneLayoutDecision.decide(
            containerWidth: containerWidth,
            splitEnabled: isEnabled,
            workspaceWidth: workspaceWidth
        )
    }

    /// 窗口级通知入口（⌘D 切换 / ⌘⇧W 退出）；按窗口令牌与标签激活态双门控，无令牌不响应。
    @discardableResult
    func handleNotification(
        _ name: Notification.Name,
        object: Any?,
        userInfo: [AnyHashable: Any]?,
        windowToken: UUID?,
        isActive: Bool
    ) -> Bool {
        guard SessionWindowNotification.shouldHandle(
            notificationObject: object,
            userInfo: userInfo,
            windowToken: windowToken,
            isActive: isActive
        ) else { return false }
        switch name {
        case .fachuanToggleSplitConversation:
            toggle()
            return true
        case .fachuanExitSplitConversation:
            exit()
            return true
        default:
            return false
        }
    }
}

/// ⌘D 首次打开时对照栏的默认会话选择（纯值）：优先选**不是当前会话**的最近一条。
enum SplitPaneSessionPlan {
    static func defaultSecondarySessionID(sessions: [AgentSession], excluding currentID: String?) -> String? {
        sessions.first(where: { $0.sessionId != currentID })?.sessionId
    }
}

/// `SplitConversationContainer` 的接线宿主：绑定控制器、双栏内容闭包与窗口级命令 / 通知。
/// 隐私锁激活时强制退回单栏（`isSplitEnabled == false`），并在锁屏瞬间退出双栏态。
struct CopilotSplitPaneHost<Primary: View, Secondary: View, Workspace: View>: View {
    let controller: SplitPaneController
    let windowToken: UUID?
    let isActive: Bool
    let workspaceWidth: CGFloat
    let primaryTitle: String
    let secondaryTitle: String
    private let primary: () -> Primary
    private let secondary: () -> Secondary
    private let workspace: () -> Workspace
    @Environment(\.fachuanPrivacyShielded) private var environmentPrivacyShielded

    init(
        controller: SplitPaneController,
        windowToken: UUID?,
        isActive: Bool,
        workspaceWidth: CGFloat = 0,
        primaryTitle: String = SplitPaneSide.primary.defaultTitle,
        secondaryTitle: String = SplitPaneSide.secondary.defaultTitle,
        @ViewBuilder primary: @escaping () -> Primary,
        @ViewBuilder secondary: @escaping () -> Secondary,
        @ViewBuilder workspace: @escaping () -> Workspace
    ) {
        self.controller = controller
        self.windowToken = windowToken
        self.isActive = isActive
        self.workspaceWidth = workspaceWidth
        self.primaryTitle = primaryTitle
        self.secondaryTitle = secondaryTitle
        self.primary = primary
        self.secondary = secondary
        self.workspace = workspace
    }

    private var isShielded: Bool {
        environmentPrivacyShielded || FachuanFilePreviewAccess.isPrivacyShielded()
    }

    var body: some View {
        @Bindable var controller = controller
        SplitConversationContainer(
            isSplitEnabled: controller.isEnabled && !isShielded,
            workspaceWidth: workspaceWidth,
            primaryTitle: primaryTitle,
            secondaryTitle: secondaryTitle,
            selectedSide: $controller.selectedSide
        ) {
            primary()
        } secondary: {
            secondary()
        } workspace: {
            workspace()
        }
        .focusedSceneValue(\.fachuanSplitCommands, isActive ? controller.commandHandler : nil)
        .onReceive(NotificationCenter.default.publisher(for: .fachuanToggleSplitConversation)) { note in
            _ = controller.handleNotification(
                .fachuanToggleSplitConversation,
                object: note.object,
                userInfo: note.userInfo,
                windowToken: windowToken,
                isActive: isActive
            )
        }
        .onReceive(NotificationCenter.default.publisher(for: .fachuanExitSplitConversation)) { note in
            _ = controller.handleNotification(
                .fachuanExitSplitConversation,
                object: note.object,
                userInfo: note.userInfo,
                windowToken: windowToken,
                isActive: isActive
            )
        }
        .onChange(of: isShielded) { _, shielded in
            if shielded { controller.exit() }
        }
    }
}

extension CopilotScreen {
    /// 主控接线入口：用同窗双会话对照容器包住主会话内容（含右侧共享成果区）。
    func splitPaneHost<Primary: View, Secondary: View, Workspace: View>(
        controller: SplitPaneController,
        workspaceWidth: CGFloat = 0,
        primaryTitle: String = SplitPaneSide.primary.defaultTitle,
        secondaryTitle: String = SplitPaneSide.secondary.defaultTitle,
        @ViewBuilder primary: @escaping () -> Primary,
        @ViewBuilder secondary: @escaping () -> Secondary,
        @ViewBuilder workspace: @escaping () -> Workspace
    ) -> some View {
        CopilotSplitPaneHost(
            controller: controller,
            windowToken: commandWindowToken,
            isActive: isActive,
            workspaceWidth: workspaceWidth,
            primaryTitle: primaryTitle,
            secondaryTitle: secondaryTitle,
            primary: primary,
            secondary: secondary,
            workspace: workspace
        )
    }

    /// 无共享成果区时的便捷重载（常规双栏：左右各一栏会话）。
    func splitPaneHost<Primary: View, Secondary: View>(
        controller: SplitPaneController,
        workspaceWidth: CGFloat = 0,
        primaryTitle: String = SplitPaneSide.primary.defaultTitle,
        secondaryTitle: String = SplitPaneSide.secondary.defaultTitle,
        @ViewBuilder primary: @escaping () -> Primary,
        @ViewBuilder secondary: @escaping () -> Secondary
    ) -> some View {
        CopilotSplitPaneHost(
            controller: controller,
            windowToken: commandWindowToken,
            isActive: isActive,
            workspaceWidth: workspaceWidth,
            primaryTitle: primaryTitle,
            secondaryTitle: secondaryTitle,
            primary: primary,
            secondary: secondary,
            workspace: { EmptyView() }
        )
    }
}
