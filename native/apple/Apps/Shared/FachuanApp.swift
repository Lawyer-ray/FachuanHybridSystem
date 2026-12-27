import CoreSpotlight
import SwiftUI
import FachuanKit
import FachuanKitUI
#if os(macOS)
import AppKit
#endif

@main
struct FachuanApp: App {
    #if os(iOS)
    @UIApplicationDelegateAdaptor(FachuanIOSAppDelegate.self) private var appDelegate
    #elseif os(macOS)
    @NSApplicationDelegateAdaptor(FachuanMacAppDelegate.self) private var appDelegate
    #endif

    @State private var settings: SettingsStore
    @State private var model: AppModel

    init() {
        let settings = SettingsStore()
        let model = AppModel(settings: settings)
        _settings = State(initialValue: settings)
        _model = State(initialValue: model)
        NotificationCenterBridge.installSystemDelegate()
        OpenEventBridge.shared.register(model: model)
        #if os(macOS)
        WindowTabbingCoordinator.shared.configure()
        FachuanServiceAccess.canUseQuickAsk = { [weak model] in model?.canUseQuickAsk == true }
        FachuanServiceAccess.isPrivacyShielded = { [weak model] in model?.isPrivacyShielded ?? true }
        FachuanServiceAccess.deliver = { [weak model] kind, text in
            guard let model else { return }
            QuickAskPanelController.shared.presentService(kind, text: text, model: model)
        }
        #endif
    }

    @SceneBuilder
    var body: some Scene {
        #if os(macOS)
        // 在 body 里直接读一次设置，注册 Observation 依赖：设置页开关变化时立即重建 Scene 生效。
        let showMenuBarExtra = settings.showMenuBarExtra
        // MAC-R1-003：`.commands` 只能挂一次。SwiftUI 会合并所有 Scene 的命令集，
        // 在 `mainWindow` 与 `secondary-bot` 各挂一份相同的 `FachuanCommands`
        // 会让编辑/显示菜单项成对重复。命令集挂在 `mainWindow`（Scene 声明随 App 常驻，
        // 主窗关闭时菜单仍存在）；独立办案窗口共用同一套 App 菜单，窗口级命令仍经
        // focusedSceneValue(fachuanWindowCommands / fachuanOpenSettings) 按 key window 路由。
        mainWindow
            .commands { FachuanCommands(settings: settings, model: model) }

        WindowGroup("独立办案窗口", id: "secondary-bot") {
            AppRootView(settings: settings, model: model, isSecondaryWindow: true)
                .frame(minWidth: 900, minHeight: 600)
        }
        .windowToolbarStyle(.unifiedCompact(showsTitle: false))

        // NOW-1：用户可在设置里隐藏菜单栏图标（关闭即由系统移除，重开恢复；⌥Space / 主窗不受影响）。
        MenuBarExtra(isInserted: Binding(
            get: { showMenuBarExtra },
            set: { settings.showMenuBarExtra = $0 }
        )) {
            FachuanMenuBarContainer(model: model, settings: settings)
                .fachuanTextScale(settings.textScale)
        } label: {
            MenuBarIconLabel(model: model)
        }
        .menuBarExtraStyle(.window)
        #else
        WindowGroup {
            AppRootView(settings: settings, model: model)
        }
        #endif
    }

    #if os(macOS)
    private var mainWindow: some Scene {
        // R2-005：「法穿」主窗必须是单实例 Scene（macOS 13+ `Window(_:id:)`）。旧 `WindowGroup` 在已有主窗时
        // 收到 `fachuan://` 深链 / AppKit 状态恢复会多开 `main-AppWindow-2`；`Window` 的 identifier 固定为 `main`，
        // `openWindow(id: "main")` 只会带回/重显同一个窗口，不会新建。
        let windows = Window("法穿", id: "main") {
            AppRootView(settings: settings, model: model)
                .frame(minWidth: 900, minHeight: 600)
        }
        .windowToolbarStyle(.unifiedCompact(showsTitle: false))

        // 确定目标显示器后再算新窗口尺寸，不在启动时猜主屏，也不覆盖系统恢复的窗口。
        if #available(macOS 15, *) {
            return windows.defaultWindowPlacement { _, context in
                WindowPlacement(size: Self.initialWindowSize(in: context.defaultDisplay.visibleRect.size))
            }
        }
        let visible = NSScreen.main?.visibleFrame.size
        return windows.defaultSize(visible.map(Self.initialWindowSize(in:)) ?? CGSize(width: 1440, height: 900))
    }

    // 宽屏上能放下收件箱的五列卡片。
    private static func initialWindowSize(in available: CGSize) -> CGSize {
        CGSize(
            width: min(1800, (available.width * 0.9).rounded()),
            height: min(1120, (available.height * 0.9).rounded())
        )
    }
    #endif
}

