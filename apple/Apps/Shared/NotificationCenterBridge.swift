import Foundation
import UserNotifications

/// 本地通知桥（macOS / iOS 通用，`UserNotifications` 两平台都有）。
///
/// 只在用户开着「系统通知」开关时由 `AppModel.postNotification` 调用；
/// 授权被拒 / 通知发送失败一律静默——提醒只是增强，不能打断主流程。
enum NotificationCenterBridge {
    /// 请求通知授权（已授权/已拒绝时系统会立即返回，不弹窗）。
    static func requestAuthorizationIfNeeded() async {
        _ = try? await UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound])
    }

    /// 仅撤回当前登录期间由 Bot 投递的提醒，不干扰别的通知。
    static func withdraw(_ identifiers: [String]) {
        guard !identifiers.isEmpty else { return }
        let center = UNUserNotificationCenter.current()
        center.removePendingNotificationRequests(withIdentifiers: identifiers)
        center.removeDeliveredNotifications(withIdentifiers: identifiers)
    }

    /// 立即发一条本地通知（0.1s 触发器：`UNNotificationRequest` 不接受 0 延迟）。
    static func post(title: String, body: String, identifier: String = UUID().uuidString) {
        let content = UNMutableNotificationContent()
        content.title = title
        content.body = body
        let trigger = UNTimeIntervalNotificationTrigger(timeInterval: 0.1, repeats: false)
        let request = UNNotificationRequest(identifier: identifier, content: content, trigger: trigger)
        UNUserNotificationCenter.current().add(request, withCompletionHandler: nil)
    }
}

/// 应用内事件名：菜单命令（`FachuanCommands`）发出，`BotTabView` 等同进程视图监听。
extension Notification.Name {
    /// 新建会话（⌘N）。
    static let fachuanNewSession = Notification.Name("fachuanNewSession")
    /// 聚焦会话搜索框（⌘K）。
    static let fachuanFocusSearch = Notification.Name("fachuanFocusSearch")
    /// 打开设置窗口。
    static let fachuanOpenSettings = Notification.Name("fachuanOpenSettings")
}
