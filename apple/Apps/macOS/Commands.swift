import SwiftUI

/// macOS 菜单栏命令（主会话在 `FachuanApp` 挂 `.commands { FachuanCommands() }`）。
///
/// 命令本身不改状态：只发 `Notification.Name.fachuan*`（定义在 `NotificationCenterBridge.swift`），
/// 由 `BotTabView` 等同进程视图监听执行——壳层与视图层不互相认识。
struct FachuanCommands: Commands {
    var body: some Commands {
        CommandGroup(replacing: .newItem) {
            Button("新建会话") {
                NotificationCenter.default.post(name: .fachuanNewSession, object: nil)
            }
            .keyboardShortcut("n", modifiers: .command)

            Button("搜索会话") {
                NotificationCenter.default.post(name: .fachuanFocusSearch, object: nil)
            }
            .keyboardShortcut("k", modifiers: .command)
        }
    }
}
