import Foundation
import FachuanKit
#if os(macOS)
import AppKit
import SwiftUI
#endif

/// MAC-12 / MAC-13 / MAC-14 壳层接线：
/// - 小组件快照发布（登录 / 隐私锁 / 退登三态）与 Dock 待办角标；
/// - `LoadedBatch.destination` 分享批次分流；
/// - `fachuan://menubar/{court-sms,inbox,finance}` 深链；
/// - EventKit 系统日历同步的壳层入口与设置页开关控件。
/// 纯模型与写入实现仍在 FachuanKit / `MacWidgetSnapshotPublisher` / `DeadlineCalendarSyncController`，此处只做接线。
extension AppModel {
    // MARK: - MAC-13：小组件快照

    /// 把当前登录态 / 隐私遮罩 / 菜单栏三合一计数 / 已知审限写入 App Group 小组件快照。
    ///
    /// - 未登录或退登：写退登占位，清空上一账号残留；
    /// - 隐私遮罩（锁屏 / 生物识别锁 / 切后台遮挡）：写脱敏占位，只留数量；
    /// - 正常态：写完整快照并刷新全部时间线；`deadlines == nil` 沿用本账号最近一次已发布审限，
    ///   避免只刷新计数或解锁复位时把已发布审限清空。
    @discardableResult
    func syncWidgetSnapshot(deadlines: [CaseDeadline]? = nil) -> Bool {
        #if os(macOS)
        syncDockBadge()
        guard user != nil, let accountID = monitorAccountID else {
            WidgetSnapshotMemory.clear()
            return MacWidgetSnapshotPublisher.publishSignedOutPlaceholder()
        }
        if let deadlines {
            WidgetSnapshotMemory.remember(deadlines, accountID: accountID)
        }
        guard !isPrivacyShielded else {
            return MacWidgetSnapshotPublisher.publishPrivacyShieldPlaceholder()
        }
        return MacWidgetSnapshotPublisher.publish(
            deadlines: WidgetSnapshotMemory.cachedDeadlines(for: accountID),
            triage: menuBarStore?.counts ?? MenuBarWorkbenchCounts(),
            isPrivacyShielded: false,
            isSignedIn: true
        )
        #else
        _ = deadlines
        return false
        #endif
    }

    /// MAC-14：同步 Dock 待办角标；未登录 / 隐私遮罩 / 开关关闭时不写数字并清掉旧角标。
    /// 开关键 `fachuan.dockBadgeEnabled` 与 `SettingsStore.dockBadgeEnabled`（待主控补入）同键。
    func syncDockBadge() {
        #if os(macOS)
        let enabled = UserDefaults.standard.bool(forKey: DockBadgePreference.defaultsKey)
        let visible = user != nil && !isPrivacyShielded
        let count = visible ? (menuBarStore?.counts.total ?? 0) : 0
        NotificationCenterBridge.updateDockBadge(count: count, enabled: enabled && visible)
        #endif
    }

    #if os(macOS)
    // MARK: - MAC-13：EventKit 系统日历同步

    /// 把指定审限同步到系统日历 / 提醒事项（需在设置页开启并授权；未登录或隐私遮罩中不写系统数据）。
    @discardableResult
    func syncDeadlinesToSystemCalendar(deadlines: [CaseDeadline], caseId: Int? = nil) async -> Bool {
        guard user != nil, !isPrivacyShielded, let account = currentAccount else { return false }
        let controller = DeadlineCalendarSyncController.shared
        await controller.sync(
            deadlines: deadlines,
            accountHashPrefix: DeadlineCalendarPlan.accountHashPrefix(for: account),
            caseId: caseId
        )
        return controller.lastError == nil
    }

    /// 设置页开启日历同步后：把本账号最近一次已发布的审限补同步进系统日历。
    @discardableResult
    func syncLastKnownDeadlinesToSystemCalendar() async -> Bool {
        guard let account = currentAccount else { return false }
        let deadlines = WidgetSnapshotMemory.cachedDeadlines(for: account.identifier)
        guard !deadlines.isEmpty else { return false }
        return await syncDeadlinesToSystemCalendar(deadlines: deadlines)
    }
    #endif

    // MARK: - MAC-12：共享批次按 destination 分流