/// 顶层标签：Bot（原生会话） / Web（内嵌前端）。
private enum AppTab: Hashable {
    case bot
    case web
}

private struct AppRootView: View {
    @Bindable var settings: SettingsStore
    let model: AppModel
    var isSecondaryWindow: Bool = false
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var selectedTab: AppTab = .bot
    @State private var returnToLogin = false
    /// MAC-30：Web 休眠控制器（内存压力 / 非可见 5 分钟 / 无活动下载 / 无脏表单三条件齐备才休眠）。
    /// 双端声明（iOS 恒 nil）；配置合法后在 macOS `.onChange` 里创建一次。
    @State private var webLifecycle: WebLifecycleController?

    #if os(macOS)
    // 首次选中才创建 WKWebView，之后和 Bot 一样保留页面状态。
    @State private var hasOpenedWeb = false
    // 窗口内独立设置路由（对齐 Codex：左分类导航 + 右纯净画布，取代独立设置小弹窗）。
    @State private var showingSettings = false
    @State private var settingsCategory: SettingsCategory = .general
    #endif

    var body: some View {
        Group {
            if let issue = model.startupConfigurationIssue {
                // fail-closed：启动配置非法时不进入 Bot/Web 标签（不创建网络/WebView）。
                #if os(macOS)
                if showingSettings {
                    SettingsView(
                        settings: settings,
                        model: model,
                        initialCategory: settingsCategory,
                        onClose: { showingSettings = false }
                    )
                } else {
                    StartupConfigurationErrorView(model: model, issue: issue) {
                        settingsCategory = .connection
                        showingSettings = true
                    }
                }
                #else
                StartupConfigurationErrorView(model: model, issue: issue)
                #endif
            } else {
                #if os(macOS)
                macOSTabs
                    .onChange(of: settings.appearance) { _, _ in model.applyAppearance() }
                    .focusedSceneValue(\.fachuanSwitchTab) { isBot in
                        showingSettings = false
                        selectedTab = isBot ? .bot : .web
                        if !isBot { hasOpenedWeb = true }
                    }
                    .focusedSceneValue(\.fachuanOpenSettings) {
                        settingsCategory = .general
                        showingSettings = true
                    }
                    .onReceive(NotificationCenter.default.publisher(for: .fachuanSwitchTab)) { note in
                        guard !isSecondaryWindow,
                              let raw = note.userInfo?["tab"] as? String else { return }
                        let isBot = raw == "bot"
                        showingSettings = false
                        selectedTab = isBot ? .bot : .web
                        if !isBot { hasOpenedWeb = true }
                    }
                    .onReceive(NotificationCenter.default.publisher(for: .fachuanOpenSettings)) { _ in
                        guard !isSecondaryWindow else { return }
                        settingsCategory = .general
                        showingSettings = true
                    }
                #else
                iOSTabs
                    .preferredColorScheme(Self.preferredScheme(settings.appearance))
                #endif
            }
        }
        .overlay { privacyShieldOverlay }
        .fachuanTextScale(settings.textScale)
        .onContinueUserActivity(CSSearchableItemActionType) { activity in
            model.handleSpotlightActivity(activity)
        }
        .onContinueUserActivity(HandoffCoordinator.viewSessionActivityType) { activity in
            model.handleHandoffActivity(activity)
        }
        .onReceive(NotificationCenter.default.publisher(for: .fachuanQuickPromptFromEcosystem)) { note in
            guard !isSecondaryWindow, let text = note.userInfo?["text"] as? String else { return }
            let autoSend = (note.userInfo?["autoSend"] as? Bool) ?? false
            model.ingestEcosystemPrompt(text, autoSend: autoSend)
        }
        #if os(macOS)
        .onReceive(NotificationCenter.default.publisher(for: .fachuanQuickAskService)) { note in
            guard !isSecondaryWindow,
                  let raw = note.userInfo?["kind"] as? String,
                  let kind = QuickAskServiceKind(rawValue: raw),
                  let text = note.userInfo?["text"] as? String else { return }
            QuickAskPanelController.shared.presentService(kind, text: text, model: model)
        }
        #endif
        .onReceive(NotificationCenter.default.publisher(for: .fachuanOpenTaskCenterFromEcosystem)) { _ in
            guard !isSecondaryWindow else { return }
            model.requestedTab = (UUID(), true)
            model.requestedOpenTaskCenter = UUID()
        }
        .onReceive(NotificationCenter.default.publisher(for: .fachuanSharedAttachmentsFromEcosystem)) { note in
            guard !isSecondaryWindow,
                  let attachments = note.userInfo?["attachments"] as? [OutgoingAttachment] else { return }
            model.ingestEcosystemAttachments(attachments)
        }
        #if os(macOS)
        .onAppear { consumePendingOpenSettings() }
        .onChange(of: model.pendingOpenSettings) { _, _ in consumePendingOpenSettings() }
        .onChange(of: settings.globalHotKeyEnabled) { _, enabled in
            guard !isSecondaryWindow else { return }
            GlobalHotKeyManager.shared.configure(enabled: enabled) { [model] in
                QuickAskPanelController.shared.toggle(model: model)
            }
        }
        // MAC-19：屏幕共享隐身护盾 + 剪贴板免记入历史镜像。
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
        #endif
        .onChange(of: model.requestedTab?.id) { _, _ in
            guard let req = model.requestedTab else { return }
            #if os(macOS)
            showingSettings = false
            if !req.isBot { hasOpenedWeb = true }
            #endif
            selectedTab = req.isBot ? .bot : .web
        }
        .onChange(of: model.requestedOpenTaskCenter) { _, id in
            guard id != nil, !isSecondaryWindow else { return }
            #if os(macOS)
            showingSettings = false
            #endif
            selectedTab = .bot
        }
        .alert("部分附件未添加", isPresented: Binding(
            get: { model.attachmentRejectionNotice != nil },
            set: { if !$0 { model.attachmentRejectionNotice = nil } }
        )) {
            Button("好", role: .cancel) { model.attachmentRejectionNotice = nil }
        } message: {
            Text(model.attachmentRejectionNotice ?? "")
        }
        .task {
            model.applyAppearance()
            #if os(macOS)
            if !isSecondaryWindow {
                GlobalHotKeyManager.shared.configure(enabled: settings.globalHotKeyEnabled) { [model] in
                    QuickAskPanelController.shared.toggle(model: model)
                }
            }
            #endif
            NotificationCenterBridge.installTapHandler { [model] userInfo in
                model.handleNotificationTap(userInfo: userInfo)
            }
            #if os(macOS)
            NotificationCenterBridge.bannerSuppressionProvider = {
                ScreenShareStealthController.shared.isSuppressingSystemBanners
            }
            #endif
            if model.startupConfigurationIssue == nil {
                await model.restore()
            }
            #if DEBUG
            // 仅调试：本地验收免手输（FACHUAN_DEV_LOGIN=user:pass）
            if model.startupConfigurationIssue == nil,
               model.user == nil,
               let raw = ProcessInfo.processInfo.environment["FACHUAN_DEV_LOGIN"],
               let colon = raw.firstIndex(of: ":") {
                let user = String(raw[..<colon])
                let pass = String(raw[raw.index(after: colon)...])
                await model.login(username: user, password: pass)
            }
            #endif
        }
    }

