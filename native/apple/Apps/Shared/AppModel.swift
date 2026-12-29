import CoreSpotlight
import Foundation
import Observation
import WebKit
import FachuanKit
import FachuanKitUI
#if os(macOS)
import AppKit
#endif

protocol AppAuthentication: TokenStore {
    func setTokenChangeHandler(_ handler: (@Sendable (TokenPair?) -> Void)?) async
    func login(username: String, password: String) async throws -> LawyerUser
    func register(username: String, password: String, realName: String?, phone: String?) async throws -> RegisterResponse
    func restoreSession() async -> LawyerUser?
    func restoreSessionOutcome() async -> AuthRestoreOutcome
    func loadCachedUser() async -> LawyerUser?
    func saveCachedUser(_ user: LawyerUser) async
    func storedTokens() async -> TokenPair?
    func logout() async
}

extension AppAuthentication {
    /// 旧测试替身默认按「有 token 即已确认身份 / 无 token 未登录」映射三态。
    func restoreSessionOutcome() async -> AuthRestoreOutcome {
        if let user = await restoreSession() { return .authenticated(user) }
        if let cached = await loadCachedUser() { return .offline(cachedUser: cached) }
        return .unauthenticated
    }
    func loadCachedUser() async -> LawyerUser? { nil }
    func saveCachedUser(_ user: LawyerUser) async {}
    func storedTokens() async -> TokenPair? {
        let access = await accessToken()
        let refresh = await refreshToken()
        guard let access, !access.isEmpty, let refresh, !refresh.isEmpty else { return nil }
        return TokenPair(access: access, refresh: refresh)
    }
}

extension AuthManager: AppAuthentication {}

/// 旧 Store 已发起的请求（包括 SSE 的 401 重放）不能借用新登录的凭据。
/// 不持有 token 副本，也不另开刷新通道。
@MainActor
final class LoginCredentials: RequestCredentials {
    private let auth: any AppAuthentication
    private var valid = true

    init(_ auth: any AppAuthentication) { self.auth = auth }
    func invalidate() { valid = false }

    func accessToken() async throws -> String? {
        guard valid, !Task.isCancelled else { throw CancellationError() }
        let token = await auth.accessToken()
        guard valid, !Task.isCancelled else { throw CancellationError() }
        guard let token, !token.isEmpty else { throw FachuanAPIError.unauthorized }
        return token
    }

    func refreshTokens() async throws -> TokenPair {
        guard valid, !Task.isCancelled else { throw CancellationError() }
        let pair = try await auth.refreshTokens()
        guard valid, !Task.isCancelled else { throw CancellationError() }
        return pair
    }
}

/// 系统通知 observer 的可移除句柄仓（MAC-R1-009 / QUALITY §2.3）：
/// AppModel 构造时注册的 9 个 `DistributedNotificationCenter` + `NSWorkspace.notificationCenter`
/// observer 全部由它持有；`removeAll()` 在 `AppModel.deinit` 里统一 `removeObserver`，
/// 防止测试进程每构造一次 model 就多留 9 个闭包（生产上 AppModel 是根级长寿命单例）。
/// `@unchecked Sendable`：内部 `NSLock` 保护 `removals`；`removeObserver` 闭包只捕获
/// NotificationCenter 与 token，均在主线程/对象销毁时同步执行。
final class AppSystemObserverBag: @unchecked Sendable {
    private let lock = NSLock()
    private var removals: [() -> Void] = []

    private static let liveLock = NSLock()
    nonisolated(unsafe) private static var liveObservations = 0

    /// 当前进程仍登记在所有 bag 上的系统通知观察数（仅供单测断言不泄漏）。
    static var liveCount: Int { liveLock.withLock { liveObservations } }
    var count: Int { lock.withLock { removals.count } }

    func observe(_ center: NotificationCenter,
                 name: Notification.Name,
                 object: Any? = nil,
                 queue: OperationQueue? = .main,
                 handler: @escaping @Sendable (Notification) -> Void) {
        let token = center.addObserver(forName: name, object: object, queue: queue, using: handler)
        lock.withLock {
            removals.append { [center] in center.removeObserver(token) }
        }
        Self.liveLock.withLock { Self.liveObservations += 1 }
    }

    func removeAll() {
        let actions = lock.withLock { () -> [() -> Void] in
            let current = removals
            removals.removeAll()
            return current
        }
        guard !actions.isEmpty else { return }
        for remove in actions { remove() }
        Self.liveLock.withLock { Self.liveObservations = max(0, Self.liveObservations - actions.count) }
    }

    deinit { removeAll() }
}

/// 主窗与 macOS 菜单栏工作台共用的隐私遮罩纯判定（AUDIT P1-8）：任一条成立即遮罩，
/// 两侧必须同源，防止「主窗遮了菜单栏没遮」。
struct PrivacyShieldDecision: Equatable {
    let deviceLocked: Bool
    let biometricLocked: Bool
    let lockOnInactive: Bool
    let appInactive: Bool

