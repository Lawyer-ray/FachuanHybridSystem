import SwiftUI
import FachuanKit
#if os(macOS)
import AppKit
#endif

/// macOS 菜单栏工作台根视图：688×528 双栏弹窗、52pt 顶栏、三页签、空闲休憩剧场。
/// `FachuanKitUI` 不依赖 AppModel/SettingsStore：状态由 `MenuBarWorkbenchStore` 提供，
/// 偏好、主窗/设置/Web 跳转与退出动作都由 App 壳以闭包注入。
public struct MenuBarRootView: View {
    @Binding public var preferences: MenuBarPreferences
    public let store: MenuBarWorkbenchStore?
    public let isLoggedIn: Bool
    public let isPrivacyShielded: Bool
    public let actions: MenuBarActionHandlers

    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.accessibilityReduceTransparency) private var reduceTransparency
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.colorSchemeContrast) private var colorSchemeContrast

    @State private var showTheatre = false
    @State private var isSyncing = false
    @State private var previewItem: MenuBarPreviewItem?
    @State private var lastActivity = Date()
    @State private var idleTask: Task<Void, Never>?
    @State private var activityMonitor: Any?

    public init(
        preferences: Binding<MenuBarPreferences>,
        store: MenuBarWorkbenchStore?,
        isLoggedIn: Bool,
        isPrivacyShielded: Bool,
        actions: MenuBarActionHandlers
    ) {
        self._preferences = preferences
        self.store = store
        self.isLoggedIn = isLoggedIn
        self.isPrivacyShielded = isPrivacyShielded
        self.actions = actions
    }

    private var theme: MenuBarTheme { MenuBarTheme(flavor: preferences.flavor) }

    public var body: some View {
        ZStack {
            backgroundLayer
            if isPrivacyShielded {
                privacyLockLayer
            } else if !isLoggedIn || store == nil {
                loggedOutLayer
            } else if let store {
                workLayer(store: store)
                    .opacity(showTheatre ? 0 : 1)
                    .scaleEffect(showTheatre ? 0.975 : 1)
                    .allowsHitTesting(!showTheatre)
                    .accessibilityHidden(showTheatre)
                if showTheatre {
                    MenuBarHyruleTheatreView(
                        theme: theme,
                        preferences: $preferences,
                        isActive: showTheatre && !isPrivacyShielded,
                        pendingCount: store.counts.total,
                        onExit: { showTheatre = false }
                    )
                    .transition(.opacity)
                }
            }
        }
        .frame(width: 688, height: 528)
        .clipShape(RoundedRectangle(cornerRadius: 18, style: .continuous))
        .overlay(frameOverlay)
        .background(FachuanColor.background)
        .sheet(item: $previewItem) { item in
            MenuBarFilePreviewSheet(file: item.file)
        }
        .onAppear { startSession() }
        .onDisappear { endSession() }
        .onChange(of: isPrivacyShielded) { _, shielded in
            if shielded {
                showTheatre = false
                stopIdleTask()
            } else {
                startIdleTask()
                if let store {
                    Task { await store.loadInitial() }
                }
            }
        }
        .onChange(of: isLoggedIn) { _, loggedIn in
            if !loggedIn {
                showTheatre = false
                stopIdleTask()
            } else {
                startIdleTask()
                if let store {
                    Task { await store.loadInitial() }
                }
            }
        }
    }

    // MARK: - Layers

    @ViewBuilder private var backgroundLayer: some View {
        if reduceTransparency {
            FachuanColor.background
        } else {
            ZStack {
                Image(theme.skyAssetName(for: colorScheme), bundle: .module)
                    .resizable()
                    .scaledToFill()
                    .frame(width: 688, height: 528)
                    .clipped()
                LinearGradient(
                    colors: colorScheme == .dark
                        ? [Color(hex: 0x0C131B, opacity: 0.56), Color(hex: 0x0C131B, opacity: 0.06)]
                        : [Color(hex: 0xF4FAFF, opacity: 0.62), Color(hex: 0xF4FAFF, opacity: 0.04)],
                    startPoint: .top,
                    endPoint: .bottom
                )
            }
        }
    }

    @ViewBuilder private var frameOverlay: some View {
        let shape = RoundedRectangle(cornerRadius: 18, style: .continuous)
        if colorSchemeContrast == .increased {
            shape.strokeBorder(FachuanColor.borderStrong, lineWidth: 1.5)
        } else {
            shape.strokeBorder(theme.goldBorder(for: colorScheme), lineWidth: 1)
        }
        if !reduceTransparency {
            MenuBarZonaiCorners(color: theme.goldDecorative(for: colorScheme), lineWidth: 1.1, inset: 5, size: 17)
                .clipShape(shape)
        }
    }

    @ViewBuilder private var privacyLockLayer: some View {
        VStack(spacing: FachuanSpacing.md) {
            Image(systemName: "lock.fill")
                .font(.system(size: 26, weight: .semibold))
                .foregroundStyle(FachuanColor.mutedForeground)
                .accessibilityHidden(true)
            Text("法穿已锁定")
                .font(.system(size: 18, weight: .semibold))
                .foregroundStyle(FachuanColor.foreground)
            Text("解锁后重新查看工作台内容。")
                .font(.system(size: 12))
                .foregroundStyle(FachuanColor.mutedForeground)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(FachuanColor.background.opacity(reduceTransparency ? 1 : 0.92))
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("menubar.privacy.shield")
    }

    @ViewBuilder private var loggedOutLayer: some View {
        VStack(spacing: FachuanSpacing.md) {
            Image("FachuanMark", bundle: .module)
                .resizable()
                .scaledToFit()
                .frame(width: 44, height: 44)
                .accessibilityHidden(true)
            Text("尚未登录")
                .font(.system(size: 18, weight: .semibold))
                .foregroundStyle(FachuanColor.foreground)
            Text("请先打开主窗口登录法穿，菜单栏工作台会随登录自动同步。")
                .font(.system(size: 12))
                .foregroundStyle(FachuanColor.mutedForeground)
                .multilineTextAlignment(.center)
                .frame(maxWidth: 360)
            Button("打开主窗口登录", action: actions.openMainWindow)
                .buttonStyle(MenuBarPrimaryButtonStyle(theme: theme))
        }
        .padding(24)
        .menuBarCard(theme: theme, cornerRadius: FachuanRadius.panel, strong: true)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    private func workLayer(store: MenuBarWorkbenchStore) -> some View {
        VStack(spacing: 0) {
            header(store: store)
                .frame(height: 52)
            Divider().overlay(theme.goldBorder(for: colorScheme).opacity(0.5))
            Group {
                switch store.selectedTab {
                case .courtSms:
                    MenuBarCourtSmsPane(
                        store: store,
                        theme: theme,
                        preferences: $preferences,
                        actions: actions,
                        onPreview: { previewItem = MenuBarPreviewItem(file: $0) }
                    )
                case .inbox:
                    MenuBarInboxPane(
                        store: store,
                        theme: theme,
                        actions: actions,
                        onPreview: { previewItem = MenuBarPreviewItem(file: $0) }
                    )
                case .finance:
                    MenuBarFinancePane(
                        store: store,
                        theme: theme,
                        actions: actions,
                        onPreview: { previewItem = MenuBarPreviewItem(file: $0) }
                    )
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .overlay(alignment: .bottom) {
                feedbackStrip(store: store)
            }
        }
        .frame(width: 688, height: 528)
        .simultaneousGesture(TapGesture().onEnded { recordActivity() })
    }

    // MARK: - Header (52pt)

    private func header(store: MenuBarWorkbenchStore) -> some View {
        HStack(spacing: 10) {
            Button(action: actions.openMainWindow) {
                HStack(spacing: 7) {
                    ZStack {
                        RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
                            .fill(colorScheme == .dark ? Color(hex: 0x1B2633) : Color(hex: 0xFDFCF8))
                            .frame(width: 28, height: 28)
                        Image("FachuanMark", bundle: .module)
                            .resizable()
                            .scaledToFit()
                            .frame(width: 20, height: 20)
                    }
                    .overlay(
                        RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
                            .strokeBorder(theme.goldDecorative(for: colorScheme), lineWidth: 1)
                    )
                    Text("法穿")
                        .font(.system(size: 14, weight: .semibold))
                        .foregroundStyle(FachuanColor.foreground)
                }
            }
            .buttonStyle(.plain)
            .help("打开法穿主窗口")
            .accessibilityLabel("法穿，打开主窗口")

            Spacer(minLength: 4)

            MenuBarSegmentedPicker(
                options: [
                    (MenuBarTab.courtSms, MenuBarTab.courtSms.title, store.courtSmsManualCount),
                    (MenuBarTab.inbox, MenuBarTab.inbox.title, store.inboxCounts.unread),
                    (MenuBarTab.finance, MenuBarTab.finance.title, store.financePendingCount),
                ],
                selection: store.selectedTab,
                theme: theme,
                onSelect: { tab in
                    recordActivity()
                    Task { await store.selectTab(tab) }
                }
            )
            .fixedSize()

            Spacer(minLength: 4)

            HStack(spacing: 4) {
                headerIconButton(symbol: "sparkles", label: "进入海拉鲁休憩剧场", help: "隐藏功能进入休憩剧场（空闲 \(MenuBarIdlePolicy.clampedTimeout(preferences.idleTimeoutSeconds)) 秒自动进入）") {
                    enterTheatre()
                }
                headerIconButton(symbol: isSyncing ? "arrow.triangle.2.circlepath" : "arrow.clockwise", label: "同步当前页签", help: "同步当前页签") {
                    syncCurrentTab(store: store)
                }
                .rotationEffect(.degrees(isSyncing ? 360 : 0))
                .animation(FachuanMotion.animation(.linear(duration: 0.6), reduceMotion: reduceMotion), value: isSyncing)

                Menu {
                    Button("休憩剧场") { enterTheatre() }
                    Button("打开主窗口") { actions.openMainWindow() }
                    Button("设置…") { actions.openSettings() }
                    Divider()
                    Button("退出法穿") { quitApp() }
                } label: {
                    Image(systemName: "ellipsis")
                        .font(.system(size: 14, weight: .semibold))
                        .foregroundStyle(FachuanColor.foreground)
                        .frame(width: 28, height: 28)
                        .contentShape(Circle())
                }
                .menuStyle(.borderlessButton)
                .menuIndicator(.hidden)
                .frame(width: 28, height: 28)
                .accessibilityLabel("更多")
            }
        }
        .padding(.horizontal, 12)
    }

    private func headerIconButton(
        symbol: String,
        label: String,
        help: String,
        action: @escaping () -> Void
    ) -> some View {
        Button(action: action) {
            Image(systemName: symbol)
                .font(.system(size: 13, weight: .semibold))
                .foregroundStyle(FachuanColor.foreground)
                .frame(width: 28, height: 28)
                .background(theme.surfaceFill(for: colorScheme), in: Circle())
                .overlay(Circle().strokeBorder(theme.goldBorder(for: colorScheme), lineWidth: 0.75))
        }
        .buttonStyle(.plain)
        .help(help)
        .accessibilityLabel(label)
    }

    // MARK: - Feedback strip

    @ViewBuilder private func feedbackStrip(store: MenuBarWorkbenchStore) -> some View {
        if let error = store.lastError, !error.isEmpty {
            MenuBarErrorBanner(message: error, onDismiss: { store.clearFeedback() })
                .padding(.horizontal, 12)
                .padding(.bottom, 8)
        } else if let info = store.lastInfo, !info.isEmpty {
            HStack(spacing: 6) {
                Image(systemName: "checkmark.circle.fill")
                    .font(.system(size: 10, weight: .semibold))
                    .foregroundStyle(FachuanColor.statusGreenFg)
                    .accessibilityHidden(true)
                Text(info)
                    .font(.system(size: 11))
                    .foregroundStyle(FachuanColor.statusGreenFg)
                    .lineLimit(1)
                Spacer(minLength: 0)
                Button {
                    store.clearFeedback()
                } label: {
                    Image(systemName: "xmark")
                        .font(.system(size: 9, weight: .bold))
                        .foregroundStyle(FachuanColor.statusGreenFg)
                }
                .buttonStyle(.plain)
                .accessibilityLabel("关闭提示")
            }
            .padding(.horizontal, 10)
            .padding(.vertical, 5)
            .background(FachuanColor.statusGreenBg.opacity(0.92), in: Capsule())
            .padding(.horizontal, 14)
            .padding(.bottom, 8)
            .transition(.opacity)
        }
    }

    // MARK: - Actions

    private func syncCurrentTab(store: MenuBarWorkbenchStore) {
        guard !isSyncing else { return }
        recordActivity()
        isSyncing = true
        Task { @MainActor in
            await store.syncCurrentTab()
            isSyncing = false
        }
    }

    private func enterTheatre() {
        showTheatre = true
        recordActivity()
    }

    private func quitApp() {
        #if os(macOS)
        NSApp.terminate(nil)
        #endif
    }

    // MARK: - Session / idle

    private func startSession() {
        guard isLoggedIn, !isPrivacyShielded, let store else { return }
        recordActivity()
        Task { await store.loadInitial() }
        installActivityMonitor()
        startIdleTask()
    }

    private func endSession() {
        stopIdleTask()
        removeActivityMonitor()
        showTheatre = false
    }

    private func recordActivity() {
        lastActivity = Date()
    }

    private func installActivityMonitor() {
        #if os(macOS)
        guard activityMonitor == nil else { return }
        activityMonitor = NSEvent.addLocalMonitorForEvents(matching: [.mouseMoved, .leftMouseDown, .keyDown, .scrollWheel, .rightMouseDown]) { event in
            Task { @MainActor in
                lastActivity = Date()
            }
            return event
        }
        #endif
    }

    private func removeActivityMonitor() {
        #if os(macOS)
        if let monitor = activityMonitor {
            NSEvent.removeMonitor(monitor)
            activityMonitor = nil
        }
        #endif
    }

    private func startIdleTask() {
        guard idleTask == nil else { return }
        idleTask = Task { @MainActor in
            while !Task.isCancelled {
                try? await Task.sleep(for: .seconds(1))
                guard !Task.isCancelled, isLoggedIn, !isPrivacyShielded, !showTheatre else { continue }
                let idle = Date().timeIntervalSince(lastActivity)
                let hasTextFocus: Bool
                #if os(macOS)
                hasTextFocus = NSApp.keyWindow?.firstResponder is NSTextView
                #else
                hasTextFocus = false
                #endif
                if MenuBarIdlePolicy.shouldEnterTheatre(
                    enabled: preferences.idleTheatreEnabled,
                    isTheatreVisible: showTheatre,
                    isLoggedIn: isLoggedIn,
                    hasTextInputFocus: hasTextFocus,
                    idleSeconds: idle,
                    timeoutSeconds: preferences.idleTimeoutSeconds
                ) {
                    showTheatre = true
                }
            }
        }
    }

    private func stopIdleTask() {
        idleTask?.cancel()
        idleTask = nil
    }
}