    #if os(macOS)
    /// MAC-30：配置合法后创建一次 Web 生命周期控制器；休眠时把 `hasOpenedWeb` 翻回 false，
    /// 让 SwiftUI 销毁 WKWebView（释放 WebContent 数百 MB），内存态 webDataStore cookie 保留。
    private func configureWebLifecycle(_ config: AppModel.WebTabConfiguration) {
        guard case let .ready(webURL) = config, webLifecycle == nil else { return }
        let lifecycle = WebLifecycleController(webURL: webURL)
        lifecycle.onHibernate = {
            model.requestedWebPath = nil
            hasOpenedWeb = false
        }
        webLifecycle = lifecycle
    }

    /// MAC-R1-002：消费 `⌘,` / 菜单栏工作台写入的持久打开设置请求（一次即清）。
    /// 只由主窗口消费；独立办案窗口不抢设置路由。
    private func consumePendingOpenSettings() {
        guard !isSecondaryWindow, model.consumeOpenSettingsRequest() else { return }
        settingsCategory = .general
        showingSettings = true
    }
    #endif

    private static func preferredScheme(_ raw: String) -> ColorScheme? {
        switch raw {
        case "light": return .light
        case "dark": return .dark
        default: return nil
        }
    }

    private var botTab: some View {
        #if os(macOS)
        BotTabView(
            model: model,
            onWebLogin: {
                returnToLogin = model.needsAccessVerification
                selectedTab = .web
            },
            isActive: selectedTab == .bot && !showingSettings,
            isSecondaryWindow: isSecondaryWindow,
            onOpenSettings: {
                settingsCategory = .general
                showingSettings = true
            }
        )
        #else
        BotTabView(model: model, onWebLogin: {
            returnToLogin = model.needsAccessVerification
            selectedTab = .web
        }, isActive: selectedTab == .bot, isSecondaryWindow: isSecondaryWindow)
        #endif
    }