    var isShielded: Bool {
        deviceLocked || biometricLocked || (lockOnInactive && appInactive)
    }
}

/// App 活跃/非活跃 observer 的轻量持有盒（与 `AppSystemObserverBag` 分开，不参与 9 个系统通知计数）。
final class AppActivityObserverBag: @unchecked Sendable {
    private let lock = NSLock()
    private var tokens: [NSObjectProtocol] = []

    func add(_ token: NSObjectProtocol) {
        lock.withLock { tokens.append(token) }
    }

    func removeAll() {
        let current = lock.withLock { () -> [NSObjectProtocol] in
            let all = tokens
            tokens.removeAll()
            return all
        }
        for token in current { NotificationCenter.default.removeObserver(token) }
    }

    deinit { removeAll() }
}

/// NOW-3 防睡眠断言出口（可注入替身，单测断言 begin/end 次数）。
protocol SleepActivityControlling: AnyObject, Sendable {
    func begin()
    func end()
}

/// NOW-3 睡眠断言令牌盒：macOS 走 `ProcessInfo.beginActivity(.idleSystemSleepDisabled)`（只防空闲睡眠，
/// 不阻止合盖/手动睡眠/退出）；iOS 无该 API（`ActivityOptions.idleSystemSleepDisabled` 仅 macOS）→ no-op。
final class SleepActivityTokenBox: SleepActivityControlling, @unchecked Sendable {
    #if os(macOS)
    private var token: NSObjectProtocol?

    func begin() {
        guard token == nil else { return }
        token = ProcessInfo.processInfo.beginActivity(
            options: [.idleSystemSleepDisabled],
            reason: "法穿正在生成或上传内容"
        )
    }

    func end() {
        guard let token else { return }
        self.token = nil
        ProcessInfo.processInfo.endActivity(token)
    }
    #else
    func begin() {}
    func end() {}
    #endif
}

/// 应用级模型：Bot 和 Web 共用 AuthManager。每次身份交接都先收回旧代次的读写权。
@MainActor
@Observable
final class AppModel {
    let settings: SettingsStore
    let biometricLock: BiometricLockController
    let cacheStore: any CopilotCacheStore
    let spotlightIndexer = SpotlightIndexer()
    // 一次运行使用固定的服务对，避免修改设置时把凭证发到另一台服务器。
    /// 启动配置合法时的 API 地址；nil = 启动配置非法（fail-closed，不构造认证/网络依赖）。
    let apiURL: URL?
    /// 启动配置非法时暴露给界面显式报错；合法时为 nil。
    let startupConfigurationIssue: DeploymentURLIssue?
    /// 启动配置合法且通过 `DeploymentURLValidator` 的 Web 地址；非法时仅为类型占位（默认值），
    /// 绝不可直接用于渲染 WebTabView —— 必须经 `webTabConfiguration` 双闸判断。
    let webURL: URL
    /// Web 地址配置非法时的原因（AUDIT P1-7 fail-closed）：非 nil 时 Web 标签页不渲染 WebView，
    /// 避免向任意 origin 注入 JWT。Bot 标签页不受影响。
    let webURLIssue: DeploymentURLIssue?
    let session: URLSession
    /// 当前 Web 会话的 nonPersistent 数据存储：账号交接时整体轮换，旧 store 随旧 WebView 一起丢弃。
    private(set) var webDataStore = WKWebsiteDataStore.nonPersistent()
    /// 数据存储代次：WebTabView 用它做 `.id`，store 轮换时强制重建 WKWebView（`updateNSView` 不会因 store 变化重建）。
    private(set) var webDataStoreGeneration = 0
    var needsAccessVerification = false
    let authManager: (any AppAuthentication)?
    private let makeDraftStorage: () -> any DraftStorage
    /// 当前登录代次持有的草稿存储实例（屏锁驱逐内存密钥用；不进持久化）。
    var activeDraftStorage: (any DraftStorage)?
    var credentials: LoginCredentials?
    var loginEpoch = UUID()
    private var bootstrap: Task<Void, Never>?
    var webLogin: Task<Void, Never>?
    var signingOut: Task<Void, Never>?
    var notificationIDs: [String] = []
    var restoreStarted = false
    /// 冷启动因传输/超时/服务端不可达进入离线只读壳时为 true（不把离线误报为登录失效）。
    private(set) var isOfflineReadOnly = false
    /// 离线只读壳的非阻断提示；登录/恢复在线后清零。
    private(set) var offlineRestoreNotice: String?
    /// 在线恢复重试（登录页或离线壳点「重新核对」/网络恢复自动触发）；同一时刻只跑一个。
    @ObservationIgnored var offlineRestoreTask: Task<Void, Never>?
    /// 离线恢复任务代次：取消/重建后旧任务的结束清理不得清掉新任务的引用。
    @ObservationIgnored var offlineRestoreGeneration = 0
    /// 离线壳等待网络恢复的轮询间隔（单测可缩短；生产 500ms 足够及时且开销可忽略）。
    @ObservationIgnored var offlineRecoveryPollInterval: Duration = .milliseconds(500)
    @ObservationIgnored var offlineRecoveryMaxPollInterval: Duration = .seconds(30)
    let notificationSink: any AppNotificationSink
    /// NOW-2：三类通知（回答完成 / 审批到达 / 提问到达）统一去重键（先进先出，有上限）。
    @ObservationIgnored var noticeDedup = NoticeDeduplicator(capacity: 512)
    /// NOW-3：每个已装配 Store 的活跃 run 数（主窗 + 独立办案窗口），总和 > 0 时持有防睡眠断言。
    @ObservationIgnored var activeRunsByStore: [ObjectIdentifier: Int] = [:]
    /// NOW-3：防睡眠断言状态机（macOS 调 `ProcessInfo.beginActivity`；iOS 仅计数不触系统）。
    @ObservationIgnored let powerAssertion: PowerAssertionState
    /// NOW-3：实际系统断言出口（默认 `SleepActivityTokenBox`；单测可注入 fake）。
    @ObservationIgnored let sleepActivity: any SleepActivityControlling
    private(set) var monitorAccountID: String?
    var pendingRoute: (accountID: String, sessionId: String)?
    /// 窗口可见性/焦点登记：仅写入 `TaskMonitor` 的内部缓存，不参与 SwiftUI 观察。
    @ObservationIgnored var monitorPresence: [UUID: TaskPresence] = [:]

