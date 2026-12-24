import AppKit
import SwiftUI
import FachuanKit
import FachuanKitUI

struct FachuanTabSwitchKey: FocusedValueKey {
    typealias Value = (Bool) -> Void
}

struct FachuanOpenSettingsKey: FocusedValueKey {
    typealias Value = () -> Void
}

extension FocusedValues {
    var fachuanSwitchTab: ((Bool) -> Void)? {
        get { self[FachuanTabSwitchKey.self] }
        set { self[FachuanTabSwitchKey.self] = newValue }
    }

    var fachuanOpenSettings: (() -> Void)? {
        get { self[FachuanOpenSettingsKey.self] }
        set { self[FachuanOpenSettingsKey.self] = newValue }
    }
}

extension Notification.Name {
    static let fachuanOpenSettings = Notification.Name("fachuanOpenSettings")
}

/// macOS 菜单栏命令（主会话在 `FachuanApp` 挂 `.commands { FachuanCommands() }`）。
///
/// 主路径：`@FocusedValue` 读取当前前台窗口 `BotTabView` 注入的命令处理器，只落到该窗口；
/// 处理器不可用时才发定向兜底通知，并带 key window 的窗口令牌，不再无目标全局广播。
///
/// 菜单启用性与标题从当前前台窗口的处理器状态推导（HIG Menus：“Show people when a
/// menu item is unavailable.”；HIG The menu bar：“Ensure that each show/hide item title
/// reflects the current state of the corresponding view.”）：
/// - 只在「拿到处理器且处理器明确报告不可用」时 `.disabled`（如未流式时的「停止生成」）；
///   `@FocusedValue` 为 nil 时 fail-open 保持可用，让 `postFallback` 兜底可达（焦点在
///   WKWebView / NSTextView 等非 SwiftUI 视图时会取不到处理器）。标签级禁用必须由显式
///   标签键负责，不能用 `windowCommands == nil` 推断——它同时代表「Web 标签」与「焦点
///   不在 SwiftUI」，一刀切会把兜底路径变成死代码；
/// - 「显示 / 隐藏成果区」标题随 `inspectorOpen` 翻转，键位用 HIG 标准 `⌥⌘I`
///   （Option-Command-I — Display an inspector window.）。
struct FachuanCommands: Commands {
    let settings: SettingsStore
    @FocusedValue(\.fachuanWindowCommands) private var windowCommands
    @FocusedValue(\.fachuanSwitchTab) private var switchTab
    @FocusedValue(\.fachuanOpenSettings) private var openInWindowSettings
    @Environment(\.openWindow) private var openWindow

    /// 显式 init 必须写：结构体含 `private` 的 `@FocusedValue` 属性，合成的 memberwise init 会降为 private。
    init(settings: SettingsStore) {
        self.settings = settings
    }

    private var inspectorOpen: Bool { windowCommands?.inspectorOpen ?? false }
    /// 处理器缺失（焦点在非 SwiftUI 视图）时 fail-open：保持可用，交给 `postFallback` 定向兜底。
    private var canStopStreaming: Bool { windowCommands.map { $0.isStreaming } ?? true }
    private var canFindInSession: Bool { windowCommands.map { $0.findInSession != nil } ?? true }
    private var canToggleInspector: Bool { windowCommands.map { $0.toggleInspector != nil } ?? true }