    private var webTab: some View {
        Group {
            if let apiURL = model.apiURL {
                switch model.webTabConfiguration {
                case let .blocked(issue):
                    // AUDIT P1-7 fail-closed：Web 地址非法时不创建 WKWebView、不注入 JWT，
                    // 避免任意 origin 拿到登录态；Bot 标签页不受影响。
                    #if os(macOS)
                    WebConfigurationErrorView(issue: issue, rawValue: settings.webURL) {
                        settingsCategory = .connection
                        showingSettings = true
                    }
                    #else
                    WebConfigurationErrorView(issue: issue, rawValue: settings.webURL, model: model)
                    #endif
                case let .ready(webURL):
                    if model.needsAccessVerification {
                        AccessVerificationView(
                            site: apiURL,
                            dataStore: model.webDataStore,
                            session: model.session
                        ) {
                            model.needsAccessVerification = false
                            model.loginError = nil
                            if returnToLogin { selectedTab = .bot }
                            returnToLogin = false
                        }
                    } else {
                        webContent(apiURL: apiURL, webURL: webURL)
                    }
                }
            } else {
                #if os(macOS)
                StartupConfigurationErrorView(model: model, issue: model.startupConfigurationIssue ?? .malformed) {
                    settingsCategory = .connection
                    showingSettings = true
                }
                #else
                StartupConfigurationErrorView(model: model, issue: model.startupConfigurationIssue ?? .malformed)
                #endif
            }
        }
        // 账号交接时 AppModel 轮换 webDataStore；NSViewRepresentable 的 updateNSView 不会因 store 变化重建 WKWebView，
        // 用代次做 .id 强制销毁旧 WebView（旧账号页面一并消失）并新建带新 store 的实例。
        .id(model.webDataStoreGeneration)
    }

    /// 隐私遮罩挂在根层：同时覆盖 Bot / Web / 认证页与 secondary-bot 窗口；
    /// 状态源仍是 BiometricLockController + 系统锁（含睡眠/快速用户切换）。
    @ViewBuilder
    private var privacyShieldOverlay: some View {
        let state = model.biometricLock.shieldState(
            accountID: model.monitorAccountID ?? "",
            sceneShielded: shouldShowPrivacyShield,
            deviceLocked: model.isMacScreenLocked
        )
        if state.isShielded {
            #if os(macOS)
            // C-12：隐私遮罩出现（系统锁屏 / 生物识别锁 / lockOnInactive 切后台）时，
            // 独立 NSPanel 不受根层遮罩覆盖，必须同时收起全局速问面板。
            PrivacyShieldView(state: state) {
                if state.unlockPrompt == .manualSignIn {
                    Task { await model.logout() }
                } else {
                    Task { await model.biometricLock.unlock() }
                }
            }
            .onAppear { QuickAskPanelController.shared.dismiss() }
            #else
            PrivacyShieldView(state: state) {
                if state.unlockPrompt == .manualSignIn {
                    Task { await model.logout() }
                } else {
                    Task { await model.biometricLock.unlock() }
                }
            }
            #endif
        }
    }