    /// 外部唤起（深链 / file:// 附件）在未登录或尚未就绪时的待处理队列；仅显式登出时清空。
    enum PendingOpenEvent {
        case destination(FachuanDeepLink.Destination)
        case attachments([OutgoingAttachment])
    }
    var pendingOpenEvents: [PendingOpenEvent] = []
    /// Dock 拖入 / 「打开方式」被拒附件的原因；AppRootView 展示后用 alert 清空。
    var attachmentRejectionNotice: String?

    final class WeakStoreBox {
        weak var value: CopilotStore?
        init(_ value: CopilotStore) { self.value = value }
    }

    private(set) var user: LawyerUser?
    private(set) var store: CopilotStore?
    /// 辅助窗口 Store 的弱引用缓存：纯内部状态，必须 `@ObservationIgnored`。
    /// `isOwnedStore(_:)` 会被 `BotTabView.resolvedStore` 在 SwiftUI body 求值期调用；
    /// 若该数组仍被 Observation 跟踪，body 内读写（哪怕只是 `removeAll` 空清理）会经
    /// `_modify` → `ObservationRegistrar.willSet` 触发观察失效 → 重建 → 再读再失效的
    /// 自激循环（MAC-R1-001：打开独立办案窗口后主线程 100% CPU、AX 无响应）。
    @ObservationIgnored var secondaryStores: [WeakStoreBox] = []
    private(set) var taskMonitor: TaskMonitor?
    /// macOS 菜单栏工作台：与主 Bot / Web 共用同一登录凭据与网络监视器；退登/换号时立即清场。
    private(set) var menuBarStore: MenuBarWorkbenchStore?
    /// App 级唯一网络监视器：主窗口与辅助窗口共享同一实例。
    let networkMonitor = NetworkMonitor()
    private(set) var memoryNoteAPI: (any MemoryNoteAPI)?
    /// W26-12 期限预警条只读数据源（`GET /reminders/list?case_id=`，案件直挂提醒）。
    private(set) var reminderAPI: (any ReminderAPI)?
    private(set) var reviewSynthesisAPI: (any ReviewSynthesisAPI)?
    private(set) var docWorkspaceAPI: (any DocWorkspaceAPI)?
    var isRestoring = true
    var tokens: (access: String, refresh: String)?
    /// 跨 Tab / 深链导航信号（由 AppRootView 消费并清零）。
    var requestedTab: (id: UUID, isBot: Bool)?
    var requestedWebPath: (id: UUID, path: String)?
    var requestedOpenTaskCenter: UUID?
    /// MAC-R1-002：`⌘,` 在无主窗口时由 `performOpenSettings` 写入，主窗口 `AppRootView` 出现后消费一次。
    /// 通知（`NotificationCenter.default.post(.fachuanOpenSettings)`）在 `openWindow(id: "main")`
    /// 同一 runloop 发出时新窗口尚未建好会丢；持久请求标记跨窗口可靠。
    var pendingOpenSettings: UUID?
    /// macOS 系统级遮罩状态：锁屏 / 显示器睡眠 / 整机睡眠 / 快速用户切换任一成立
    /// （替代失焦即遮罩，避免双屏对照被误挡）。
    var isMacScreenLocked: Bool {
        #if os(macOS)
        return isScreenLocked || isDisplayAsleep || isSessionResigned
        #else
        return false
        #endif
    }
    #if os(macOS)
    var isScreenLocked = false
    private var isDisplayAsleep = false
    private var isSessionResigned = false
    /// 9 个系统通知 observer（2 锁屏 + 6 睡眠/会话 + 1 辅助显示）全部经 `AppSystemObserverBag` 持有，
    /// `deinit` 里统一 `removeObserver`（`@ObservationIgnored`：纯内部生命周期资源，不参与 SwiftUI 观察）。
    @ObservationIgnored private let systemObservers = AppSystemObserverBag()
    #endif
    /// 仅供单测：当前仍登记的系统通知观察数（macOS = 9）。
    var systemObserverCount: Int {
        #if os(macOS)
        return systemObservers.count
        #else
        return 0
        #endif
    }
    /// App 级非活跃状态（AUDIT P1-8）：macOS 由 `NSApplication` 活跃状态通知维护，
    /// 主窗与菜单栏工作台共用同一判据（MenuBarExtra 是独立 Scene，其 scenePhase 不可靠）。
    /// iOS 不在此维护，沿用现有 scenePhase 逻辑。
    var isAppInactive = false
    /// App 活跃/非活跃 observer 持有盒：与 `systemObservers`（9 个系统锁屏/睡眠 observer）分开计数，
    /// 随 AppModel 释放同步移除，不留全局闭包。
    @ObservationIgnored private let appActivityObservers = AppActivityObserverBag()

