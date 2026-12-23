#if os(macOS)
import AppKit
import Foundation

/// macOS 应用委托：从 `PushNotificationManager.swift`（共享文件）迁出，
/// 避免无宿主的 `FachuanBotTests` 链接 Sparkle（`AppUpdaterBridge`）。
final class FachuanMacAppDelegate: NSObject, NSApplicationDelegate {
    func applicationDidFinishLaunching(_ notification: Notification) {
        MetricKitObserver.shared.installIfNeeded()
        NSApp.servicesProvider = FachuanServicesProvider.shared
        // Sparkle 必须在 App 启动完成后才开始检查周期。
        AppUpdaterBridge.shared.start()
    }

    /// macOS 14 起恢复状态必须支持 NSSecureCoding（Ghostty 同款 `applicationSupportsSecureRestorableState` 返回 true）。
    func applicationSupportsSecureRestorableState(_ app: NSApplication) -> Bool {
        true
    }

    /// 深链与 LaunchServices 文件投递唯一入口：`fachuan://` 与 `file://` 一次拿全 `[URL]`。
    func application(_ application: NSApplication, open urls: [URL]) {
        Task { @MainActor in OpenEventBridge.shared.receive(urls) }
    }

    /// 主窗关闭后点 Dock 图标 / 外部唤起：只激活并唤起主窗，不在 reopen 里做重活。
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        Task { @MainActor in OpenEventBridge.shared.handleReopen(hasVisibleWindows: flag) }
        return true
    }

    func application(_ application: NSApplication, didRegisterForRemoteNotificationsWithDeviceToken deviceToken: Data) {
        Task { @MainActor in
            PushNotificationManager.shared.didRegister(deviceToken: deviceToken)
        }
    }

    func application(_ application: NSApplication, didFailToRegisterForRemoteNotificationsWithError error: Error) {
        Task { @MainActor in
            PushNotificationManager.shared.didFailToRegister(error)
        }
    }

    func application(_ application: NSApplication, didReceiveRemoteNotification userInfo: [String: Any]) {
        Task { @MainActor in
            PushNotificationManager.shared.handleRemoteNotification(userInfo)
        }
    }
}
#endif
