import Foundation
import UserNotifications
#if os(macOS)
import AppKit
#endif

/// 系统通知授权三态（`unknown` = 非 App 宿主，如单测 xctest 进程，不触碰系统 API）。
/// 用于 MAC-R1-006：登录 attach 时只在「尚未决定」请求一次授权，已决过的（已允许/已拒绝）不重复弹窗。
enum AppNotificationAuthorizationState: Sendable, Equatable {
    case notDetermined
    case denied
    case authorized
    case unknown
}

/// 通知投递出口：生产走 `UNUserNotificationCenter`，测试注入替身验证授权/去重/撤回。
protocol AppNotificationSink: Sendable {
    func requestAuthorization() async
    func authorizationState() async -> AppNotificationAuthorizationState
    func post(title: String, body: String, identifier: String, userInfo: [String: String])
    func withdraw(_ identifiers: [String])
}

extension AppNotificationSink {
    /// 默认未知（测试替身不必实现；AppModel 只在明确 `.notDetermined` 时自动请求）。
    func authorizationState() async -> AppNotificationAuthorizationState { .unknown }
}

// MARK: - 交互式通知类别与动作（MAC-14）

/// 通知动作清单的纯值描述（供 `UNNotificationAction` 构造与单测双向断言）。
struct FachuanNotificationActionSpec: Equatable, Sendable {
    let identifier: String
    let title: String
    let requiresForeground: Bool
}

/// 通知类别 / 动作标识与路由纯逻辑，不触碰 `UNUserNotificationCenter`（单测可直接断言）。
enum FachuanNotificationRouting {
    /// 回答完成 / 失败 / 停止：可打开会话，或在成果区查看修订。
    static let runFinishedCategory = "FACHUAN_RUN_FINISHED"
    /// 低风险提问到达：可立即回答。
    static let lowRiskQuestionCategory = "FACHUAN_LOW_RISK_QUESTION"
    /// 工具审批到达（含高风险 / 需二次确认）：Category 无任何动作，点击只回前台看完整 ApprovalSheet。
    static let approvalTapOnlyCategory = "FACHUAN_APPROVAL_TAP_ONLY"

    static let openSessionAction = "FACHUAN_ACTION_OPEN_SESSION"
    static let viewRevisionsAction = "FACHUAN_ACTION_VIEW_REVISIONS"
    static let answerNowAction = "FACHUAN_ACTION_ANSWER_NOW"

    /// 高风险判据：`riskLevel == "high"` 或 `needsSecondConfirmation`。
    static func requiresParameterSummary(riskLevel: String?, needsSecondConfirmation: Bool) -> Bool {
        let normalized = (riskLevel ?? "").trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        return normalized == "high" || needsSecondConfirmation
    }

    /// 审批类别：高风险 / 需二次确认强制零动作；低风险同样不在横幅提供一键批准，统一回前台核对参数摘要。
    static func approvalCategory(riskLevel: String?, needsSecondConfirmation: Bool) -> String {
        if requiresParameterSummary(riskLevel: riskLevel, needsSecondConfirmation: needsSecondConfirmation) {
            return approvalTapOnlyCategory
        }
        return approvalTapOnlyCategory
    }

    /// 各类别动作清单（顺序即横幅按钮顺序）；审批类别恒为空，杜绝一键盲批。
    static func actionSpecs(forCategory identifier: String) -> [FachuanNotificationActionSpec] {
        switch identifier {
        case runFinishedCategory:
            return [
                FachuanNotificationActionSpec(identifier: openSessionAction, title: "打开会话", requiresForeground: true),
                FachuanNotificationActionSpec(identifier: viewRevisionsAction, title: "在成果区查看修订", requiresForeground: true),
            ]
        case lowRiskQuestionCategory:
            return [
                FachuanNotificationActionSpec(identifier: answerNowAction, title: "立即回答", requiresForeground: true),
            ]
        default:
            return []
        }
    }