    /// `lockOnInactive` 对应的切后台遮罩是否生效（主窗 / 菜单栏 / Spotlight 共用同源判定）。
    var isInactivityShielded: Bool { settings.lockOnInactive && isAppInactive }

    /// 主窗 / 菜单栏 / 全局速问共用同一份隐私遮罩判定输入（AUDIT P1-8 / C-12）。
    var privacyShieldDecision: PrivacyShieldDecision {
        PrivacyShieldDecision(
            deviceLocked: isMacScreenLocked,
            biometricLocked: biometricLock.isLocked,
            lockOnInactive: settings.lockOnInactive,
            appInactive: isAppInactive
        )
    }

    /// 菜单栏工作台是否应显示隐私锁层（AUDIT P1-8）：与主窗 `shieldState` 同源，
    /// 涵盖系统锁屏/睡眠/快速用户切换、生物识别锁、`lockOnInactive` 切后台。
    var isPrivacyShielded: Bool {
        privacyShieldDecision.isShielded
    }

    /// 全局速问（`⌥Space` 悬浮速问面板）当前是否可用（C-12）：未登录/无 store，
    /// 或系统锁屏/生物识别锁/`lockOnInactive` 切后台任一遮罩生效时一律不可用。
    /// 面板显示、面板内发送入口与全局热键回调共用此判据。
    var canUseQuickAsk: Bool {
        user != nil && store != nil && !isPrivacyShielded
    }

    /// 仅首次 attach 尝试按 `notificationsEnabled` 请求一次本地通知授权；`detach` 复位。
    @ObservationIgnored var attemptedInitialNotificationAuthorization = false
    var currentAccount: AccountNamespace?
    var isLoggingIn = false
    var loginError: String?
    /// 注册表单提交中（与登录互斥，各自独立状态）。
    var isRegistering = false
    /// 注册表单错误（业务失败 / 网络 / 限流等）。
    var registerError: String?
    /// 注册完成后的界面态：nil = 仍在填表；非 nil = 停在结果页（待审批 / 已激活需手动登录）。
    var registrationOutcome: RegistrationOutcome?

