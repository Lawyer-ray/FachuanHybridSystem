import Foundation
import UserNotifications
import FachuanKit

#if os(iOS)
import BackgroundTasks
import UIKit
#elseif os(macOS)
import AppKit
#endif

/// APNs 远程推送设备令牌登记协议：绑定账号，退登时吊销，后端未部署推送接口时静默降级不报错。
protocol PushDeviceRegistrar: Sendable {
    func register(deviceTokenHex: String, platform: String) async
    func revoke(deviceTokenHex: String) async
}

/// 默认基于 `APIClient` 的推送令牌登记器（待后端开放 `/agent/devices/push` 后自动生效）。
struct LivePushDeviceRegistrar: PushDeviceRegistrar {
    let client: APIClient

    struct RegisterPayload: Encodable {
        let token: String
        let platform: String
        let bundleId: String
    }

    struct EmptyAck: Decodable {}

    func register(deviceTokenHex: String, platform: String) async {
        let payload = RegisterPayload(
            token: deviceTokenHex,
            platform: platform,
            bundleId: Bundle.main.bundleIdentifier ?? "top.xlaw.fachuan"
        )
        do {
            let _: EmptyAck = try await client.post("agent/devices/push", body: payload)
            FachuanLog.record(.apns_token_registered, level: .info)
        } catch {
            // 后端尚未上线该端点（404）或网络暂不可达时静默降级，由 TaskMonitor 兜底。
            FachuanLog.record(.apns_register_skipped, level: .debug)
        }
    }

    func revoke(deviceTokenHex: String) async {
        let _: EmptyAck? = try? await client.delete("agent/devices/push/\(deviceTokenHex)")
        FachuanLog.record(.apns_token_revoked, level: .info)
    }
}

/// 跨平台推送与后台刷新管理器：统一接管 APNs 注册、静默推送唤醒和 iOS `BGAppRefreshTask`。
@MainActor
final class PushNotificationManager {
    static let shared = PushNotificationManager()
    static let backgroundRefreshIdentifier = "top.xlaw.fachuan.refresh"

    private(set) var deviceTokenHex: String?
    private var registrar: (any PushDeviceRegistrar)?
    var onSilentRefreshRequested: (() -> Void)?
    var onRemoteRoute: (([String: String]) -> Void)?

    func registerForRemoteNotifications() {
        #if os(iOS)
        UIApplication.shared.registerForRemoteNotifications()
        #elseif os(macOS)
        guard NSApp != nil else { return }
        NSApplication.shared.registerForRemoteNotifications()
        #endif
    }

    func bind(registrar: any PushDeviceRegistrar) {
        self.registrar = registrar
        if let token = deviceTokenHex {
            let platform = FachuanLog.platformName.lowercased()
            Task { await registrar.register(deviceTokenHex: token, platform: platform) }
        }
    }

    func unbindAndRevoke() {
        let activeRegistrar = registrar
        let token = deviceTokenHex
        registrar = nil
        if let activeRegistrar, let token {
            Task { await activeRegistrar.revoke(deviceTokenHex: token) }
        }
    }

    func didRegister(deviceToken data: Data) {
        let hex = data.map { String(format: "%02x", $0) }.joined()
        deviceTokenHex = hex
        FachuanLog.record(.apns_device_token_received, level: .info, metadata: [
            "bytes": "\(data.count)"
        ])
        if let registrar {
            let platform = FachuanLog.platformName.lowercased()
            Task { await registrar.register(deviceTokenHex: hex, platform: platform) }
        }
    }

    func didFailToRegister(_ error: Error) {
        FachuanLog.record(.apns_register_failed, level: .warning)
    }

    func handleRemoteNotification(_ userInfo: [AnyHashable: Any]) {
        if let aps = userInfo["aps"] as? [AnyHashable: Any],
           (aps["content-available"] as? Int) == 1 {
            FachuanLog.record(.apns_silent_wakeup, level: .info)
            onSilentRefreshRequested?()
            return
        }
        var strings: [String: String] = [:]
        for (k, v) in userInfo {
            if let ks = k as? String, let vs = v as? String {
                strings[ks] = vs
            }
        }
        if !strings.isEmpty {
            onRemoteRoute?(strings)
        }
    }

    #if os(iOS)
    func registerBackgroundTasks() {
        BGTaskScheduler.shared.register(forTaskWithIdentifier: Self.backgroundRefreshIdentifier, using: nil) { task in
            guard let refreshTask = task as? BGAppRefreshTask else {
                task.setTaskCompleted(success: false)
                return
            }
            Task { @MainActor in
                PushNotificationManager.shared.scheduleBackgroundRefresh()
                PushNotificationManager.shared.onSilentRefreshRequested?()
                FachuanLog.record(.bg_app_refresh_executed, level: .info)
                refreshTask.setTaskCompleted(success: true)
            }
        }
    }

    func scheduleBackgroundRefresh() {
        let request = BGAppRefreshTaskRequest(identifier: Self.backgroundRefreshIdentifier)
        request.earliestBeginDate = Date(timeIntervalSinceNow: 15 * 60)
        try? BGTaskScheduler.shared.submit(request)
    }
    #endif
}

#if os(iOS)
final class FachuanIOSAppDelegate: NSObject, UIApplicationDelegate {
    func application(
        _ application: UIApplication,
        didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]? = nil
    ) -> Bool {
        MetricKitObserver.shared.installIfNeeded()
        PushNotificationManager.shared.registerBackgroundTasks()
        return true
    }

    func application(_ application: UIApplication, didRegisterForRemoteNotificationsWithDeviceToken deviceToken: Data) {
        Task { @MainActor in
            PushNotificationManager.shared.didRegister(deviceToken: deviceToken)
        }
    }

    func application(_ application: UIApplication, didFailToRegisterForRemoteNotificationsWithError error: Error) {
        Task { @MainActor in
            PushNotificationManager.shared.didFailToRegister(error)
        }
    }

    func application(
        _ application: UIApplication,
        didReceiveRemoteNotification userInfo: [AnyHashable: Any],
        fetchCompletionHandler completionHandler: @escaping (UIBackgroundFetchResult) -> Void
    ) {
        Task { @MainActor in
            PushNotificationManager.shared.handleRemoteNotification(userInfo)
            completionHandler(.newData)
        }
    }

    /// iOS 深链统一入口（`fachuan://`）；与 macOS `application(_:open urls:)` 共走 `OpenEventBridge`。
    func application(
        _ application: UIApplication,
        open url: URL,
        options: [UIApplication.OpenURLOptionsKey: Any] = [:]
    ) -> Bool {
        Task { @MainActor in OpenEventBridge.shared.receive([url]) }
        return true
    }
}
#elseif os(macOS)
final class FachuanMacAppDelegate: NSObject, NSApplicationDelegate {
    func applicationDidFinishLaunching(_ notification: Notification) {
        MetricKitObserver.shared.installIfNeeded()
        NSApp.servicesProvider = FachuanServicesProvider.shared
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