    private var shouldShowPrivacyShield: Bool {
        #if os(macOS)
        // 与菜单栏工作台共用同一 App 级判据（AUDIT P1-8）：系统锁屏/睡眠/快速切换、
        // lockOnInactive 切后台（NSApplication 活跃状态，MenuBarExtra 独立 Scene 亦适用）。
        return model.isMacScreenLocked || model.isInactivityShielded
        #else
        return scenePhase != .active
        #endif
    }

    private func webContent(apiURL: URL, webURL: URL) -> some View {
        WebTabView(
            url: webURL,
            apiBaseURL: apiURL,
            dataStore: model.webDataStore,
            onAccessRequired: { model.needsAccessVerification = true },
            tokens: model.tokens,
            onTokenReceived: { access, refresh in
                Task { @MainActor in
                    model.saveWebTokens(access: access, refresh: refresh)
                }
            },
            onLogout: {
                Task { @MainActor in
                    model.webLogout()
                }
            },
            refreshHandler: {
                await model.refreshTokensForWeb()
            },
            navigationRequest: model.requestedWebPath,
            isActive: {
                #if os(macOS)
                return selectedTab == .web && !showingSettings
                #else
                return selectedTab == .web
                #endif
            }(),
            lifecycle: webLifecycle
        )
    }

    #if os(macOS)
    private var macOSTabs: some View {
        ZStack {
            tabContent(.bot) { botTab }
            if hasOpenedWeb || selectedTab == .web {
                // 首次打开 Web 是「插入」：不带 transition 会直接盖在 Bot 上，淡出变硬切。
                tabContent(.web) { webTab }
                    .transition(.opacity)
            }
            if showingSettings {
                SettingsView(
                    settings: settings,
                    model: model,
                    initialCategory: settingsCategory,
                    onClose: { showingSettings = false }
                )
                .transition(.opacity)
            }
        }
        // Bot / Web / 设置互切统一 0.16s 纯透明度过渡（高频切换不加位移；Reduce Motion 直接切）。
        .animation(FachuanMotion.animation(FachuanMotion.tabSwitch, reduceMotion: reduceMotion), value: selectedTab)
        .animation(FachuanMotion.animation(FachuanMotion.tabSwitch, reduceMotion: reduceMotion), value: showingSettings)
        .toolbarBackground(.hidden, for: .windowToolbar)
        .toolbar {
            if !showingSettings {
                // MAC-19：屏幕共享隐身护盾开启时顶栏常驻琥珀色胶囊徽标。
                if settings.screenShareStealthEnabled {
                    ToolbarItem(placement: .primaryAction) {
                        ScreenShareStealthBadge()
                    }
                }
                // 在同一工具栏区域留出弹性空间，否则切换器会紧跟分栏分隔线。
                ToolbarItem(placement: .primaryAction) { Spacer() }
                ToolbarItem(placement: .primaryAction) {
                    tabSwitcher
                }
            }
        }
        .onChange(of: selectedTab) { _, tab in
            if tab == .web {
                // MAC-30：休眠后重新打开 Web 时直跳休眠前业务页（同源相对路径）。
                if let path = webLifecycle?.consumeHibernatedPath() {
                    model.requestedWebPath = (UUID(), path)
                }
                hasOpenedWeb = true
                // 只在离开 Bot 时让出焦点：隐藏的 WebView 不应继续握着第一响应者。
                // 切回 Bot 由 BotTabView.isActive → focusComposerTrigger 显式令牌异步拉回 Composer。
                NSApp.keyWindow?.makeFirstResponder(nil)
            }
        }
        .onChange(of: model.webTabConfiguration, initial: true) { _, config in
            configureWebLifecycle(config)
        }
        .onChange(of: model.webDataStoreGeneration) { _, _ in
            webLifecycle?.reset()
        }
        .onChange(of: settings.updateChannel, initial: true) { _, channel in
            AppUpdaterBridge.shared.applyChannel(channel)
        }
    }