    init(settings: SettingsStore, session: URLSession = URLSession(configuration: .ephemeral),
         auth: (any AppAuthentication)? = nil, draftStorage: (() -> any DraftStorage)? = nil,
         cacheStore: (any CopilotCacheStore)? = nil,
         biometricLock: BiometricLockController? = nil,
         notificationSink: (any AppNotificationSink)? = nil,
         sleepActivity: (any SleepActivityControlling)? = nil) {
        self.settings = settings
        self.biometricLock = biometricLock ?? BiometricLockController()
        self.cacheStore = cacheStore ?? EncryptedSQLiteCacheStore()
        let resolvedAPIURL = settings.apiBaseURLValue
        apiURL = resolvedAPIURL
        startupConfigurationIssue = resolvedAPIURL == nil
            ? (settings.apiBaseURLIssue ?? .malformed) : nil
        let resolvedWebURL = settings.effectiveWebURL
        webURLIssue = resolvedWebURL == nil ? (settings.webURLIssue ?? .malformed) : nil
        // 仅类型占位：非法配置时绝不由 WebTabView 读取，必须经 webTabConfiguration 双闸。
        webURL = resolvedWebURL ?? URL(string: SettingsStore.defaultWebURL)!
        self.session = session
        self.notificationSink = notificationSink ?? SystemNotificationSink()
        let sleepBox = sleepActivity ?? SleepActivityTokenBox()
        self.sleepActivity = sleepBox
        self.powerAssertion = PowerAssertionState(
            begin: { [sleepBox] in sleepBox.begin() },
            end: { [sleepBox] in sleepBox.end() }
        )
        networkMonitor.start()
        if let resolvedAPIURL {
            // 保留正式站既有钥匙串；本机开发和其他部署不得复用正式站的 JWT。
            // 部署身份归一化 + 旧 account（tokens:<raw>）回退/迁移统一走 DeploymentIdentity（PR-8 B）：
            // 生产变体归一到 tokens；无效 URL 用 tokens:invalid:<sha256> 且不碰 tokens。
            let keychainPlan = DeploymentIdentity.keychainPlan(apiURL: resolvedAPIURL)
            #if os(macOS)
            let useDP = true
            #else
            let useDP = false
            #endif
            authManager = auth ?? AuthManager(
                store: KeychainStore(
                    account: keychainPlan.account,
                    legacyAccounts: keychainPlan.legacyAccounts,
                    useDataProtectionKeychain: useDP
                ),
                baseURL: resolvedAPIURL,
                session: session
            )
        } else {
            // fail-closed：启动配置非法时不构造 AuthManager / KeychainStore / APIClient。
            authManager = nil
        }
        makeDraftStorage = draftStorage ?? { ProtectedDraftStorage() }
        #if os(macOS)
        observeSystemNotifications()
        observeAppActivation()
        #endif
        PushNotificationManager.shared.onSilentRefreshRequested = { [weak self] in
            self?.taskMonitor?.requestRefresh()
        }
        PushNotificationManager.shared.onRemoteRoute = { [weak self] info in
            self?.handleNotificationTap(userInfo: info)
        }
        AppGroupHandoff.purgeExpired()
    }

    /// Web 标签页配置决策（AUDIT P1-7）：非法 Web 地址一律 `.blocked`，不渲染 WebView。
    enum WebTabConfiguration: Equatable {
        case ready(URL)
        case blocked(DeploymentURLIssue)
    }

    var webTabConfiguration: WebTabConfiguration {
        if let webURLIssue { return .blocked(webURLIssue) }
        return .ready(webURL)
    }

    #if os(macOS)
    /// App 级活跃状态变化（resign/become active）：驱动主窗与菜单栏共用的 `isAppInactive`，
    /// 并在离开前台且开启 `lockOnInactive` 时立即清空菜单栏 store 的敏感内容（AUDIT P1-8）。
    func applyAppScenePhase(active: Bool) {
        let inactive = !active
        if isAppInactive != inactive { isAppInactive = inactive }
        guard inactive, settings.lockOnInactive else { return }
        // 与系统锁屏 `applyMacScreenLockState(true)` 同样清场：切后台即清菜单栏 store 敏感内容（
        // 法院短信/收件箱/发票正文与详情），回前台由 MenuBarRootView.onChange(isPrivacyShielded) 重拉。
        menuBarStore?.clearSensitiveContentForPrivacyShield()
    }

    /// 只监听 `NSApplication` 活跃状态（App 级、主窗关闭/仅菜单栏运行时仍然生效）。
    private func observeAppActivation() {
        let center = NotificationCenter.default
        let resign = center.addObserver(
            forName: NSApplication.didResignActiveNotification,
            object: nil,
            queue: .main
        ) { [weak self] _ in
            Task { @MainActor in self?.applyAppScenePhase(active: false) }
        }
        let become = center.addObserver(
            forName: NSApplication.didBecomeActiveNotification,
            object: nil,
            queue: .main
        ) { [weak self] _ in
            Task { @MainActor in self?.applyAppScenePhase(active: true) }
        }
        appActivityObservers.add(resign)
        appActivityObservers.add(become)
    }

