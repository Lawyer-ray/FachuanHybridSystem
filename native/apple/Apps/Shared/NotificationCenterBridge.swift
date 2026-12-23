import Foundation
import UserNotifications

/// 通知投递出口：生产走 `UNUserNotificationCenter`，测试注入替身验证授权/去重/撤回。
protocol AppNotificationSink: Sendable {
    func requestAuthorization() async
    func post(title: String, body: String, identifier: String, userInfo: [String: String])
    func withdraw(_ identifiers: [String])
}

/// 本地通知桥（macOS / iOS 通用，`UserNotifications` 两平台都有）。
///
/// 只在用户开着「系统通知」开关时由 `AppModel` 闸控后调用；
/// 授权被拒 / 通知发送失败一律静默——提醒只是增强，不能打断主流程。
final class SystemNotificationSink: AppNotificationSink, @unchecked Sendable {
    /// 请求通知授权（已授权/已拒绝时系统会立即返回，不弹窗）。
    func requestAuthorization() async {
        _ = try? await UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound])
    }

    /// 仅撤回当前登录期间由 Bot 投递的提醒，不干扰别的通知。
    func withdraw(_ identifiers: [String]) {
        guard !identifiers.isEmpty else { return }
        let center = UNUserNotificationCenter.current()
        center.removePendingNotificationRequests(withIdentifiers: identifiers)
        center.removeDeliveredNotifications(withIdentifiers: identifiers)
    }

    /// 立即发一条本地通知（0.1s 触发器：`UNNotificationRequest` 不接受 0 延迟）。
    func post(title: String, body: String, identifier: String, userInfo: [String: String]) {
        let content = UNMutableNotificationContent()
        content.title = title
        content.body = body
        content.userInfo = userInfo
        let trigger = UNTimeIntervalNotificationTrigger(timeInterval: 0.1, repeats: false)
        let request = UNNotificationRequest(identifier: identifier, content: content, trigger: trigger)
        UNUserNotificationCenter.current().add(request, withCompletionHandler: nil)
    }
}

/// 通知点击转发：只把 userInfo 交给 AppModel 校验账号/会话所有权后导航，不直接审批或执行。
final class NotificationTapDelegate: NSObject, UNUserNotificationCenterDelegate, @unchecked Sendable {
    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter,
                                            didReceive response: UNNotificationResponse) async {
        var strings: [String: String] = [:]
        for (key, value) in response.notification.request.content.userInfo {
            if let key = key as? String, let value = value as? String { strings[key] = value }
        }
        guard !strings.isEmpty else { return }
        let payload = strings
        await MainActor.run { NotificationCenterBridge.tapHandler?(payload) }
    }

    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter,
                                            willPresent notification: UNNotification) async -> UNNotificationPresentationOptions {
        [.banner, .sound]
    }
}

/// 兼容旧调用（少量入口仍静态使用）；新代码经 `AppNotificationSink` 注入。
enum NotificationCenterBridge {
    private static let systemDelegate = NotificationTapDelegate()

    /// App 启动时安装一次；测试不调用（不接触真实 UNUserNotificationCenter）。
    @MainActor
    static func installSystemDelegate() {
        UNUserNotificationCenter.current().delegate = systemDelegate
    }
    static let shared: any AppNotificationSink = SystemNotificationSink()

    static func requestAuthorizationIfNeeded() async { await shared.requestAuthorization() }

    static func withdraw(_ identifiers: [String]) { shared.withdraw(identifiers) }

    static func post(title: String, body: String, identifier: String = UUID().uuidString,
                     userInfo: [String: String] = [:]) {
        shared.post(title: title, body: body, identifier: identifier, userInfo: userInfo)
    }

    /// 点击通知后转发给当前 AppModel（由 App 层在启动时登记）。
    @MainActor static func installTapHandler(_ handler: @escaping ([String: String]) -> Void) {
        // UNUserNotificationCenter 委托需由 App 壳持有；这里只保存回调供 delegate 调用。
        tapHandler = handler
    }

    @MainActor static var tapHandler: (([String: String]) -> Void)?
}

/// 应用内事件名：菜单命令（`FachuanCommands`）发出，`BotTabView` 等同进程视图监听。
extension Notification.Name {
    /// 新建会话（⌘N）。
    static let fachuanNewSession = Notification.Name("fachuanNewSession")
    /// 聚焦会话搜索框（⌥⌘F）。
    static let fachuanFocusSearch = Notification.Name("fachuanFocusSearch")
    /// 打开设置窗口。
    static let fachuanOpenSettings = Notification.Name("fachuanOpenSettings")
}
