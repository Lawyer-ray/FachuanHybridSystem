import SwiftUI
import FachuanKit
import FachuanKitUI

#if os(macOS)

/// MAC-05/19/30/36/18 等壳层接线：集中放在扩展文件，避免 `FachuanApp.swift` 越过 500 行水位。
@MainActor
func fachuanInstallMacServiceBridge(model: AppModel) {
    WindowTabbingCoordinator.shared.configure()
    FachuanServiceAccess.canUseQuickAsk = { [weak model] in model?.canUseQuickAsk == true }
    FachuanServiceAccess.isPrivacyShielded = { [weak model] in model?.isPrivacyShielded ?? true }
    FachuanServiceAccess.deliver = { [weak model] kind, text in
        guard let model else { return }
        QuickAskPanelController.shared.presentService(kind, text: text, model: model)
    }
}

/// 菜单栏工作台「打开设置」：写持久请求标记，由主窗口 `consumePendingOpenSettings` 消费一次。
/// （MAC-R1-002：主窗口可能尚未建好，禁用同步 NotificationCenter.post。）
@MainActor
func fachuanRequestOpenSettingsFromMenuBar(model: AppModel) {
    model.requestOpenSettings()
}

/// MAC-30：Web 休眠控制器的壳层挂载盒（配置一次、休眠时让壳层销毁 WKWebView）。
@MainActor
@Observable
final class FachuanWebLifecycleGlue {
    private(set) var lifecycle: WebLifecycleController?

    func configure(
        config: AppModel.WebTabConfiguration,
        onHibernate: @escaping @MainActor () -> Void
    ) {
        guard case let .ready(webURL) = config, lifecycle == nil else { return }
        let created = WebLifecycleController(webURL: webURL)
        created.onHibernate = onHibernate
        lifecycle = created
    }

    func consumeHibernatedPath() -> String? { lifecycle?.consumeHibernatedPath() }
    func reset() { lifecycle?.reset() }
}

/// 顶栏常驻的屏幕共享隐身徽标（未开启时返回空视图，避免在 `FachuanApp.swift` 里铺分支）。
struct FachuanStealthToolbarBadge: View {
    let settings: SettingsStore

    var body: some View {
        if settings.screenShareStealthEnabled {
            ScreenShareStealthBadge()
        }
    }
}

/// MAC-09：按开关与登录态同步访达云盘 Domain（抽成独立函数，避免 SwiftUI 大 body 类型检查超时）。
@MainActor
private func syncFileProviderMount(settings: SettingsStore, model: AppModel) {
    FileProviderMountCoordinator.shared.sync(
        enabled: settings.fileProviderEnabled,
        isSignedIn: model.user != nil,
        apiBaseURL: settings.apiBaseURLValue
    )
}

extension View {
    /// 把 MAC-05/19/30/36/18 的壳层观察器集中挂到根视图（`FachuanApp.swift` 保持行数水位）。
    func fachuanMacShellGlue(
        settings: SettingsStore,
        model: AppModel,
        glue: FachuanWebLifecycleGlue,
        isSecondaryWindow: Bool,
        onHibernate: @escaping @MainActor () -> Void
    ) -> some View {
        self
            .onReceive(NotificationCenter.default.publisher(for: .fachuanQuickAskService)) { note in
                guard !isSecondaryWindow,
                      let raw = note.userInfo?["kind"] as? String,
                      let kind = QuickAskServiceKind(rawValue: raw),
                      let text = note.userInfo?["text"] as? String else { return }
                QuickAskPanelController.shared.presentService(kind, text: text, model: model)
            }
            .onChange(of: settings.screenShareStealthEnabled, initial: true) { _, enabled in
                ScreenShareStealthController.shared.setEnabled(enabled)
            }
            .onChange(of: model.isPrivacyShielded, initial: true) { _, shielded in
                ScreenShareStealthController.shared.updatePrivacyShielded(shielded)
                QuickLookLocalPreview.shared.privacyShieldChanged(isShielded: shielded)
                CourtroomPresenterController.shared.privacyShieldChanged(isShielded: shielded)
            }
            .onChange(of: model.monitorAccountID, initial: true) { _, accountID in
                ScreenShareStealthController.shared.updateSignedOut(accountID == nil)
            }
            .onChange(of: settings.pasteboardHistoryOptOutEnabled, initial: true) { _, enabled in
                FachuanPasteboard.historyOptOutEnabled = enabled
            }
            .onChange(of: model.webTabConfiguration, initial: true) { _, config in
                glue.configure(config: config, onHibernate: onHibernate)
            }
            .onChange(of: model.webDataStoreGeneration) { _, _ in
                glue.reset()
            }
            .onChange(of: settings.updateChannel, initial: true) { _, channel in
                AppUpdaterBridge.shared.applyChannel(channel)
            }
            .onChange(of: settings.fileProviderEnabled, initial: true) { _, _ in
                syncFileProviderMount(settings: settings, model: model)
            }
            .onChange(of: model.user?.id) { _, _ in
                syncFileProviderMount(settings: settings, model: model)
            }
            .task {
                NotificationCenterBridge.bannerSuppressionProvider = {
                    ScreenShareStealthController.shared.isSuppressingSystemBanners
                }
            }
    }
}
#endif


#if !os(macOS)
/// iOS：无 Web 休眠控制器（iOS WKWebView 由系统管理），仅提供空壳以保持 `FachuanApp.swift` 的跨端引用。
@MainActor
final class FachuanWebLifecycleGlue {
    var lifecycle: WebLifecycleController? { nil }
    func configure(config: AppModel.WebTabConfiguration, onHibernate: @escaping @MainActor () -> Void) {}
    func consumeHibernatedPath() -> String? { nil }
    func reset() {}
}
#endif

#if !os(macOS)
extension View {
    /// iOS：无屏幕共享/Web 休眠/App 更新通道等 macOS 壳层钩子，保持 no-op 以让 `AppRootView` 跨端同源。
    func fachuanMacShellGlue(
        settings: SettingsStore,
        model: AppModel,
        glue: FachuanWebLifecycleGlue,
        isSecondaryWindow: Bool,
        onHibernate: @escaping @MainActor () -> Void
    ) -> some View { self }
}
#endif