    /// 注册 9 个系统通知 observer；每个句柄同时登记到 `systemObservers`，`deinit` 统一移除。
    private func observeSystemNotifications() {
        let center = DistributedNotificationCenter.default()
        observeSystemNotification(center, name: Notification.Name("com.apple.screenIsLocked")) { [weak self] _ in
            Task { @MainActor in self?.applyMacScreenLockState(true) }
        }
        observeSystemNotification(center, name: Notification.Name("com.apple.screenIsUnlocked")) { [weak self] _ in
            Task { @MainActor in self?.applyMacScreenLockState(false) }
        }
        // 显示睡眠 / 整机睡眠 / 快速用户切换也算系统级遮罩：与锁屏共用 isMacScreenLocked，
        // 只遮画面，不额外触发生物识别重锁（醒来即撤，不要求重新认证）。
        let workspaceCenter = NSWorkspace.shared.notificationCenter
        observeSystemNotification(workspaceCenter, name: NSWorkspace.screensDidSleepNotification) { [weak self] _ in
            Task { @MainActor in self?.isDisplayAsleep = true }
        }
        observeSystemNotification(workspaceCenter, name: NSWorkspace.willSleepNotification) { [weak self] _ in
            Task { @MainActor in self?.isDisplayAsleep = true }
        }
        observeSystemNotification(workspaceCenter, name: NSWorkspace.screensDidWakeNotification) { [weak self] _ in
            Task { @MainActor in self?.isDisplayAsleep = false }
        }
        observeSystemNotification(workspaceCenter, name: NSWorkspace.didWakeNotification) { [weak self] _ in
            Task { @MainActor in self?.isDisplayAsleep = false }
        }
        observeSystemNotification(workspaceCenter, name: NSWorkspace.sessionDidResignActiveNotification) { [weak self] _ in
            Task { @MainActor in self?.isSessionResigned = true }
        }
        observeSystemNotification(workspaceCenter, name: NSWorkspace.sessionDidBecomeActiveNotification) { [weak self] _ in
            Task { @MainActor in self?.isSessionResigned = false }
        }
        observeSystemNotification(workspaceCenter, name: NSWorkspace.accessibilityDisplayOptionsDidChangeNotification) { [weak self] _ in
            Task { @MainActor in self?.applyAppearance() }
        }
    }

    private func observeSystemNotification(_ center: NotificationCenter,
                                           name: Notification.Name,
                                           queue: OperationQueue? = .main,
                                           handler: @escaping @Sendable (Notification) -> Void) {
        systemObservers.observe(center, name: name, queue: queue, handler: handler)
    }
    #endif

    deinit {
        #if os(macOS)
        systemObservers.removeAll()
        #endif
        // NOW-3：进程退出/对象销毁的兜底释放（幂等：未持有断言时 no-op）。
        powerAssertion.release()
        // `NetworkMonitor.stop()` 是 @MainActor 方法，deinit 是 nonisolated：切回主线程停止。
        // 若已无人持有 monitor，`NWPathMonitor` 自身也有 deinit cancel 兜底。
        let monitor = networkMonitor
        Task { @MainActor in monitor.stop() }
    }

    // MARK: - Core session assembly & teardown

    func observeTokens(_ epoch: UUID) async {
        guard let authManager else { return }
        await authManager.setTokenChangeHandler { [weak self] pair in
            Task { @MainActor in
                guard let self, self.loginEpoch == epoch else { return }
                self.tokens = pair.map { (access: $0.access, refresh: $0.refresh) }
                if pair == nil, self.user != nil {
                    // 已登录壳（含离线只读壳）被服务端 401/refresh 拒绝清凭证：回登录页并说明原因。
                    self.loginError = "登录已过期，请重新登录。"
                    self.detachAccount()
                }
            }
        }
    }

    /// 账号交接时彻底丢弃 Web 会话：轮换 nonPersistent store（`webDataStoreGeneration` 变化会
    /// 让 WebTabView 重建 WKWebView，旧页面随旧 WebView 一起销毁），并对旧 store 发一次全量清理，
    /// 确保上一账号的 cookie / localStorage 不留在内存记录里。
    private func resetWebSession() {
        let previous = webDataStore
        webDataStore = WKWebsiteDataStore.nonPersistent()
        webDataStoreGeneration &+= 1
        previous.removeData(
            ofTypes: WKWebsiteDataStore.allWebsiteDataTypes(),
            modifiedSince: .distantPast
        ) {}
    }

    func detachAccount() {
        // C-13：退登 / 换号时清空 App Group 里未消费的分享暂存批次；未登录时（user == nil）
        // 保留——此刻的暂存是分享扩展等待登录后带入的合法批次，attach 后会 drain 消费。
        if user != nil || currentAccount != nil {
            AppGroupHandoff.purgeAll()
        }
        loginEpoch = UUID()
        resetWebSession()
        credentials?.invalidate()
        credentials = nil
        bootstrap?.cancel()
        bootstrap = nil
        webLogin?.cancel()
        webLogin = nil
        taskMonitor?.stop()
        taskMonitor = nil
        menuBarStore?.invalidate()
        menuBarStore = nil
        MenuBarTemporaryFiles.cleanup()
        monitorAccountID = nil
        pendingRoute = nil
        monitorPresence = [:]
        for box in secondaryStores {
            box.value?.invalidate()
        }
        secondaryStores.removeAll()
        store?.invalidate()
        store = nil
        activeDraftStorage = nil
        memoryNoteAPI = nil
        reminderAPI = nil
        reviewSynthesisAPI = nil
        docWorkspaceAPI = nil
        currentAccount = nil
        requestedTab = nil
        requestedWebPath = nil
        requestedOpenTaskCenter = nil
        user = nil
        tokens = nil
        isOfflineReadOnly = false
        offlineRestoreNotice = nil
        cancelOfflineRecovery()
        isLoggingIn = false
        isRestoring = false
        attemptedInitialNotificationAuthorization = false
        noticeDedup.removeAll()
        activeRunsByStore = [:]
        powerAssertion.release()
        notificationSink.withdraw(notificationIDs)
        notificationIDs = []
        biometricLock.bindAccount(nil, enabled: false)
        spotlightIndexer.clearAll(); clearRuntimeSecurityBridges()
        PushNotificationManager.shared.unbindAndRevoke()
        #if os(iOS)
        LiveActivityCoordinator.shared.endAll()
        #endif
    }