    /// Bot / Web 是「标签导航」而非值选择：macOS 27 上用 `.tabs`（VoiceOver 读作 tabs），
    /// 旧 SDK 或 macOS 14–26 退回 `.segmented`。`.tabs` 符号只在 macOS 27 SDK 存在，
    /// 故需 `#if compiler(>=6.4)`（Xcode 27 工具链）+ `if #available(macOS 27.0, *)` 双闸。
    @ViewBuilder
    private var tabSwitcher: some View {
        #if compiler(>=6.4)
        if #available(macOS 27.0, *) {
            tabSwitcherPicker.pickerStyle(.tabs)
        } else {
            tabSwitcherPicker.pickerStyle(.segmented)
        }
        #else
        tabSwitcherPicker.pickerStyle(.segmented)
        #endif
    }

    private var tabSwitcherPicker: some View {
        Picker("视图切换", selection: $selectedTab) {
            Text("Bot").tag(AppTab.bot)
            Text("Web").tag(AppTab.web)
        }
        .labelsHidden()
        .frame(width: 104)
        .help("切换 Bot / Web")
    }

    /// Bot 始终留在底层不透明（保证侧栏毛玻璃不吃到整窗实底、切换过程中不露窗口背板）；
    /// Web 与设置页覆在其上做 0↔1 透明度淡入淡出：切到 Web = Web 淡入盖过 Bot，
    /// 切回 Bot = Web 淡出露出 Bot；设置页本身不透明，淡入/淡出同理。
    private func tabContent(_ tab: AppTab, @ViewBuilder content: () -> some View) -> some View {
        let selected = selectedTab == tab
        let interactive = selected && !showingSettings
        return content()
            .opacity(tab == .bot || selected ? 1 : 0)
            .allowsHitTesting(interactive)
            .accessibilityHidden(!interactive)
            .disabled(!interactive)
    }
    #else
    private var iOSTabs: some View {
        TabView(selection: $selectedTab) {
            botTab
                .tabItem {
                    Label("Bot", systemImage: "bubble.left.and.bubble.right")
                }
                .tag(AppTab.bot)

            webTab
                .tabItem {
                    Label("Web", systemImage: "globe")
                }
                .tag(AppTab.web)
        }
        // AUDIT P3-1：iOS 没有 Sparkle 周期检查，启动恢复登录（或首次登录成功）后按 24h 节流
        // 自动查一次 appcast；不阻塞启动，失败静默（结果不写 UI），并发/重复触发由 AppModel 去重。
        .task(id: model.user != nil) {
            guard model.user != nil else { return }
            await model.autoCheckForUpdatesIfDue()
        }
    }
    #endif
}

#if os(macOS)
/// 菜单栏工作台「打开设置」：写持久请求标记，由主窗口 `consumePendingOpenSettings` 消费一次。
/// （MAC-R1-002：主窗口可能尚未建好，禁用同步 NotificationCenter.post。）
@MainActor
func fachuanRequestOpenSettingsFromMenuBar(model: AppModel) {
    model.requestOpenSettings()
}
#endif

/// Web 地址配置非法（AUDIT P1-7 fail-closed）：不创建 WKWebView、不注入 JWT，只说明原因与设置入口。
/// `rawValue` 是本机设置里当前填写的地址（非凭据），便于用户对照修正。
private struct WebConfigurationErrorView: View {
    let issue: DeploymentURLIssue
    let rawValue: String
    #if os(macOS)
    let onOpenSettings: () -> Void
    #else
    let model: AppModel
    @State private var showSettings = false
    #endif

    var body: some View {
        ContentUnavailableView {
            Label("Web 地址配置无效", systemImage: "exclamationmark.triangle")
        } description: {
            Text("为保护登录凭证，应用不会向该地址加载页面或注入登录态。\n\(issue.message)\n当前填写的地址：\(rawValue)\n请在设置 → 连接与更新中修正 Web 地址，然后重新启动应用。")
        } actions: {
            #if os(macOS)
            Button("打开设置…", action: onOpenSettings)
            #else
            Button("打开设置…") { showSettings = true }
                .sheet(isPresented: $showSettings) {
                    iOSSettingsView(settings: model.settings, model: model)
                }
            #endif
        }
    }
}

/// 启动配置非法（fail-closed）：不创建网络/钥匙串依赖，只显示原因与设置入口。
private struct StartupConfigurationErrorView: View {
    let model: AppModel
    let issue: DeploymentURLIssue
    #if os(macOS)
    let onOpenSettings: () -> Void
    #else
    @State private var showSettings = false
    #endif

    var body: some View {
        ContentUnavailableView {
            Label("服务器地址配置无效", systemImage: "exclamationmark.triangle")
        } description: {
            Text("应用已停止联网：\(issue.message)\n请在设置 → 连接与更新中修正 API 地址，然后重新启动应用。")
        } actions: {
            #if os(macOS)
            Button("打开设置…", action: onOpenSettings)
            #else
            Button("打开设置…") { showSettings = true }
                .sheet(isPresented: $showSettings) {
                    iOSSettingsView(settings: model.settings, model: model)
                }
            #endif
        }
    }
}