    /// 共享扩展批次（`AppGroupHandoff.consumeBatch` 已消费即焚）按用户选择的落点分流：
    /// - `.newChatDraft`：新开本地草稿再带入；
    /// - `.courtSmsMaterial`：直投法院短信材料流水线（无附件时按法院短信正文提交）；
    /// - `.activeCase` / 未指定：沿用既有语义，带入当前草稿（当前活跃案件）。
    func routeSharedBatch(_ batch: AppGroupHandoff.LoadedBatch) {
        switch batch.destination {
        case .newChatDraft:
            requestedTab = (UUID(), true)
            store?.startDraft(scope: .chat)
            ingestSharedBatchContent(batch)
        case .courtSmsMaterial:
            routeSharedBatchToCourtSms(batch)
        case .activeCase, .none:
            requestedTab = (UUID(), true)
            ingestSharedBatchContent(batch)
        }
    }

    private func ingestSharedBatchContent(_ batch: AppGroupHandoff.LoadedBatch) {
        if !batch.attachments.isEmpty {
            ingestEcosystemAttachments(batch.attachments)
        }
        if let text = batch.text, !text.isEmpty {
            ingestEcosystemPrompt(text, autoSend: false)
        }
    }

    private func routeSharedBatchToCourtSms(_ batch: AppGroupHandoff.LoadedBatch) {
        guard let menuBarStore else {
            // 菜单栏 store 尚未装配：退回草稿落点，避免已消费的批次内容丢失。
            requestedTab = (UUID(), true)
            ingestSharedBatchContent(batch)
            return
        }
        #if os(macOS)
        NSApp?.activate()
        #endif
        Task { @MainActor in
            await menuBarStore.selectTab(.courtSms)
            if !batch.attachments.isEmpty {
                _ = await menuBarStore.submitCourtSmsMaterials(files: batch.attachments, note: batch.text)
            } else if let text = batch.text?.trimmingCharacters(in: .whitespacesAndNewlines), !text.isEmpty {
                _ = await menuBarStore.submitCourtSms(content: text, digits: nil)
            }
        }
    }

    // MARK: - MAC-13/14：fachuan://menubar/{court-sms,inbox,finance} 深链

    /// 识别并消费 `fachuan://menubar/*` 深链；返回是否为本类深链（非本类交回 `FachuanDeepLink` 继续解析）。
    /// 未就绪（冷启动尚未登录）时挂起，`drainPendingOpenEvents()` 在登录 attach 后补消费。
    @discardableResult
    func handleMenuBarDeepLink(_ url: URL) -> Bool {
        guard let tab = MenuBarDeepLink.parse(url) else { return false }
        guard user != nil, menuBarStore != nil else {
            MenuBarDeepLinkQueue.append(tab)
            return true
        }
        applyMenuBarDeepLink(tab)
        return true
    }

    /// 登录 attach / 事件排空时补消费冷启动期间挂起的菜单栏深链页签。
    func consumePendingMenuBarDeepLink() {
        guard user != nil, menuBarStore != nil else { return }
        for tab in MenuBarDeepLinkQueue.takeAll() {
            applyMenuBarDeepLink(tab)
        }
    }

    private func applyMenuBarDeepLink(_ tab: MenuBarTab) {
        #if os(macOS)
        OpenEventBridge.shared.showMainWindow()
        #endif
        guard let menuBarStore else { return }
        Task { @MainActor in await menuBarStore.selectTab(tab) }
    }
}

// MARK: - MAC-13/14：菜单栏深链解析

/// `fachuan://menubar/{court-sms,inbox,finance}` 的严格解析（桌面小组件点击直跳菜单栏工作台页签）。
/// 与 `FachuanDeepLink` 同一边界：拒绝编码分隔符 / 点段、query、fragment 与多余路径段。
enum MenuBarDeepLink {
    static let host = "menubar"

