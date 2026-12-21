import AppKit
import SwiftUI
import FachuanKit
import FachuanKitUI

struct FachuanTabSwitchKey: FocusedValueKey {
    typealias Value = (Bool) -> Void
}

extension FocusedValues {
    var fachuanSwitchTab: ((Bool) -> Void)? {
        get { self[FachuanTabSwitchKey.self] }
        set { self[FachuanTabSwitchKey.self] = newValue }
    }
}

/// macOS 菜单栏命令（主会话在 `FachuanApp` 挂 `.commands { FachuanCommands() }`）。
///
/// 主路径：`@FocusedValue` 读取当前前台窗口 `BotTabView` 注入的命令处理器，只落到该窗口；
/// 处理器不可用时才发定向兜底通知，并带 key window 的窗口令牌，不再无目标全局广播。
struct FachuanCommands: Commands {
    @FocusedValue(\.fachuanWindowCommands) private var windowCommands
    @FocusedValue(\.fachuanSwitchTab) private var switchTab

    var body: some Commands {
        CommandGroup(replacing: .newItem) {
            Button("新建会话") {
                performNewSession()
            }
            .keyboardShortcut("n", modifiers: .command)

            Button("命令面板") {
                performOpenCommandPalette()
            }
            .keyboardShortcut("k", modifiers: .command)

            Button("在当前会话查找") {
                performFindInSession()
            }
            .keyboardShortcut("f", modifiers: .command)

            Divider()

            Button("停止生成") {
                performStopStreaming()
            }
            .keyboardShortcut(".", modifiers: .command)

            Button("任务中心") {
                performOpenTaskCenter()
            }
            .keyboardShortcut("t", modifiers: [.command, .shift])
        }

        CommandGroup(after: .sidebar) {
            Button("显示 / 隐藏成果区") {
                performToggleInspector()
            }
            .keyboardShortcut("\\", modifiers: .command)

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
    }

    private func performNewSession() {
        if let windowCommands {
            windowCommands.newSession()
            return
        }
        postFallback(.fachuanNewSession)
    }

    private func performOpenCommandPalette() {
        if let windowCommands {
            windowCommands.openCommandPalette()
            return
        }
        postFallback(.fachuanOpenCommandPalette)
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

    /// FocusedValue 不可用（如焦点在非 SwiftUI 视图）时的兜底：只发给当前 key window 的 Bot 令牌。
    private func postFallback(_ name: Notification.Name) {
        guard let token = NSApp.keyWindow?.fachuanWindowToken else { return }
        SessionWindowNotification.post(name, windowToken: token)
    }
}
