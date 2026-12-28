import SwiftUI
import FachuanKit
#if os(macOS)
import AppKit
#endif
/// 面板主层选择（纯值状态机，可单测）：剧场打开时不再渲染 `workLayer`（不靠 `.opacity(0)` 隐藏），
/// 预览打开时优先预览（保留 `workLayer` 只为关闭预览后不丢页签内 `@State`）。
enum MenuBarPanelLayer: Equatable {
    case work
    case preview
    case theatre
}
struct MenuBarLayerState: Equatable {
    var showTheatre: Bool = false
    var hasPreview: Bool = false

    var layer: MenuBarPanelLayer {
        if showTheatre, !hasPreview { return .theatre }
        return hasPreview ? .preview : .work
    }
}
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
    /// 最近交互时间 + 单次空闲计时全放在非观察引用盒里：鼠标/按键/滚轮只写盒内时间，
    /// 不触发 `MenuBarRootView` 整树重算，也不再每秒轮询（见 `MenuBarIdleController`）。
    @State private var idleController = MenuBarIdleController()
    @State private var activityMonitor: Any?
    /// 面板窗口是否真的在屏可见：`MenuBarExtra(.window)` 关闭时不一定触发 `onDisappear`，
    /// 由 `MenuBarPanelVisibilityObserver` 监听窗口 occlusion/close 兜底暂停与恢复轮询。
    @State private var isPanelPresented = true
    @State private var hasStartedSession = false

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
                if MenuBarLayerState(showTheatre: showTheatre, hasPreview: previewItem != nil).layer == .theatre {
                    // 剧场独占分支：`workLayer` 直接不在视图树里，30fps 时间线不会带动整张工作台重算；
                    // `TimelineView` 也只在剧场打开期间存在。
                    MenuBarHyruleTheatreView(
                        theme: theme,
                        preferences: $preferences,
                        isActive: showTheatre && !isPrivacyShielded,
                        pendingCount: store.counts.total,
                        onExit: { exitTheatre() }
                    )
                    .transition(.opacity)
                } else {
                    ZStack {
                        // 预览打开时继续保留 `workLayer`（只隐藏不求值外的副作用）：关闭预览不丢页签内 @State；
                        // 剧场打开时该分支不在树里，不再以 `.opacity(0)` 参与每帧 body 求值。
                        workLayer(store: store)
                            .opacity(previewItem != nil ? 0 : 1)
                            .allowsHitTesting(previewItem == nil)
                            .accessibilityHidden(previewItem != nil)
                        if previewItem == nil {
                            linkLayer(selectedTab: store.selectedTab)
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
        }
        .frame(width: panelWidth, height: panelHeight)
        .clipShape(RoundedRectangle(cornerRadius: panelRadius, style: .continuous))
        .overlay(frameOverlay)
        .background(FachuanColor.background)
        .fachuanMenuBarKeyboardTriage(store: store, isLoggedIn: isLoggedIn,
            isPrivacyShielded: isPrivacyShielded || showTheatre || previewItem != nil,
            onActivity: { recordActivity() })
        #if os(macOS)
        .background(
            MenuBarPanelVisibilityObserver { presented in
                isPanelPresented = presented
            }
        )
        #endif
        .onAppear { startSession() }
        .onDisappear { endSession() }
        .onChange(of: isPanelPresented) { _, presented in
            if presented {
                startSession()
            } else {
                endSession()
            }
        }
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
                // 隐私遮罩生效期间停掉周期静默刷新与后台轮询，解锁后 resumeAfterVisible 会重启。
                store?.pauseForHidden()
            } else {
                installActivityMonitor()
                startIdleTask()
                if let store {
                    if isPanelPresented { store.resumeAfterVisible() }
                    Task { await store.loadInitial() }
                }
            }
        }
        .onChange(of: isLoggedIn) { _, loggedIn in
            if !loggedIn {
                showTheatre = false
                stopIdleTask()
            } else {
                installActivityMonitor()
                startIdleTask()
                if let store {
                    if isPanelPresented { store.resumeAfterVisible() }
                    Task { await store.loadInitial() }
                }
            }
        }
        .onChange(of: preferences.idleTheatreEnabled) { _, enabled in
            if enabled {
                startIdleTask()
            } else {
                stopIdleTask()
            }
        }
        .onChange(of: preferences.idleTimeoutSeconds) { _, _ in
            startIdleTask()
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
                .menuBarFont(26, weight: .semibold)
                .foregroundStyle(theme.fgMuted(for: colorScheme))
                .accessibilityHidden(true)
            Text("法穿已锁定")
                .menuBarFont(18, weight: .semibold)
                .foregroundStyle(theme.fg(for: colorScheme))
            Text("解锁后重新查看工作台内容。")
                .menuBarFont(12)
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
                .menuBarFont(18, weight: .semibold)
                .foregroundStyle(theme.fg(for: colorScheme))
            Text("请先打开主窗口登录法穿，菜单栏工作台会随登录自动同步。")
                .menuBarFont(12)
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
                    .menuBarFont(14, weight: .bold)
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
                    .menuBarFont(14, weight: .semibold)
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
            MenuBarErrorBanner(
                message: error,
                onDismiss: { store.clearError() },
                onRetry: { retryLastFailure(store: store) }
            )
            .padding(.horizontal, 12)
            .padding(.bottom, 8)
        } else if let info = store.lastInfo, !info.isEmpty {
            // 原型 `.toast`：底部悬浮胶囊，不占布局高度（出现/消失不会顶动列表）。
            Text(info)
                .menuBarFont(12, weight: .medium)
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

    /// 错误反馈条「重试」（AUDIT P2-7）：重放最近失败动作（无专属动作时重拉当前页签）。
    private func retryLastFailure(store: MenuBarWorkbenchStore) {
        recordActivity()
        Task { @MainActor in
            _ = await store.retryLastFailure()
        }
    }

    private func enterTheatre() {
        recordActivity()
        stopIdleTask()
        showTheatre = true
    }

    private func exitTheatre() {
        showTheatre = false
        recordActivity()
        startIdleTask()
    }

    private func quitApp() {
        #if os(macOS)
        NSApp.terminate(nil)
        #endif
    }

    // MARK: - Session / idle

    private func startSession() {
        guard isLoggedIn, !isPrivacyShielded, let store, !hasStartedSession else { return }
        hasStartedSession = true
        recordActivity()
        // 面板可见期间每 45s 静默刷新（计数 + 当前页签）：resumeAfterVisible 启动，
        // pauseForHidden 取消（隐藏/隐私遮罩），重新展开再续跑。
        store.resumeAfterVisible()
        Task { await store.loadInitial() }
        installActivityMonitor()
        startIdleTask()
    }

    private func endSession() {
        hasStartedSession = false
        stopIdleTask()
        removeActivityMonitor()
        showTheatre = false
        // 面板收起后停掉 store 内的 1.5s/2s 轮询与 45s 周期静默刷新（此前关闭菜单栏后仍最多继续打 6–10 分钟接口）。
        store?.pauseForHidden()
    }

    /// 只写非观察引用盒：不触发任何 SwiftUI 更新。
    private func recordActivity() {
        idleController.recordActivity()
    }

    private func installActivityMonitor() {
        #if os(macOS)
        guard activityMonitor == nil else { return }
        // 只监听真实操作（点击/按键/滚轮），不监听 `.mouseMoved`（hover 不算活跃，也避免 60Hz 事件风暴）。
        // 监听回调同步写锁保护的盒内时间，不再为每个事件创建 `Task { @MainActor }`。
        let controller = idleController
        activityMonitor = NSEvent.addLocalMonitorForEvents(
            matching: [.leftMouseDown, .rightMouseDown, .otherMouseDown, .keyDown, .scrollWheel]
        ) { event in
            controller.recordActivity()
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

    /// 单次计时（`MenuBarIdleController`）：睡到「最近活动 + 超时」才检查一次，不再 1 秒无限轮询。
    /// 输入框仍有焦点时仅 1 秒后复查；条件不满足（关闭/登出/遮罩/已在剧场）立刻停表。
    private func startIdleTask() {
        guard isLoggedIn, !isPrivacyShielded, !showTheatre, preferences.idleTheatreEnabled else {
            stopIdleTask()
            return
        }
        let controller = idleController
        controller.arm(timeoutSeconds: preferences.idleTimeoutSeconds) { [weak controller] in
            let hasTextFocus: Bool
            #if os(macOS)
            hasTextFocus = NSApp.keyWindow?.firstResponder is NSTextView
            #else
            hasTextFocus = false
            #endif
            let idle = Date().timeIntervalSince(controller?.lastActivity ?? Date())
            if MenuBarIdlePolicy.shouldEnterTheatre(
                enabled: preferences.idleTheatreEnabled,
                isTheatreVisible: showTheatre,
                isLoggedIn: isLoggedIn,
                hasTextInputFocus: hasTextFocus,
                idleSeconds: idle,
                timeoutSeconds: preferences.idleTimeoutSeconds
            ) {
                showTheatre = true
                return false
            }
            guard preferences.idleTheatreEnabled, isLoggedIn, !isPrivacyShielded, !showTheatre else {
                return false
            }
            return hasTextFocus
        }
    }

    private func stopIdleTask() {
        idleController.stop()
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
                .menuBarFont(13, weight: .semibold)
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

#if os(macOS)
/// 监听承载菜单栏工作台内容的 `NSWindow` 是否在屏可见：
/// `MenuBarExtra(.window)` 关闭时窗口多为 `orderOut`（内容视图可能不触发 `onDisappear`），
/// 这里用 occlusion / key / close 通知兜底，首次真正显示前不报 false。
@MainActor
struct MenuBarPanelVisibilityObserver: NSViewRepresentable {
    let onChange: @MainActor (Bool) -> Void

    func makeNSView(context: Context) -> MenuBarPanelVisibilityView {
        let view = MenuBarPanelVisibilityView()
        view.onChange = onChange
        return view
    }

    func updateNSView(_ nsView: MenuBarPanelVisibilityView, context: Context) {
        nsView.onChange = onChange
    }

    static func dismantleNSView(_ nsView: MenuBarPanelVisibilityView, coordinator: ()) {
        nsView.detach()
    }

    @MainActor
    final class MenuBarPanelVisibilityView: NSView {
        var onChange: (@MainActor (Bool) -> Void)?
        private var hasSeenPresented = false
        private var lastReported: Bool?
        private var isObserving = false

        override func viewDidMoveToWindow() {
            super.viewDidMoveToWindow()
            detach()
            guard let window else { return }
            let center = NotificationCenter.default
            center.addObserver(
                self,
                selector: #selector(handleWindowChange(_:)),
                name: NSWindow.didChangeOcclusionStateNotification,
                object: window
            )
            center.addObserver(
                self,
                selector: #selector(handleWindowChange(_:)),
                name: NSWindow.didBecomeKeyNotification,
                object: window
            )
            center.addObserver(
                self,
                selector: #selector(handleWindowChange(_:)),
                name: NSWindow.didResignKeyNotification,
                object: window
            )
            center.addObserver(
                self,
                selector: #selector(handleWindowChange(_:)),
                name: NSWindow.willCloseNotification,
                object: window
            )
            isObserving = true
            // 内容视图上到已显示的菜单栏窗口时，记下「见过显示态」并上报一次；
            // 首次显示前窗口可能还没 orderFront，短延迟后补核一次避免漏报。
            Task { @MainActor [weak self] in
                self?.primeVisibility()
                try? await Task.sleep(for: .milliseconds(150))
                guard !Task.isCancelled else { return }
                self?.primeVisibility()
            }
        }

        private func primeVisibility() {
            guard let window, window.isVisible, window.occlusionState.contains(.visible) else { return }
            hasSeenPresented = true
            report()
        }

        override func viewWillMove(toWindow newWindow: NSWindow?) {
            if newWindow == nil { detach() }
            super.viewWillMove(toWindow: newWindow)
        }

        func detach() {
            if isObserving {
                NotificationCenter.default.removeObserver(self)
                isObserving = false
            }
            lastReported = nil
        }

        @objc private func handleWindowChange(_ note: Notification) {
            report()
            // `didResignKey` 后 MenuBarExtra 可能稍后才 orderOut；延迟再核一次窗口可见性。
            Task { @MainActor [weak self] in
                try? await Task.sleep(for: .milliseconds(80))
                guard !Task.isCancelled else { return }
                self?.report()
            }
        }

        private func report() {
            guard let window else { return }
            let presented = window.isVisible && window.occlusionState.contains(.visible)
            if presented {
                hasSeenPresented = true
            } else if !hasSeenPresented {
                // 视图刚挂到尚未 orderFront 的窗口：不要把「首次打开前」误判为隐藏。
                return
            }
            guard lastReported != presented else { return }
            lastReported = presented
            onChange?(presented)
        }
    }
}
#endif
