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
    }

    @SceneBuilder
    var body: some Scene {
        #if os(macOS)
        mainWindow
            .commands { FachuanCommands(settings: settings) }

        WindowGroup("独立办案窗口", id: "secondary-bot") {
            AppRootView(settings: settings, model: model, isSecondaryWindow: true)
                .frame(minWidth: 900, minHeight: 600)
        }
        .windowToolbarStyle(.unifiedCompact(showsTitle: false))
        .commands { FachuanCommands(settings: settings) }

        MenuBarExtra {
            FachuanMenuBarView(model: model).fachuanTextScale(settings.textScale)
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
        let windows = WindowGroup("法穿", id: "main") {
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
    @State private var selectedTab: AppTab = .bot
    @State private var returnToLogin = false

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
        .onChange(of: settings.globalHotKeyEnabled) { _, enabled in
            guard !isSecondaryWindow else { return }
            GlobalHotKeyManager.shared.configure(enabled: enabled) { [model] in
                QuickAskPanelController.shared.toggle(model: model)
            }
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
                    webContent(apiURL: apiURL)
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
            PrivacyShieldView(state: state) {
                if state.unlockPrompt == .manualSignIn {
                    Task { await model.logout() }
                } else {
                    Task { await model.biometricLock.unlock() }
                }
            }
        }
    }

    private var shouldShowPrivacyShield: Bool {
        #if os(macOS)
        return model.isMacScreenLocked || (model.settings.lockOnInactive && scenePhase != .active)
        #else
        return scenePhase != .active
        #endif
    }

    private func webContent(apiURL: URL) -> some View {
        WebTabView(
            url: model.webURL,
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
            }()
        )
    }

    #if os(macOS)
    private var macOSTabs: some View {
        ZStack {
            tabContent(.bot) { botTab }
            if hasOpenedWeb || selectedTab == .web {
                tabContent(.web) { webTab }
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
        .toolbarBackground(.hidden, for: .windowToolbar)
        .toolbar {
            if !showingSettings {
                // 在同一工具栏区域留出弹性空间，否则切换器会紧跟分栏分隔线。
                ToolbarItem(placement: .primaryAction) { Spacer() }
                ToolbarItem(placement: .primaryAction) {
                    tabSwitcher
                }
            }
        }
        .onChange(of: selectedTab) { _, tab in
            if tab == .web {
                hasOpenedWeb = true
                // 只在离开 Bot 时让出焦点：隐藏的 WebView 不应继续握着第一响应者。
                // 切回 Bot 由 BotTabView.isActive → focusComposerTrigger 显式令牌异步拉回 Composer。
                NSApp.keyWindow?.makeFirstResponder(nil)
            }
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

    private func tabContent(_ tab: AppTab, @ViewBuilder content: () -> some View) -> some View {
        let active = selectedTab == tab && !showingSettings
        return content()
            .opacity(active ? 1 : 0)
            .allowsHitTesting(active)
            .accessibilityHidden(!active)
            .disabled(!active)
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
    }
    #endif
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
        }
    }
}

/// macOS 菜单栏常驻与悬浮速问窗：关掉主窗口也不中断后台监控，可一键读取剪贴板发起提问。
private struct FachuanMenuBarView: View {
    @Bindable var model: AppModel
    @Environment(\.openWindow) private var openWindow
    @State private var quickText = ""

    /// 与菜单栏图标同一份计数（见 `AppModel.menuBarBadgeState`），不在面板里重算。
    private var badge: MenuBarBadgeState { model.menuBarBadgeState }

    private var canDirectSend: Bool {
        guard let store = model.store else { return false }
        let trimmed = quickText.trimmingCharacters(in: .whitespacesAndNewlines)
        return !trimmed.isEmpty
            && store.isScopeConfirmed
            && !store.isStreaming
            && !store.isSubmitting
            && !store.isCreatingSession
            && store.runStatus?.blocksSend != true
    }

    /// 主窗只允许 1 个：先在 NSApp.windows 里找已有主窗（含已关闭但仍在列表里的隐藏窗），
    /// 一个都没有才让 SwiftUI 新建；避免 WindowGroup 的 openWindow 直接开成第 2 个主窗。
    private func showMainWindow() {
        if let window = NSApp.windows.first(where: {
            $0.identifier?.rawValue.hasPrefix("main-AppWindow") == true
        }) {
            // makeKeyAndOrderFront 不会把最小化到 Dock 的窗口还原，先 deminiaturize 再置前。
            if window.isMiniaturized { window.deminiaturize(nil) }
            window.makeKeyAndOrderFront(nil)
        } else {
            openWindow(id: "main")
        }
        NSApp.activate()
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text("法穿SI Copilot")
                    .fachuanFont(.lead, weight: .semibold)
                    .foregroundStyle(FachuanColor.foreground)
                Spacer()
                if badge.pending > 0 {
                    Text("\(badge.pending) 待批")
                        .fachuanFont(.meta, weight: .medium)
                        .foregroundStyle(FachuanColor.statusYellowFg)
                        .padding(.horizontal, 6)
                        .padding(.vertical, 2)
                        .background(FachuanColor.statusYellowBg, in: Capsule())
                }
                if badge.running > 0 {
                    Text("\(badge.running) 运行中")
                        .fachuanFont(.meta, weight: .medium)
                        .foregroundStyle(FachuanColor.statusBlueFg)
                        .padding(.horizontal, 6)
                        .padding(.vertical, 2)
                        .background(FachuanColor.statusBlueBg, in: Capsule())
                }
            }

            if model.user == nil {
                Text("尚未登录，请先打开主窗口登录。")
                    .fachuanFont(.small)
                    .foregroundStyle(FachuanColor.mutedForeground)
            } else {
                TextField("速问或粘贴要审查的条款…", text: $quickText, axis: .vertical)
                    .textFieldStyle(.roundedBorder)
                    .lineLimit(2...4)

                HStack(spacing: 8) {
                    Button("粘贴剪贴板") {
                        if let clip = NSPasteboard.general.string(forType: .string) {
                            let trimmed = clip.trimmingCharacters(in: .whitespacesAndNewlines)
                            if !trimmed.isEmpty { quickText = trimmed }
                        }
                    }
                    .controlSize(.small)

                    Spacer()

                    Button("带入草稿") {
                        guard let store = model.store else { return }
                        let trimmed = quickText.trimmingCharacters(in: .whitespacesAndNewlines)
                        guard !trimmed.isEmpty else { return }
                        store.setDraftText(trimmed, for: store.draftOwner)
                        quickText = ""
                        model.requestedTab = (UUID(), true)
                        showMainWindow()
                    }
                    .controlSize(.small)
                    .disabled(quickText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)

                    Button("直接发送") {
                        guard let store = model.store, canDirectSend else { return }
                        let trimmed = quickText.trimmingCharacters(in: .whitespacesAndNewlines)
                        let owner = store.draftOwner
                        store.setDraftText(trimmed, for: owner)
                        store.submit(store.intent())
                        quickText = ""
                        model.requestedTab = (UUID(), true)
                        showMainWindow()
                    }
                    .buttonStyle(.borderedProminent)
                    .controlSize(.small)
                    .disabled(!canDirectSend)
                }

                Divider()

                Button("打开任务中心") {
                    model.requestedTab = (UUID(), true)
                    model.requestedOpenTaskCenter = UUID()
                    showMainWindow()
                }
                .buttonStyle(.plain)

                Button("新建独立办案窗口") {
                    openWindow(id: "secondary-bot")
                    NSApp.activate()
                }
                .buttonStyle(.plain)
            }

            Divider()

            HStack {
                Button("显示主窗口") {
                    showMainWindow()
                }
                .controlSize(.small)
                Spacer()
                Button("退出") {
                    NSApp.terminate(nil)
                }
                .controlSize(.small)
            }
        }
        .padding(12)
        .frame(width: 300)
    }
}
#endif