    static func parse(_ url: URL) -> MenuBarTab? {
        guard url.scheme?.lowercased() == FachuanDeepLink.scheme,
              let components = URLComponents(url: url, resolvingAgainstBaseURL: false) else { return nil }
        let rawPath = components.percentEncodedPath
        guard rawPath.count <= FachuanDeepLink.maxPathLength else { return nil }
        let lowered = rawPath.lowercased()
        if lowered.contains("%2f") || lowered.contains("%5c") || lowered.contains("%2e") { return nil }
        guard (components.host ?? "").lowercased() == host,
              components.percentEncodedQuery == nil,
              (components.fragment ?? "").isEmpty else { return nil }
        let parts = url.pathComponents.filter { $0 != "/" }
        guard parts.count == 1, let segment = parts.first?.lowercased() else { return nil }
        switch segment {
        case "court-sms": return .courtSms
        case "inbox": return .inbox
        case "finance": return .finance
        default: return nil
        }
    }
}

/// 冷启动挂起的菜单栏深链页签（进程内一次性队列，attach 后由 `consumePendingMenuBarDeepLink()` 取空）。
@MainActor
enum MenuBarDeepLinkQueue {
    private static var pendingTabs: [MenuBarTab] = []

    static func append(_ tab: MenuBarTab) {
        guard !pendingTabs.contains(tab) else { return }
        pendingTabs.append(tab)
    }

    static func takeAll() -> [MenuBarTab] {
        let tabs = pendingTabs
        pendingTabs = []
        return tabs
    }

    static func resetForTesting() {
        pendingTabs = []
    }
}

#if os(macOS)
extension DeadlineCalendarSyncController {
    /// MAC-13：设置页开关的状态说明（读取可观察状态，驱动开关与说明回显）。
    var settingsDetailText: String {
        if isSyncing { return "正在请求系统日历与提醒事项权限…" }
        if let error = lastError { return "上次同步未成功：\(error)" }
        guard isEnabled else {
            return "默认关闭。开启并授权后，把本案法定期限写入专属日历「法穿审限（只读同步）」，提前 7 天、3 天与当天 09:00 强提醒。"
        }
        if let at = lastSyncedAt {
            return "已开启：已同步 \(syncedCount) 条提醒（\(at.formatted(.dateTime.hour().minute())) 更新）。"
        }
        return "已开启；打开案件会话后在期限预警条点「同步到日历」即可写入本案期限。"
    }
}

/// MAC-13：设置页「同步法定期限到系统日历与提醒事项」开关控件。
/// 开启走 `enableSync()`（系统授权被拒则保持关闭），授权成功后补同步本账号最近已知审限。
@MainActor
struct DeadlineCalendarSyncSettingsToggle: View {
    let model: AppModel
    private let controller = DeadlineCalendarSyncController.shared

    var body: some View {
        let enabled = controller.isEnabled
        let syncing = controller.isSyncing
        Toggle("同步法定期限到系统日历与提醒事项", isOn: Binding(
            get: { enabled },
            set: { wantsOn in
                guard !controller.isSyncing else { return }
                if wantsOn {
                    Task { @MainActor in
                        guard await controller.enableSync() else { return }
                        await model.syncLastKnownDeadlinesToSystemCalendar()
                    }
                } else {
                    controller.disableSync()
                }
            }
        ))
        .labelsHidden()
        .toggleStyle(.switch)
        .disabled(syncing || model.user == nil)
        .accessibilityLabel("同步法定期限到系统日历与提醒事项")
        .accessibilityIdentifier("settings.deadlineCalendarSyncEnabled")
    }
}

/// 本账号最近一次已发布的小组件审限明细（仅进程内存）：供计数刷新 / 解锁复位 / 日历补同步沿用。
@MainActor
private enum WidgetSnapshotMemory {
    private static var accountID: String?
    private static var cached: [CaseDeadline] = []

    static func remember(_ deadlines: [CaseDeadline], accountID: String) {
        if self.accountID != accountID {
            cached = []
            self.accountID = accountID
        }
        cached = deadlines
    }

    static func cachedDeadlines(for accountID: String) -> [CaseDeadline] {
        self.accountID == accountID ? cached : []
    }

    static func clear() {
        accountID = nil
        cached = []
    }
}

/// Dock 待办角标开关的 `UserDefaults` 键（与主控将在 `SettingsStore` 新增的 `dockBadgeEnabled` 同键）。
private enum DockBadgePreference {
    static let defaultsKey = "fachuan.dockBadgeEnabled"
}
#endif
