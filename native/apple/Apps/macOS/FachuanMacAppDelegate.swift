#if os(macOS)
import AppKit
import Foundation
import FachuanKit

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

    /// MAC-01：Dock 右键菜单（隐私锁/未登录时不列最近案件标题，仅打开主窗/新建独立办案窗口）。
    func applicationDockMenu(_ sender: NSApplication) -> NSMenu? {
        guard let model = OpenEventBridge.shared.currentModel else { return nil }
        let recents = (model.store?.sessions ?? [])
            .sorted { $0.updatedAt > $1.updatedAt }
            .prefix(3)
            .map { session in
                DockRecentItem(
                    id: session.sessionId,
                    title: session.title.isEmpty ? (session.scopeName ?? "会话") : session.title,
                    subtitle: session.scopeName ?? ""
                )
            }
        return DockMenuBuilder.buildMenu(
            isPrivacyShielded: model.isPrivacyShielded,
            isLoggedIn: model.user != nil,
            pendingCount: model.menuBarBadgeState.pending,
            unclaimedCount: model.menuBarStore?.financePendingCount ?? 0,
            recentItems: Array(recents)
        ) { action in
            switch action {
            case .openMainWindow:
                OpenEventBridge.shared.showMainWindow()
            case .newIndependentWindow:
                OpenEventBridge.shared.openSecondaryWindowIfAvailable()
            case .newChat:
                OpenEventBridge.shared.showMainWindow()
                Task { @MainActor in await model.store?.newSession() }
            case .openSession(let id):
                OpenEventBridge.shared.showMainWindow()
                Task { @MainActor in await model.store?.selectSession(id) }
            case .openCourtSms, .openInbox, .openFinance:
                let tab: MenuBarTab = action == .openCourtSms ? .courtSms : (action == .openInbox ? .inbox : .finance)
                Task { @MainActor in await model.menuBarStore?.selectTab(tab) }
                OpenEventBridge.shared.showMainWindow()
            }
        }
    }

    /// 主窗关闭后点 Dock 图标 / 外部唤起：只激活并唤起主窗，不在 reopen 里做重活。
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        Task { @MainActor in OpenEventBridge.shared.handleReopen(hasVisibleWindows: flag) }
        return true
    }

    /// 退出前同步收尾（AUDIT P2-8）：flush 主/副 store 草稿（DraftBook 力 250ms 防抖，进程退出不会等任务，
    /// 且主窗已关时 `onDisappear` 不一定触发）+ 清菜单栏受管临时目录与导出临时文件。
    /// `DraftBook.flush()` 是同步写，无需 `.terminateLater`；`prepareForTermination` 幂等，
    /// 后续 `applicationWillTerminate` 再调一次也安全。
    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        OpenEventBridge.shared.prepareForTermination()
        ScreenShareStealthController.shared.restoreBeforeTermination()
        NSApp.servicesProvider = nil
        return .terminateNow
    }

    /// 最后一道兑底（系统强制关进程或不经 `terminate` 路径时）：幂等，已执行则立即返回。
    func applicationWillTerminate(_ notification: Notification) {
        OpenEventBridge.shared.prepareForTermination()
        ScreenShareStealthController.shared.restoreBeforeTermination()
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