    static func actionSpec(for identifier: String) -> FachuanNotificationActionSpec? {
        let identifiers = [runFinishedCategory, lowRiskQuestionCategory, approvalTapOnlyCategory]
        return identifiers.flatMap { actionSpecs(forCategory: $0) }.first { $0.identifier == identifier }
    }

    static func categoryIdentifier(forUserInfo userInfo: [String: String]) -> String? {
        switch userInfo["kind"] {
        case "answer_completed", "answer_failed", "answer_stopped":
            return runFinishedCategory
        case "question":
            return lowRiskQuestionCategory
        case "approval":
            return approvalCategory(
                riskLevel: userInfo["riskLevel"],
                needsSecondConfirmation: userInfo["needsSecondConfirmation"] == "true"
            )
        default:
            return nil
        }
    }

    /// 生成供 `UNUserNotificationCenter.setNotificationCategories` 注册的类别集合。
    static func categories() -> Set<UNNotificationCategory> {
        let identifiers = [runFinishedCategory, lowRiskQuestionCategory, approvalTapOnlyCategory]
        return Set(identifiers.map { categoryIdentifier in
            let actions = actionSpecs(forCategory: categoryIdentifier).map { spec in
                UNNotificationAction(
                    identifier: spec.identifier,
                    title: spec.title,
                    options: spec.requiresForeground ? [.foreground] : []
                )
            }
            return UNNotificationCategory(
                identifier: categoryIdentifier,
                actions: actions,
                intentIdentifiers: [],
                options: []
            )
        })
    }
}

/// 本地通知桥（macOS / iOS 通用，`UserNotifications` 两平台都有）。
///
/// 只在用户开着「系统通知」开关时由 `AppModel` 闸控后调用；
/// 授权被拒 / 通知发送失败一律静默——提醒只是增强，不能打断主流程。
final class SystemNotificationSink: AppNotificationSink, @unchecked Sendable {
    /// 仅在真实 App bundle 内访问 `UNUserNotificationCenter`：无宿主的 xctest / 命令行进程
    /// 取 `current()` 会直接抛出 `bundleProxyForCurrentProcess is nil` 异常。
    private static var isHostedApp: Bool { Bundle.main.bundleURL.pathExtension == "app" }

    /// 查询当前系统通知授权态；非 App 宿主返回 `.unknown`。
    func authorizationState() async -> AppNotificationAuthorizationState {
        guard Self.isHostedApp else { return .unknown }
        let settings = await UNUserNotificationCenter.current().notificationSettings()
        switch settings.authorizationStatus {
        case .notDetermined: return .notDetermined
        case .denied: return .denied
        case .authorized, .provisional, .ephemeral: return .authorized
        @unknown default: return .denied
        }
    }

    /// 请求通知授权（已授权/已拒绝时系统会立即返回，不弹窗；未决定才真正发请求）。
    func requestAuthorization() async {
        guard Self.isHostedApp else { return }
        guard await authorizationState() == .notDetermined else { return }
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
        if let category = FachuanNotificationRouting.categoryIdentifier(forUserInfo: userInfo) {
            content.categoryIdentifier = category
        }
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
        let actionIdentifier = response.actionIdentifier
        if actionIdentifier != UNNotificationDefaultActionIdentifier,
           actionIdentifier != UNNotificationDismissActionIdentifier {
            strings["actionIdentifier"] = actionIdentifier
        }
        guard !strings.isEmpty else { return }
        let payload = strings
        await MainActor.run {
            NotificationCenterBridge.handleNotificationResponse(payload: payload, actionIdentifier: actionIdentifier)
        }
    }

    nonisolated func userNotificationCenter(_ center: UNUserNotificationCenter,
                                            willPresent notification: UNNotification) async -> UNNotificationPresentationOptions {
        // MAC-19：屏幕共享隐身护盾生效期间抑制系统横幅（改走窗内静默轻提示）。
        let suppressed = await MainActor.run { NotificationCenterBridge.bannerSuppressionProvider?() ?? false }
        return suppressed ? [] : [.banner, .sound]
    }
}