    /// 离线恢复状态唯一写入口（`AppModel+AuthAndWeb.swift` 调用）：读状态由 UI 观察只读属性。
    func setOfflineRestoreState(readOnly: Bool, notice: String?) {
        isOfflineReadOnly = readOnly
        offlineRestoreNotice = notice
    }

    /// 在线恢复确认身份后替换为权威 `LawyerUser`（不改 store / 当前选择）。
    func adoptRestoredIdentity(_ identity: LawyerUser) {
        user = identity
    }

    /// 装配当前账号的 Store / 监控器 / 各领域 API。
    /// - Parameter offlineReadOnly: 冷启动因离线进入只读壳（保留 token 与缓存身份）。
    ///   此时不触发任何刷新/网络装载（`storedTokens()` 只读钥匙串），只预热本地加密缓存。
    func attach(_ identity: LawyerUser, epoch: UUID, offlineReadOnly: Bool = false) async {
        guard epoch == loginEpoch else { return }
        guard identity.isActive != false else {
            webLogout()
            loginError = "当前账号不可用，请重新登录。"
            return
        }
        guard let authManager, let apiURL else {
            loginError = "服务器地址配置无效，无法恢复登录。请在设置中修正 API 地址后重新启动应用。"
            return
        }
        let access: String?
        let refresh: String?
        if offlineReadOnly {
            // 离线只读壳：只读已存 token，不因为 access 过期就去 refresh（避免离线二次打点与 401 清号）。
            let stored = await authManager.storedTokens()
            access = stored?.access
            refresh = stored?.refresh
        } else {
            access = await authManager.accessToken()
            refresh = await authManager.refreshToken()
        }
        guard epoch == loginEpoch else { return }
        guard let access, let refresh, !access.isEmpty, !refresh.isEmpty else {
            loginError = "当前登录不可用，请重新登录。"
            return
        }
        // 在线 attach 成功后刷新身份缓存（离线冷启动恢复用）；id 缺失/停用会清旧缓存。
        // 离线只读壳不再回写（identity 本就来自缓存）。
        if !offlineReadOnly {
            await authManager.saveCachedUser(identity)
            guard epoch == loginEpoch else { return }
        }
        needsAccessVerification = false
        loginError = nil
        tokens = (access, refresh)
        user = identity
        let source = LoginCredentials(authManager)
        credentials = source; bindRuntimeSecurityBridges(apiURL: apiURL, credentials: source)
        let api = LiveCopilotAPI(baseURL: apiURL, tokenStore: source, session: session, monitor: networkMonitor)
        let account = AccountNamespace(apiURL: apiURL, userID: identity.id)
        let activeCache: (any CopilotCacheStore)? = (account.isPersistent && settings.offlineCacheEnabled) ? cacheStore : nil
        let storage: (any DraftStorage)? = account.isPersistent ? makeDraftStorage() : nil
        activeDraftStorage = storage
        let created = CopilotStore(
            api: api,
            account: account,
            storage: storage,
            cache: activeCache
        )
        let monitor = TaskMonitor(api: api, account: account)
        currentAccount = account
        biometricLock.bindAccount(account.identifier, enabled: settings.biometricLockEnabled)
        let pushClient = APIClient(baseURL: apiURL, tokenStore: source, session: session)
        PushNotificationManager.shared.bind(registrar: LivePushDeviceRegistrar(client: pushClient))
        if settings.notificationsEnabled, !offlineReadOnly {
            PushNotificationManager.shared.registerForRemoteNotifications()
            requestInitialNotificationAuthorizationIfNeeded()
        }
        memoryNoteAPI = LiveMemoryNoteAPI(baseURL: apiURL, tokenStore: source, session: session)
        reminderAPI = LiveReminderAPI(baseURL: apiURL, tokenStore: source, session: session)
        reviewSynthesisAPI = LiveReviewSynthesisAPI(baseURL: apiURL, tokenStore: source, session: session)
        docWorkspaceAPI = LiveDocWorkspaceAPI(baseURL: apiURL, tokenStore: source, session: session)
        menuBarStore = MenuBarWorkbenchStore(
            api: LiveMenuBarDomainAPI(
                baseURL: apiURL,
                tokenStore: source,
                session: session,
                monitor: networkMonitor
            ),
            account: account
        )
        store = created
        taskMonitor = monitor
        monitorAccountID = account.identifier
        wire(store: created, monitor: monitor, account: account, epoch: epoch)
        let initial = created.draftOwner
        let preferred = created.lastDraftKey
        monitor.start()
        bootstrap = Task {
            if offlineReadOnly {
                // 离线只读壳：只从本地加密缓存回填会话列表（`refreshSessions(reportError: false)`），
                // 不发注定失败的 backends / 归属请求，也不把离线错误写进 errorMessage。
                await created.refreshSessionsSilently()
            } else {
                // QUALITY §0 #4（P1-1）：三者互不依赖（backends→模型选择器 / sessions→侧栏 /
                // scopeOptions→归属选择器），并行发起把冷启 3 个串行 RTT 压成 1 个；任一失败
                // 不阻塞其它（loadBackends 自带错误写 errorMessage，其余静默降级，语义不变）。
                async let backends: Void = created.loadBackends()
                async let sessions: Void = created.loadSessions()
                async let scopes: Void = created.loadScopeOptions()
                _ = await (backends, sessions, scopes)
            }
            guard !Task.isCancelled, created.draftOwner == initial, created.draft.revision == 0 else { return }
            if let preferred, preferred.sessionID == nil,
               created.otherLocalDrafts.contains(where: { $0.key == preferred }) {
                created.selectLocalDraft(preferred)
            } else if let id = preferred?.sessionID, created.sessions.contains(where: { $0.sessionId == id }) {
                await created.selectSession(id)
            } else if let first = created.sessions.first {
                await created.selectSession(first.sessionId)
            }
        }
        drainPendingOpenEvents()
    }

