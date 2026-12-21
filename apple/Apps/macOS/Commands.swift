import AppKit
import SwiftUI
import FachuanKit
import FachuanKitUI

/// macOS 菜单栏命令（主会话在 `FachuanApp` 挂 `.commands { FachuanCommands() }`）。
///
/// 主路径：`@FocusedValue` 读取当前前台窗口 `BotTabView` 注入的命令处理器，只落到该窗口；
/// 处理器不可用时才发定向兜底通知，并带 key window 的窗口令牌，不再无目标全局广播。
struct FachuanCommands: Commands {
    @FocusedValue(\.fachuanWindowCommands) private var windowCommands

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

    /// FocusedValue 不可用（如焦点在非 SwiftUI 视图）时的兜底：只发给当前 key window 的 Bot 令牌。
    private func postFallback(_ name: Notification.Name) {
        guard let token = NSApp.keyWindow?.fachuanWindowToken else { return }
        SessionWindowNotification.post(name, windowToken: token)
    }
}