#if os(macOS)
extension AppModel {
    /// 菜单栏图标与速问面板共用的角标状态：待批（已验证归属且未过期的审批/提问）
    /// + 运行中（活跃流式会话与已核实的运行中任务，按会话去重）。
    var menuBarBadgeState: MenuBarBadgeState {
        let pending = taskMonitor?.pending.entries.values.filter(\.isActionable).count ?? 0
        var runningIDs = store?.activeStreamingSessionIDs ?? []
        if let monitor = taskMonitor {
            for task in monitor.tasks where task.state == .running && task.verification == .verifiedTask {
                if !task.sessionId.isEmpty { runningIDs.insert(task.sessionId) }
            }
        }
        return MenuBarBadgeState(pending: pending, running: runningIDs.count)
    }
}

/// 菜单栏图标只交 SF Symbols 模板图（深浅色 / 选中态 / 非活跃显示器变暗由系统着色，别放 `Brand.xcassets` 彩色图）。
/// 待批与运行中在图标上分开，数字是两者总数，明细在悬停与 VoiceOver 共用的 `summary` 里。
private struct MenuBarIconLabel: View {
    @Bindable var model: AppModel
    @Environment(\.openWindow) private var openWindow

    var body: some View {
        let state = model.menuBarBadgeState
        HStack(spacing: 3) {
            Image(systemName: state.symbolName)
                .symbolRenderingMode(.monochrome)
            if let countText = state.countText {
                Text(countText)
                    .font(.system(size: 11, weight: .semibold).monospacedDigit())
            }
        }
        .help(state.summary)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(Text(state.summary))
        .task {
            OpenEventBridge.shared.registerOpenMainWindow { openWindow(id: "main") }
            OpenEventBridge.shared.registerOpenSecondaryWindow { openWindow(id: "secondary-bot") }
        }
    }
}

/// macOS 菜单栏工作台容器：把 AppModel 的菜单栏 store 与壳层动作接给 `MenuBarRootView`。
private struct FachuanMenuBarContainer: View {
    @Bindable var model: AppModel
    @Bindable var settings: SettingsStore
    @Environment(\.openWindow) private var openWindow

    /// 主窗只允许 1 个（R2-005）：先在 NSApp.windows 里用 `MainWindowMatcher` 找已有主窗
    /// （`Window("法穿", id: "main")` 的 identifier 是 `main`，兼容旧 `main-AppWindow-N`，排除 `secondary-bot*`；
    /// 含已关闭但仍在列表里的隐藏窗），一个都没有才让 SwiftUI `openWindow(id: "main")` 新建/重显。
    private func showMainWindow() {
        let candidates = NSApp.windows.filter {
            MainWindowMatcher.isMain(windowID: $0.identifier?.rawValue, title: $0.title)
        }
        if let window = candidates.first(where: \.isVisible) ?? candidates.first {
            if window.isMiniaturized { window.deminiaturize(nil) }
            window.makeKeyAndOrderFront(nil)
        } else {
            openWindow(id: "main")
        }
        NSApp.activate()
    }

    private var actions: MenuBarActionHandlers {
        MenuBarActionHandlers(
            openMainWindow: { showMainWindow() },
            openSettings: {
                showMainWindow()
                model.requestOpenSettings()
            },
            openWebPath: { path in
                model.openInWeb(path: path)
                showMainWindow()
            },
            updatePreferences: { preferences in
                settings.menuBarPreferences = preferences
            }
        )
    }

    var body: some View {
        MenuBarRootView(
            preferences: Binding(
                get: { settings.menuBarPreferences },
                set: { settings.menuBarPreferences = $0 }
            ),
            store: model.menuBarStore,
            isLoggedIn: model.user != nil,
            // AUDIT P1-8：与主窗同源（系统锁屏 / 生物识别锁 / lockOnInactive 切后台）。
            isPrivacyShielded: model.isPrivacyShielded,
            actions: actions
        )
        .task {
            OpenEventBridge.shared.registerOpenMainWindow { openWindow(id: "main") }
        }
    }
}

#endif