    /// 唯一装配点：Store → TaskMonitor 回执/待办事件、监控器 → 通知闸控、恢复登录后的PendingRoute。
    func wire(store: CopilotStore, monitor: TaskMonitor, account: AccountNamespace, epoch: UUID) {
        let accountID = account.identifier; store.webBridgeRelay = WebBridgeHostAdapter.shared.relay
        store.onPendingEvent = { [weak self, weak monitor] event in
            monitor?.observe(event)
            self?.notifyPendingArrived(event, accountID: accountID, epoch: epoch)
        }
        store.onPendingSnapshot = { [weak monitor] approvals, questions in
            monitor?.observePending(approvals: approvals, questions: questions)
        }
        store.onPendingHandled = { [weak self, weak monitor] kind, itemID, sessionID in
            monitor?.markHandled(kind: kind, itemID: itemID, sessionID: sessionID)
            self?.clearPendingNoticeDedupe(kind: kind, itemID: itemID, sessionID: sessionID, accountID: accountID)
        }
        store.onRunFinished = { [weak self, weak store] notice in
            guard let store else { return }
            self?.notifyRunFinished(notice, from: store, accountID: accountID, epoch: epoch)
        }
        store.onActiveRunCountChanged = { [weak self, weak store] count in
            guard let store else { return }
            self?.updateActiveRuns(store: store, count: count, accountID: accountID, epoch: epoch)
        }
        updateActiveRuns(store: store, count: store.activeRunCount, accountID: accountID, epoch: epoch)
        store.onTaskReceipt = { [weak monitor] receipt in
            monitor?.observe(receipt: receipt)
            monitor?.requestRefresh()
        }
        store.onTaskMutation = { [weak monitor] in monitor?.requestRefresh() }
        store.onSessionsRefreshed = { [weak self, weak monitor] rows in
            monitor?.registerSessionIDs(rows.map(\.sessionId))
            if let self, self.loginEpoch == epoch {
                self.spotlightIndexer.sync(sessions: rows, accountID: accountID, enabled: self.settings.spotlightIndexingEnabled)
            }
        }
        monitor.onNotice = { [weak self] notice in
            guard let self, self.loginEpoch == epoch, self.taskMonitor === monitor,
                  self.monitorAccountID == accountID, self.user != nil,
                  self.settings.notificationsEnabled else { return }
            self.postNotification(title: notice.title, body: notice.body, userInfo: notice.userInfo)
        }
        for presence in monitorPresence.values { monitor.updatePresence(presence) }
        if let route = pendingRoute, route.accountID == accountID {
            pendingRoute = nil
            handleNotificationTap(userInfo: ["sessionId": route.sessionId, "accountID": route.accountID])
        }
    }

    static func describe(_ error: Error) -> String {
        if let apiError = error as? FachuanAPIError {
            switch apiError {
            case .unauthorized:
                return "用户名或密码错误"
            case .invalidResponse, .decoding:
                return "未收到有效的登录数据，请检查 API 地址或服务状态。"
            case .http(let status, _) where status == 401:
                return "用户名或密码错误"
            default:
                break
            }
            return apiError.errorDescription ?? "登录失败"
        }
        return error.localizedDescription
    }
}
