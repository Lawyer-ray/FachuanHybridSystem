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
    func logout() async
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
    let webURL: URL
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
    let notificationSink: any AppNotificationSink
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
    private var screenLockObservers: [NSObjectProtocol] = []
    private var workspaceObservers: [NSObjectProtocol] = []
    /// 系统辅助显示开关（增强对比度 / 降低透明度）变化时重新应用外观覆盖。
    private var displayAccessibilityObservers: [NSObjectProtocol] = []
    #endif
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
         notificationSink: (any AppNotificationSink)? = nil) {
        self.settings = settings
        self.biometricLock = biometricLock ?? BiometricLockController()
        self.cacheStore = cacheStore ?? EncryptedSQLiteCacheStore()
        let resolvedAPIURL = settings.apiBaseURLValue
        apiURL = resolvedAPIURL
        startupConfigurationIssue = resolvedAPIURL == nil
            ? (settings.apiBaseURLIssue ?? .malformed) : nil
        webURL = settings.webURLValue
        self.session = session
        self.notificationSink = notificationSink ?? SystemNotificationSink()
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
        let center = DistributedNotificationCenter.default()
        screenLockObservers.append(center.addObserver(forName: Notification.Name("com.apple.screenIsLocked"), object: nil, queue: .main) { [weak self] _ in
            Task { @MainActor in self?.applyMacScreenLockState(true) }
        })
        screenLockObservers.append(center.addObserver(forName: Notification.Name("com.apple.screenIsUnlocked"), object: nil, queue: .main) { [weak self] _ in
            Task { @MainActor in self?.applyMacScreenLockState(false) }
        })
        // 显示睡眠 / 整机睡眠 / 快速用户切换也算系统级遮罩：与锁屏共用 isMacScreenLocked，
        // 只遮画面，不额外触发生物识别重锁（醒来即撤，不要求重新认证）。
        let workspaceCenter = NSWorkspace.shared.notificationCenter
        workspaceObservers.append(workspaceCenter.addObserver(forName: NSWorkspace.screensDidSleepNotification, object: nil, queue: .main) { [weak self] _ in
            Task { @MainActor in self?.isDisplayAsleep = true }
        })
        workspaceObservers.append(workspaceCenter.addObserver(forName: NSWorkspace.willSleepNotification, object: nil, queue: .main) { [weak self] _ in
            Task { @MainActor in self?.isDisplayAsleep = true }
        })
        workspaceObservers.append(workspaceCenter.addObserver(forName: NSWorkspace.screensDidWakeNotification, object: nil, queue: .main) { [weak self] _ in
            Task { @MainActor in self?.isDisplayAsleep = false }
        })
        workspaceObservers.append(workspaceCenter.addObserver(forName: NSWorkspace.didWakeNotification, object: nil, queue: .main) { [weak self] _ in
            Task { @MainActor in self?.isDisplayAsleep = false }
        })
        workspaceObservers.append(workspaceCenter.addObserver(forName: NSWorkspace.sessionDidResignActiveNotification, object: nil, queue: .main) { [weak self] _ in
            Task { @MainActor in self?.isSessionResigned = true }
        })
        workspaceObservers.append(workspaceCenter.addObserver(forName: NSWorkspace.sessionDidBecomeActiveNotification, object: nil, queue: .main) { [weak self] _ in
            Task { @MainActor in self?.isSessionResigned = false }
        })
        displayAccessibilityObservers.append(NSWorkspace.shared.notificationCenter.addObserver(
            forName: NSWorkspace.accessibilityDisplayOptionsDidChangeNotification,
            object: nil,
            queue: .main
        ) { [weak self] _ in
            Task { @MainActor in self?.applyAppearance() }
        })
        #endif
        PushNotificationManager.shared.onSilentRefreshRequested = { [weak self] in
            self?.taskMonitor?.requestRefresh()
        }
        PushNotificationManager.shared.onRemoteRoute = { [weak self] info in
            self?.handleNotificationTap(userInfo: info)
        }
        AppGroupHandoff.purgeExpired()
    }

    // MARK: - Core session assembly & teardown

    func observeTokens(_ epoch: UUID) async {
        guard let authManager else { return }
        await authManager.setTokenChangeHandler { [weak self] pair in
            Task { @MainActor in
                guard let self, self.loginEpoch == epoch else { return }
                self.tokens = pair.map { (access: $0.access, refresh: $0.refresh) }
                if pair == nil, self.user != nil { self.detachAccount() }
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
        isLoggingIn = false
        isRestoring = false
        notificationSink.withdraw(notificationIDs)
        notificationIDs = []
        biometricLock.bindAccount(nil, enabled: false)
        spotlightIndexer.clearAll()
        PushNotificationManager.shared.unbindAndRevoke()
        #if os(iOS)
        LiveActivityCoordinator.shared.endAll()
        #endif
    }

    func attach(_ identity: LawyerUser, epoch: UUID) async {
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
        let access = await authManager.accessToken()
        let refresh = await authManager.refreshToken()
        guard epoch == loginEpoch else { return }
        guard let access, let refresh, !access.isEmpty, !refresh.isEmpty else {
            loginError = "当前登录不可用，请重新登录。"
            return
        }
        needsAccessVerification = false
        loginError = nil
        tokens = (access, refresh)
        user = identity
        let source = LoginCredentials(authManager)
        credentials = source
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
        if settings.notificationsEnabled {
            PushNotificationManager.shared.registerForRemoteNotifications()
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
            await created.loadBackends()
            guard !Task.isCancelled else { return }
            await created.loadSessions()
            guard !Task.isCancelled else { return }
            await created.loadScopeOptions()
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
        let accountID = account.identifier
        store.onPendingEvent = { [weak monitor] event in monitor?.observe(event) }
        store.onPendingSnapshot = { [weak monitor] approvals, questions in
            monitor?.observePending(approvals: approvals, questions: questions)
        }
        store.onPendingHandled = { [weak monitor] kind, itemID, sessionID in
            monitor?.markHandled(kind: kind, itemID: itemID, sessionID: sessionID)
        }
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