    var body: some Commands {
        // App：⌘, 直接在当前主窗口内切入独立设置路由，不再弹出独立小设置窗。
        CommandGroup(replacing: .appSettings) {
            Button("设置…") {
                performOpenSettings()
            }
            .keyboardShortcut(",", modifiers: .command)
        }

        // File：新建（HIG 标准 ⌘N）+ 命令面板。
        CommandGroup(replacing: .newItem) {
            Button("新建会话") {
                performNewSession()
            }
            .keyboardShortcut("n", modifiers: .command)

            Button("新建独立办案窗口") {
                performOpenSecondaryWindow()
            }
            .keyboardShortcut("n", modifiers: [.command, .shift])

            Button("命令面板") {
                performOpenCommandPalette()
            }
            .keyboardShortcut("k", modifiers: .command)

            Button("聚焦会话搜索") {
                performFocusSearch()
            }
            .keyboardShortcut("f", modifiers: [.command, .option])
        }

        // File：会话级操作单独成组，避免和「新建」混在一起。
        CommandGroup(after: .newItem) {
            Button("停止生成") {
                performStopStreaming()
            }
            .keyboardShortcut(".", modifiers: .command)
            .disabled(!canStopStreaming)

            Divider()

            Button("任务中心") {
                performOpenTaskCenter()
            }
            .keyboardShortcut("t", modifiers: [.command, .shift])
        }

        // Edit：查找属于 Edit 菜单（HIG Keyboards：Command-F — Open a Find window.）。
        CommandGroup(after: .textEditing) {
            Button("在当前会话查找") {
                performFindInSession()
            }
            .keyboardShortcut("f", modifiers: .command)
            .disabled(!canFindInSession)
        }

        // View：成果区开关（动态标题 + ⌥⌘I）+ 顶层标签切换。
        CommandGroup(after: .sidebar) {
            Button(inspectorOpen ? "隐藏成果区" : "显示成果区") {
                performToggleInspector()
            }
            .keyboardShortcut("i", modifiers: [.option, .command])
            .disabled(!canToggleInspector)

            Divider()

            Button("切换到 Bot") {
                performSwitchTab(isBot: true)
            }
            .keyboardShortcut("1", modifiers: .command)

            Button("切换到 Web") {
                performSwitchTab(isBot: false)
            }
            .keyboardShortcut("2", modifiers: .command)
        }

        // View：界面字号（B0：只改原生 SwiftUI 界面乘数，默认 100%；⌘+ / ⌘− / ⌘0 到边界置灰）。
        CommandGroup(after: .toolbar) {
            Button("增大界面字号") {
                settings.textScale = FachuanTextScale.stepped(settings.textScale, by: FachuanTextScale.step)
            }
            .keyboardShortcut("+", modifiers: .command)
            .disabled(settings.textScale >= FachuanTextScale.range.upperBound - 0.001)

            Button("减小界面字号") {
                settings.textScale = FachuanTextScale.stepped(settings.textScale, by: -FachuanTextScale.step)
            }
            .keyboardShortcut("-", modifiers: .command)
            .disabled(settings.textScale <= FachuanTextScale.range.lowerBound + 0.001)

            Button("恢复默认字号") {
                settings.textScale = FachuanTextScale.defaultValue
            }
            .keyboardShortcut("0", modifiers: .command)
            .disabled(FachuanTextScale.isDefault(settings.textScale))
        }
    }

    private func performNewSession() {
        if let windowCommands {
            windowCommands.newSession()
            return
        }
        postFallback(.fachuanNewSession)
    }

    private func performOpenSecondaryWindow() {
        openWindow(id: "secondary-bot")
    }

    private func performOpenCommandPalette() {
        if let windowCommands {
            windowCommands.openCommandPalette()
            return
        }
        postFallback(.fachuanOpenCommandPalette)
    }

    private func performFocusSearch() {
        if let focus = windowCommands?.focusSearch {
            focus()
            return
        }
        postFallback(.fachuanFocusSearch)
    }

    private func performFindInSession() {
        if let find = windowCommands?.findInSession {
            find()
            return
        }
        postFallback(.fachuanFindInSession)
    }

    private func performStopStreaming() {
        if let stop = windowCommands?.stopStreaming {
            stop()
            return
        }
        postFallback(.fachuanStopStreaming)
    }

    private func performToggleInspector() {
        if let toggle = windowCommands?.toggleInspector {
            toggle()
            return
        }
        postFallback(.fachuanToggleInspector)
    }

    private func performOpenTaskCenter() {
        if let open = windowCommands?.openTaskCenter {
            open()
            return
        }
        postFallback(.fachuanOpenTaskCenter)
    }

    private func performSwitchTab(isBot: Bool) {
        if let switchTab {
            switchTab(isBot)
            return
        }
        NotificationCenter.default.post(
            name: .fachuanSwitchTab,
            object: nil,
            userInfo: ["tab": isBot ? "bot" : "web"]
        )
    }

    private func performOpenSettings() {
        if let openInWindowSettings {
            openInWindowSettings()
            return
        }
        if let mainWindow = NSApp.windows.first(where: {
            $0.identifier?.rawValue.hasPrefix("main-AppWindow") == true
        }) {
            if mainWindow.isMiniaturized { mainWindow.deminiaturize(nil) }
            mainWindow.makeKeyAndOrderFront(nil)
            NSApp.activate()
        } else {
            openWindow(id: "main")
            NSApp.activate()
        }
        NotificationCenter.default.post(name: .fachuanOpenSettings, object: nil)
    }

    /// FocusedValue 不可用（如焦点在非 SwiftUI 视图）时的兜底：只发给当前 key window 的 Bot 令牌。
    private func postFallback(_ name: Notification.Name) {
        guard let token = NSApp.keyWindow?.fachuanWindowToken else { return }
        SessionWindowNotification.post(name, windowToken: token)
    }
}
