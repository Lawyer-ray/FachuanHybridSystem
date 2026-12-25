// 窗口级 Bot 命令处理器与侧栏环境上下文（从 SessionListView 拆出）。
import SwiftUI
import FachuanKit

extension Notification.Name {
    /// 与 App 层 `Notification.Name.fachuanFocusSearch` 同名字符串（跨模块按字符串汇合）。
    static let fachuanSidebarFocusSearch = Notification.Name("fachuanFocusSearch")
}

/// 当前窗口的 Bot 命令处理器：由 `BotTabView` 用 `focusedSceneValue` 注入，
/// macOS 菜单命令（`FachuanCommands`）经 `@FocusedValue` 只调用前台窗口的处理器。
public struct FachuanWindowCommandHandler {
    public var windowToken: UUID
    /// 菜单启用性/动态标题需要的只读窗口状态（由 `CopilotScreen` 随视图刷新重新注入）。
    public var isStreaming: Bool
    public var inspectorOpen: Bool
    public var newSession: () -> Void
    public var openCommandPalette: () -> Void
    public var focusSearch: (() -> Void)?
    public var findInSession: (() -> Void)?
    public var stopStreaming: (() -> Void)?
    public var toggleInspector: (() -> Void)?
    public var openTaskCenter: (() -> Void)?

    public init(
        windowToken: UUID,
        isStreaming: Bool = false,
        inspectorOpen: Bool = false,
        newSession: @escaping () -> Void,
        openCommandPalette: @escaping () -> Void,
        focusSearch: (() -> Void)? = nil,
        findInSession: (() -> Void)? = nil,
        stopStreaming: (() -> Void)? = nil,
        toggleInspector: (() -> Void)? = nil,
        openTaskCenter: (() -> Void)? = nil
    ) {
        self.windowToken = windowToken
        self.isStreaming = isStreaming
        self.inspectorOpen = inspectorOpen
        self.newSession = newSession
        self.openCommandPalette = openCommandPalette
        self.focusSearch = focusSearch
        self.findInSession = findInSession
        self.stopStreaming = stopStreaming
        self.toggleInspector = toggleInspector
        self.openTaskCenter = openTaskCenter
    }
}

public struct FachuanWindowCommandHandlerKey: FocusedValueKey {
    public typealias Value = FachuanWindowCommandHandler
}

public extension FocusedValues {
    var fachuanWindowCommands: FachuanWindowCommandHandler? {
        get { self[FachuanWindowCommandHandlerKey.self] }
        set { self[FachuanWindowCommandHandlerKey.self] = newValue }
    }
}

/// Bot 窗口经环境透传给 `SessionListView` 的窗口级上下文（令牌 / 账号 / 待办 / 回调）。
/// 值随窗口与登录态创建，标记 `@unchecked Sendable` 仅供 SwiftUI 环境传递。
public struct SessionCommandContext: @unchecked Sendable {
    public var windowToken: UUID?
    public var accountKey: String?
    public var pendingSessionIds: Set<String>
    public var runningSessionIds: Set<String>
    public var onOpenTaskCenter: (() -> Void)?
    public var onLoadFolder: ((SessionScope, String) async -> FolderEntries)?
    /// 所在标签是否激活（Web 标签下 Bot 视图仍在视图树内，命令通知须按此拦截）。
    public var isActive: Bool

    public init(
        windowToken: UUID? = nil,
        isActive: Bool = true,
        accountKey: String? = nil,
        pendingSessionIds: Set<String> = [],
        runningSessionIds: Set<String> = [],
        onOpenTaskCenter: (() -> Void)? = nil,
        onLoadFolder: ((SessionScope, String) async -> FolderEntries)? = nil
    ) {
        self.windowToken = windowToken
        self.isActive = isActive
        self.accountKey = accountKey
        self.pendingSessionIds = pendingSessionIds
        self.runningSessionIds = runningSessionIds
        self.onOpenTaskCenter = onOpenTaskCenter
        self.onLoadFolder = onLoadFolder
    }
}

private struct SessionCommandContextKey: EnvironmentKey {
    static let defaultValue = SessionCommandContext()
}

public extension EnvironmentValues {
    var sessionCommandContext: SessionCommandContext {
        get { self[SessionCommandContextKey.self] }
        set { self[SessionCommandContextKey.self] = newValue }
    }
}