/// 兼容旧调用（少量入口仍静态使用）；新代码经 `AppNotificationSink` 注入。
enum NotificationCenterBridge {
    private static let systemDelegate = NotificationTapDelegate()

    /// App 启动时安装一次；测试不调用（不接触真实 UNUserNotificationCenter）。
    @MainActor
    static func installSystemDelegate() {
        let center = UNUserNotificationCenter.current()
        center.delegate = systemDelegate
        center.setNotificationCategories(FachuanNotificationRouting.categories())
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

    /// 交互式通知动作按钮回调（由 App 层在启动时登记；未登记时回退 `tapHandler` 只做会话导航）。
    @MainActor static func installActionHandler(_ handler: @escaping ([String: String]) -> Void) {
        actionHandler = handler
    }

    @MainActor static var actionHandler: (([String: String]) -> Void)?

    /// 通知响应统一入口：只转发导航 payload，绝不在此审批、写回或执行工具。
    @MainActor static func handleNotificationResponse(payload: [String: String], actionIdentifier: String) {
        if actionIdentifier != UNNotificationDefaultActionIdentifier,
           actionIdentifier != UNNotificationDismissActionIdentifier,
           let actionHandler {
            actionHandler(payload)
            return
        }
        tapHandler?(payload)
        switch actionIdentifier {
        case FachuanNotificationRouting.viewRevisionsAction:
            NotificationCenter.default.post(
                name: .fachuanNotificationViewRevisions, object: nil, userInfo: payload
            )
        case FachuanNotificationRouting.answerNowAction:
            NotificationCenter.default.post(
                name: .fachuanNotificationAnswerNow, object: nil, userInfo: payload
            )
        default:
            break
        }
    }

    /// MAC-19：屏幕共享隐身护盾生效期间抑制系统通知横幅（App 壳启动时登记；默认不抑制）。
    @MainActor static var bannerSuppressionProvider: (() -> Bool)?
}

// MARK: - 可选 Dock 角标（MAC-14，默认关闭）

/// Dock 角标纯策略：关闭 / 无待办返回 nil（清除角标）；1...99 原样，>99 折叠 `99+`。
enum FachuanDockBadgePolicy {
    static func label(count: Int, enabled: Bool) -> String? {
        guard enabled, count > 0 else { return nil }
        return count > 99 ? "99+" : "\(count)"
    }
}

extension NotificationCenterBridge {
    /// 同步 macOS 程序坞角标；`enabled == false` 时只清旧数字、绝不写入待办数字。
    /// 壳层在开关或待办数变化时调用；隐私遮罩期间调用方应传 0，避免锁屏泄露计数。
    #if os(macOS)
    @MainActor
    static func updateDockBadge(count: Int, enabled: Bool) {
        let label = FachuanDockBadgePolicy.label(count: count, enabled: enabled)
        guard let app = NSApp else { return }
        if app.dockTile.badgeLabel != label {
            app.dockTile.badgeLabel = label
        }
    }
    #endif
}

/// 应用内事件名：菜单命令（`FachuanCommands`）发出，`BotTabView` 等同进程视图监听。
extension Notification.Name {
    /// 新建会话（⌘N）。
    static let fachuanNewSession = Notification.Name("fachuanNewSession")
    /// 聚焦会话搜索框（⌥⌘F）。
    static let fachuanFocusSearch = Notification.Name("fachuanFocusSearch")
    /// 打开设置窗口。
    static let fachuanOpenSettings = Notification.Name("fachuanOpenSettings")
    /// 交互通知「在成果区查看修订」：先经 `tapHandler` 打开会话，再通知前台窗口展开成果区修订。
    static let fachuanNotificationViewRevisions = Notification.Name("fachuanNotificationViewRevisions")
    /// 交互通知「立即回答」：先打开会话，再通知前台窗口聚焦当前提问输入。
    static let fachuanNotificationAnswerNow = Notification.Name("fachuanNotificationAnswerNow")
}
