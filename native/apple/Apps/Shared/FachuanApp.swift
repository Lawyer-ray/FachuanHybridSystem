import CoreSpotlight
import SwiftUI
import FachuanKit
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
        _settings = State(initialValue: settings)
        _model = State(initialValue: AppModel(settings: settings))
        NotificationCenterBridge.installSystemDelegate()
    }

    @SceneBuilder
    var body: some Scene {
        #if os(macOS)
        mainWindow
            .commands { FachuanCommands() }

        WindowGroup("独立办案窗口", id: "secondary-bot") {
            AppRootView(settings: settings, model: model, isSecondaryWindow: true)
                .frame(minWidth: 900, minHeight: 600)
        }
        .windowToolbarStyle(.unifiedCompact(showsTitle: false))

        Settings { SettingsView(settings: settings, model: model) }

        MenuBarExtra {
            FachuanMenuBarView(model: model)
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
        let windows = WindowGroup {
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
    @State private var selectedTab: AppTab = .bot
    @State private var returnToLogin = false

    #if os(macOS)
    // 首次选中才创建 WKWebView，之后和 Bot 一样保留页面状态。
    @State private var hasOpenedWeb = false
    #endif

    var body: some View {
        Group {
            #if os(macOS)
            macOSTabs
                .onChange(of: settings.appearance) { _, _ in model.applyAppearance() }
                .focusedSceneValue(\.fachuanSwitchTab) { isBot in
                    selectedTab = isBot ? .bot : .web
                    if !isBot { hasOpenedWeb = true }
                }
                .onReceive(NotificationCenter.default.publisher(for: .fachuanSwitchTab)) { note in
                    guard !isSecondaryWindow,
                          let raw = note.userInfo?["tab"] as? String else { return }
                    let isBot = raw == "bot"
                    selectedTab = isBot ? .bot : .web
                    if !isBot { hasOpenedWeb = true }
                }
            #else
            iOSTabs
                .preferredColorScheme(Self.preferredScheme(settings.appearance))
            #endif
        }
        .onOpenURL { url in
            model.handleOpenURL(url)
        }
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
            selectedTab = req.isBot ? .bot : .web
            #if os(macOS)
            if !req.isBot { hasOpenedWeb = true }
            #endif
        }
        .onChange(of: model.requestedOpenTaskCenter) { _, id in
            guard id != nil, !isSecondaryWindow else { return }
            selectedTab = .bot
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
            await model.restore()
            #if DEBUG
            // 仅调试：本地验收免手输（FACHUAN_DEV_LOGIN=user:pass）
            if model.user == nil,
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
        BotTabView(model: model, onWebLogin: {
            returnToLogin = model.needsAccessVerification
            selectedTab = .web
        }, isActive: selectedTab == .bot, isSecondaryWindow: isSecondaryWindow)
    }

    @ViewBuilder
    private var webTab: some View {
        if model.needsAccessVerification {
            AccessVerificationView(
                site: model.apiURL,
                dataStore: model.webDataStore,
                session: model.session
            ) {
                model.needsAccessVerification = false
                model.loginError = nil
                if returnToLogin { selectedTab = .bot }
                returnToLogin = false
            }
        } else {
            webContent
        }
    }

    private var webContent: some View {
        WebTabView(
            url: model.webURL,
            apiBaseURL: model.apiURL,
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
            navigationRequest: model.requestedWebPath
        )
    }

    #if os(macOS)
    private var macOSTabs: some View {
        ZStack {
            tabContent(.bot) { botTab }
            if hasOpenedWeb || selectedTab == .web {
                tabContent(.web) { webTab }
            }
        }
        .toolbar {
            // 在同一工具栏区域留出弹性空间，否则切换器会紧跟分栏分隔线。
            ToolbarItem(placement: .primaryAction) { Spacer() }
            ToolbarItem(placement: .primaryAction) {
                Picker("视图切换", selection: $selectedTab) {
                    Text("Bot").tag(AppTab.bot)
                    Text("Web").tag(AppTab.web)
                }
                .pickerStyle(.segmented)
                .labelsHidden()
                .frame(width: 104)
                .help("切换 Bot / Web")
            }
        }
        .onChange(of: selectedTab) { _, tab in
            if tab == .web { hasOpenedWeb = true }
            // 隐藏的一方可能还握着第一响应者（如 WebView 里的输入框），切页时主动让出焦点。
            NSApp.keyWindow?.makeFirstResponder(nil)
        }
    }

    private func tabContent(_ tab: AppTab, @ViewBuilder content: () -> some View) -> some View {
        let active = selectedTab == tab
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

#if os(macOS)
private struct MenuBarIconLabel: View {
    @Bindable var model: AppModel

    private var badgeCount: Int {
        let pending = model.taskMonitor?.pending.entries.values.filter(\.isActionable).count ?? 0
        var runningIDs = model.store?.activeStreamingSessionIDs ?? []
        if let monitor = model.taskMonitor {
            for task in monitor.tasks where task.state == .running && task.verification == .verifiedTask {
                if !task.sessionId.isEmpty { runningIDs.insert(task.sessionId) }
            }
        }
        return pending + runningIDs.count
    }

    var body: some View {
        HStack(spacing: 3) {
            Image(systemName: badgeCount > 0 ? "bubble.left.and.exclamationmark.bubble.right.fill" : "bubble.left.and.bubble.right")
            if badgeCount > 0 {
                Text("\(badgeCount)")
                    .font(.system(size: 11, weight: .semibold).monospacedDigit())
            }
        }
    }
}

/// macOS 菜单栏常驻与悬浮速问窗：关掉主窗口也不中断后台监控，可一键读取剪贴板发起提问。
private struct FachuanMenuBarView: View {
    @Bindable var model: AppModel
    @Environment(\.openWindow) private var openWindow
    @State private var quickText = ""

    private var pendingCount: Int {
        model.taskMonitor?.pending.entries.values.filter(\.isActionable).count ?? 0
    }

    private var runningCount: Int {
        var ids = model.store?.activeStreamingSessionIDs ?? []
        if let monitor = model.taskMonitor {
            for task in monitor.tasks where task.state == .running && task.verification == .verifiedTask {
                if !task.sessionId.isEmpty { ids.insert(task.sessionId) }
            }
        }
        return ids.count
    }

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

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text("法穿SI Copilot")
                    .font(.headline)
                Spacer()
                if pendingCount > 0 {
                    Text("\(pendingCount) 待批")
                        .font(.caption)
                        .foregroundStyle(.orange)
                }
                if runningCount > 0 {
                    Text("\(runningCount) 运行中")
                        .font(.caption)
                        .foregroundStyle(.blue)
                }
            }

            if model.user == nil {
                Text("尚未登录，请先打开主窗口登录。")
                    .font(.caption)
                    .foregroundStyle(.secondary)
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
                        NSApp.activate(ignoringOtherApps: true)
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
                        NSApp.activate(ignoringOtherApps: true)
                    }
                    .buttonStyle(.borderedProminent)
                    .controlSize(.small)
                    .disabled(!canDirectSend)
                }

                Divider()

                Button("打开任务中心") {
                    model.requestedTab = (UUID(), true)
                    model.requestedOpenTaskCenter = UUID()
                    NSApp.activate(ignoringOtherApps: true)
                }
                .buttonStyle(.plain)

                Button("新建独立办案窗口") {
                    openWindow(id: "secondary-bot")
                    NSApp.activate(ignoringOtherApps: true)
                }
                .buttonStyle(.plain)
            }

            Divider()

            HStack {
                Button("显示主窗口") {
                    NSApp.activate(ignoringOtherApps: true)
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
