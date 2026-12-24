import SwiftUI
import FachuanKit
#if os(macOS)
import AppKit
#endif

/// macOS 菜单栏工作台根视图：688×528 双栏弹窗、52pt 顶栏、三页签、空闲休憩剧场。
/// `FachuanKitUI` 不依赖 AppModel/SettingsStore：状态由 `MenuBarWorkbenchStore` 提供，
/// 偏好、主窗/设置/Web 跳转与退出动作都由 App 壳以闭包注入。
/// 视觉数值对齐 docs/analysis/apple-menubar-redesign-2026-12-24/assets/prototype-v10.html。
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

    private let panelWidth: CGFloat = 688
    private let panelHeight: CGFloat = 528
    private let panelRadius: CGFloat = 16

    public var body: some View {
        ZStack {
            backgroundLayer
            if isPrivacyShielded {
                privacyLockLayer
            } else if !isLoggedIn || store == nil {
                loggedOutLayer
            } else if let store {
                ZStack {
                    workLayer(store: store)
                        .opacity(showTheatre || previewItem != nil ? 0 : 1)
                        .scaleEffect(showTheatre ? 0.975 : 1)
                        .allowsHitTesting(!showTheatre && previewItem == nil)
                        .accessibilityHidden(showTheatre || previewItem != nil)
                    if !showTheatre, previewItem == nil {
                        linkLayer(selectedTab: store.selectedTab)
                    }
                    if showTheatre, previewItem == nil {
                        MenuBarHyruleTheatreView(
                            theme: theme,
                            preferences: $preferences,
                            isActive: showTheatre && !isPrivacyShielded,
                            pendingCount: store.counts.total,
                            onExit: { showTheatre = false }
                        )
                        .transition(.opacity)
                    }
                    // 预览层：占满 688×528 面板全幅（不用 .sheet —— 弹窗比弹窗面板还大会溢出成浮窗）。
                    if let item = previewItem {
                        MenuBarFilePreviewSheet(file: item.file) {
                            previewItem = nil
                        }
                        .transition(.opacity)
                    }
                }
            }
        }
        .frame(width: panelWidth, height: panelHeight)
        .clipShape(RoundedRectangle(cornerRadius: panelRadius, style: .continuous))
        .overlay(frameOverlay)
        .background(FachuanColor.background)
        .onAppear { startSession() }
        .onDisappear { endSession() }
        .task(id: store?.lastInfo) {
            guard let info = store?.lastInfo, !info.isEmpty else { return }
            try? await Task.sleep(for: .seconds(2.4))
            guard !Task.isCancelled else { return }
            if store?.lastInfo == info { store?.clearInfo() }
        }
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
                    .frame(width: panelWidth, height: panelHeight)
                    .clipped()
                // 原型 `.popover-wash`：顶 62% → 48% 处 22% → 底 4%（暗色同形）。
                if colorScheme == .dark {
                    LinearGradient(
                        stops: [
                            .init(color: Color(hex: 0x0C131B, opacity: 0.56), location: 0),
                            .init(color: Color(hex: 0x0C131B, opacity: 0.24), location: 0.50),
                            .init(color: Color(hex: 0x0A1118, opacity: 0.06), location: 1),
                        ],
                        startPoint: .top,
                        endPoint: .bottom
                    )
                } else {
                    LinearGradient(
                        stops: [
                            .init(color: Color(hex: 0xF4FAFF, opacity: 0.62), location: 0),
                            .init(color: Color(hex: 0xF4FAFF, opacity: 0.22), location: 0.48),
                            .init(color: Color(hex: 0xE8F3FC, opacity: 0.04), location: 1),
                        ],
                        startPoint: .top,
                        endPoint: .bottom
                    )
                }
            }
        }
    }

    @ViewBuilder private var frameOverlay: some View {
        let shape = RoundedRectangle(cornerRadius: panelRadius, style: .continuous)
        if colorSchemeContrast == .increased {
            shape.strokeBorder(FachuanColor.borderStrong, lineWidth: 1.5)
        } else {
            shape.strokeBorder(theme.goldBorder(for: colorScheme), lineWidth: 1)
        }
        if !reduceTransparency {
            MenuBarZonaiCorners(color: theme.goldBorder(for: colorScheme), lineWidth: 1.1, inset: 5, size: 18)
                .clipShape(shape)
        }
    }

    /// 原型 `.link-inside`：法院短信页站在左下角（132pt，bottom 46）；其它页签缩到 112pt、淡到 24%。
    @ViewBuilder private func linkLayer(selectedTab: MenuBarTab) -> some View {
        if !reduceTransparency {
            let isSms = selectedTab == .courtSms
            Image(MenuBarTheme.linkAssetName, bundle: .module)
                .resizable()
                .scaledToFit()
                .frame(width: isSms ? 132 : 112)
                .opacity(isSms ? 1 : 0.24)
                .padding(.leading, isSms ? 6 : 4)
                .padding(.bottom, isSms ? 46 : 8)
                .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .bottomLeading)
                .allowsHitTesting(false)
                .accessibilityHidden(true)
                .animation(
                    FachuanMotion.animation(.easeInOut(duration: 0.45), reduceMotion: reduceMotion),
                    value: selectedTab
                )
        }
    }

    @ViewBuilder private var privacyLockLayer: some View {
        VStack(spacing: FachuanSpacing.md) {
            Image(systemName: "lock.fill")
                .font(.system(size: 26, weight: .semibold))
                .foregroundStyle(theme.fgMuted(for: colorScheme))
                .accessibilityHidden(true)
            Text("法穿已锁定")
                .font(.system(size: 18, weight: .semibold))
                .foregroundStyle(theme.fg(for: colorScheme))
            Text("解锁后重新查看工作台内容。")
                .font(.system(size: 12))
                .foregroundStyle(theme.fgMuted(for: colorScheme))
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
                .foregroundStyle(theme.fg(for: colorScheme))
            Text("请先打开主窗口登录法穿，菜单栏工作台会随登录自动同步。")
                .font(.system(size: 12))
                .foregroundStyle(theme.fgMuted(for: colorScheme))
                .multilineTextAlignment(.center)
                .frame(maxWidth: 360)
            Button("打开主窗口登录", action: actions.openMainWindow)
                .buttonStyle(MenuBarPrimaryButtonStyle(theme: theme))
        }
        .padding(24)
        .menuBarCard(theme: theme, cornerRadius: 12, strong: true)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    private func workLayer(store: MenuBarWorkbenchStore) -> some View {
        VStack(spacing: 0) {
            header(store: store)
                .frame(height: 52)
            Rectangle()
                .fill(theme.hairline(for: colorScheme))
                .frame(height: 1)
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
        .frame(width: panelWidth, height: panelHeight)
        .simultaneousGesture(TapGesture().onEnded { recordActivity() })
    }

    // MARK: - Header (52pt, 原型 `.pop-head`：左品牌 / 中三页签 / 右三图标)

    private func header(store: MenuBarWorkbenchStore) -> some View {
        ZStack {
            HStack(spacing: 0) {
                brandButton
                Spacer(minLength: 0)
                headActions(store: store)
            }
            MenuBarSegmentedPicker(
                options: [
                    (MenuBarTab.courtSms, MenuBarTab.courtSms.title, store.courtSmsManualCount),
                    (MenuBarTab.inbox, MenuBarTab.inbox.title, store.inboxCounts.unread),
                    (MenuBarTab.finance, MenuBarTab.finance.title, store.financePendingCount),
                ],
                selection: store.selectedTab,
                theme: theme,
                style: .nav,
                onSelect: { tab in
                    recordActivity()
                    Task { await store.selectTab(tab) }
                }
            )
            .fixedSize()
        }
        .padding(.horizontal, 16)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background {
            if reduceTransparency {
                FachuanColor.background
            } else {
                ZStack {
                    Rectangle().fill(.ultraThinMaterial)
                    Rectangle().fill(theme.headFill(for: colorScheme))
                }
            }
        }
    }

    private var brandButton: some View {
        Button(action: actions.openMainWindow) {
            HStack(spacing: 8) {
                ZStack {
                    RoundedRectangle(cornerRadius: 9, style: .continuous)
                        .fill(
                            LinearGradient(
                                colors: colorScheme == .dark
                                    ? [Color(hex: 0x212E3A), Color(hex: 0x151E28)]
                                    : [Color(hex: 0xFFFDF8), Color(hex: 0xF3ECE0)],
                                startPoint: .topLeading,
                                endPoint: .bottomTrailing
                            )
                        )
                        .frame(width: 28, height: 28)
                    Image("FachuanMark", bundle: .module)
                        .resizable()
                        .scaledToFit()
                        .frame(width: 20, height: 20)
                }
                .overlay(
                    RoundedRectangle(cornerRadius: 9, style: .continuous)
                        .strokeBorder(
                            colorScheme == .dark
                                ? Color(hex: 0xCDAE72).opacity(0.52)
                                : Color(hex: 0xBA985C).opacity(0.55),
                            lineWidth: 1
                        )
                )
                .shadow(color: Color.black.opacity(colorScheme == .dark ? 0.35 : 0.10), radius: colorScheme == .dark ? 4 : 3, x: 0, y: 2)

                Text("法穿")
                    .font(.system(size: 14, weight: .bold))
                    .foregroundStyle(theme.fg(for: colorScheme))
            }
            .padding(.leading, 2)
            .padding(.trailing, 8)
            .padding(.vertical, 2)
            .contentShape(RoundedRectangle(cornerRadius: 9, style: .continuous))
        }
        .buttonStyle(.plain)
        .help("打开法穿主窗口")
        .accessibilityLabel("法穿，打开主窗口")
    }

    private func headActions(store: MenuBarWorkbenchStore) -> some View {
        HStack(spacing: 2) {
            MenuBarHeaderIconButton(
                symbol: "sparkles",
                label: "进入海拉鲁休憩剧场",
                help: "隐藏功能进入休憩剧场（空闲 \(MenuBarIdlePolicy.clampedTimeout(preferences.idleTimeoutSeconds)) 秒自动进入）",
                theme: theme,
                action: { enterTheatre() }
            )
            MenuBarHeaderIconButton(
                symbol: "arrow.clockwise",
                label: "同步当前页签",
                help: "同步当前页签",
                theme: theme,
                action: { syncCurrentTab(store: store) }
            )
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
                    .foregroundStyle(theme.fgMuted(for: colorScheme))
                    .frame(width: 28, height: 28)
                    .contentShape(RoundedRectangle(cornerRadius: 7, style: .continuous))
            }
            .menuStyle(.borderlessButton)
            .menuIndicator(.hidden)
            .frame(width: 28, height: 28)
            .accessibilityLabel("更多")
        }
    }

    // MARK: - Feedback strip

    @ViewBuilder private func feedbackStrip(store: MenuBarWorkbenchStore) -> some View {
        if let error = store.lastError, !error.isEmpty {
            MenuBarErrorBanner(message: error, onDismiss: { store.clearFeedback() })
                .padding(.horizontal, 12)
                .padding(.bottom, 8)
        } else if let info = store.lastInfo, !info.isEmpty {
            // 原型 `.toast`：底部悬浮胶囊，不占布局高度（出现/消失不会顶动列表）。
            Text(info)
                .font(.system(size: 12, weight: .medium))
                .foregroundStyle(Color(hex: 0xF4F7F5))
                .lineLimit(1)
                .padding(.horizontal, 15)
                .padding(.vertical, 8)
                .background(Color(hex: 0x101A24).opacity(0.94), in: Capsule())
                .overlay(Capsule().strokeBorder(theme.goldBorder(for: colorScheme), lineWidth: 1))
                .shadow(color: Color.black.opacity(0.28), radius: 15, x: 0, y: 10)
                .padding(.bottom, 18)
                .transition(.opacity)
                .allowsHitTesting(false)
                .accessibilityElement(children: .combine)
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

/// 原型 `.icon-btn`：28×28、无底托、悬停才浮 surface 底色。
private struct MenuBarHeaderIconButton: View {
    let symbol: String
    let label: String
    let help: String
    let theme: MenuBarTheme
    let action: () -> Void

    @Environment(\.colorScheme) private var colorScheme
    @State private var hovering = false

    var body: some View {
        Button(action: action) {
            Image(systemName: symbol)
                .font(.system(size: 13, weight: .semibold))
                .foregroundStyle(hovering ? theme.fg(for: colorScheme) : theme.fgMuted(for: colorScheme))
                .frame(width: 28, height: 28)
                .background(
                    hovering ? theme.surfaceFill(for: colorScheme) : Color.clear,
                    in: RoundedRectangle(cornerRadius: 7, style: .continuous)
                )
                .contentShape(RoundedRectangle(cornerRadius: 7, style: .continuous))
        }
        .buttonStyle(.plain)
        .onHover { hovering = $0 }
        .help(help)
        .accessibilityLabel(label)
    }
}
