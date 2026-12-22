import CoreSpotlight
import Foundation
import Observation
import WebKit
import FachuanKit
#if os(macOS)
import AppKit
#endif

protocol AppAuthentication: TokenStore {
    func setTokenChangeHandler(_ handler: (@Sendable (TokenPair?) -> Void)?) async
    func login(username: String, password: String) async throws -> LawyerUser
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
    private let spotlightIndexer = SpotlightIndexer()
    // 一次运行使用固定的服务对，避免修改设置时把凭证发到另一台服务器。
    let apiURL: URL
    let webURL: URL
    let session: URLSession
    let webDataStore = WKWebsiteDataStore.nonPersistent()
    var needsAccessVerification = false
    private let authManager: any AppAuthentication
    private let makeDraftStorage: () -> any DraftStorage
    private var credentials: LoginCredentials?
    private var loginEpoch = UUID()
    private var bootstrap: Task<Void, Never>?
    private var webLogin: Task<Void, Never>?
    private var signingOut: Task<Void, Never>?
    private var notificationIDs: [String] = []
    private var restoreStarted = false
    private let notificationSink: any AppNotificationSink
    private var monitorAccountID: String?
    private var pendingRoute: (accountID: String, sessionId: String)?
    private var monitorPresence: [UUID: TaskPresence] = [:]

    private final class WeakStoreBox {
        weak var value: CopilotStore?
        init(_ value: CopilotStore) { self.value = value }
    }

    private(set) var user: LawyerUser?
    private(set) var store: CopilotStore?
    private var secondaryStores: [WeakStoreBox] = []
    private(set) var taskMonitor: TaskMonitor?
    private(set) var memoryNoteAPI: (any MemoryNoteAPI)?
    private(set) var reviewSynthesisAPI: (any ReviewSynthesisAPI)?
    private(set) var docWorkspaceAPI: (any DocWorkspaceAPI)?
    private(set) var isRestoring = true
    private(set) var tokens: (access: String, refresh: String)?
    /// 跨 Tab / 深链导航信号（由 AppRootView 消费并清零）。
    var requestedTab: (id: UUID, isBot: Bool)?
    var requestedWebPath: (id: UUID, path: String)?
    var requestedOpenTaskCenter: UUID?
    /// macOS 系统屏幕锁定状态（替代失焦即遮罩，避免双屏对照被误挡）。
    private(set) var isMacScreenLocked = false
    #if os(macOS)
    private var screenLockObservers: [NSObjectProtocol] = []
    #endif
    private var currentAccount: AccountNamespace?
    var isLoggingIn = false
    var loginError: String?

    init(settings: SettingsStore, session: URLSession = URLSession(configuration: .ephemeral),
         auth: (any AppAuthentication)? = nil, draftStorage: (() -> any DraftStorage)? = nil,
         cacheStore: (any CopilotCacheStore)? = nil,
         biometricLock: BiometricLockController? = nil,
         notificationSink: (any AppNotificationSink)? = nil) {
        self.settings = settings
        self.biometricLock = biometricLock ?? BiometricLockController()
        self.cacheStore = cacheStore ?? EncryptedSQLiteCacheStore()
        apiURL = settings.apiBaseURLValue
        webURL = settings.webURLValue
        self.session = session
        self.notificationSink = notificationSink ?? SystemNotificationSink()
        // 保留正式站既有钥匙串；本机开发和其他部署不得复用正式站的 JWT。
        let account = apiURL.absoluteString == "https://app.xlaw.top/api/v1"
            ? KeychainStore.defaultAccount : "tokens:\(apiURL.absoluteString)"
        #if os(macOS)
        let useDP = true
        #else
        let useDP = false
        #endif
        authManager = auth ?? AuthManager(
            store: KeychainStore(account: account, useDataProtectionKeychain: useDP),
            baseURL: apiURL,
            session: session
        )
        makeDraftStorage = draftStorage ?? { ProtectedDraftStorage() }
        #if os(macOS)
        let center = DistributedNotificationCenter.default()
        screenLockObservers.append(center.addObserver(forName: Notification.Name("com.apple.screenIsLocked"), object: nil, queue: .main) { [weak self] _ in
            Task { @MainActor in
                guard let self else { return }
                self.isMacScreenLocked = true
                self.biometricLock.noteBackgrounded(enabled: self.settings.biometricLockEnabled, immediateLock: true)
            }
        })
        screenLockObservers.append(center.addObserver(forName: Notification.Name("com.apple.screenIsUnlocked"), object: nil, queue: .main) { [weak self] _ in
            Task { @MainActor in self?.isMacScreenLocked = false }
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

    // MARK: - Session lifecycle

    private func observeTokens(_ epoch: UUID) async {
        await authManager.setTokenChangeHandler { [weak self] pair in
            Task { @MainActor in
                guard let self, self.loginEpoch == epoch else { return }
                self.tokens = pair.map { (access: $0.access, refresh: $0.refresh) }
                if pair == nil, self.user != nil { self.detachAccount() }
            }
        }
    }

    func restore() async {
        guard !restoreStarted, isRestoring else { return }
        restoreStarted = true
        let epoch = loginEpoch
        await observeTokens(epoch)
        guard epoch == loginEpoch else { return }
        if let restored = await authManager.restoreSession() { await attach(restored, epoch: epoch) }
        if epoch == loginEpoch { isRestoring = false }
    }

    func login(username: String, password: String) async {
        guard !isLoggingIn else { return }
        detachAccount()
        let epoch = loginEpoch
        isLoggingIn = true
        loginError = nil
        defer { if epoch == loginEpoch { isLoggingIn = false } }
        await signingOut?.value
        guard epoch == loginEpoch else { return }
        await observeTokens(epoch)
        guard epoch == loginEpoch else { return }
        do {
            let loggedIn = try await authManager.login(username: username, password: password)
            await attach(loggedIn, epoch: epoch)
        } catch {
            guard epoch == loginEpoch else { return }
            needsAccessVerification = (error as? FachuanAPIError) == .accessVerificationRequired
            loginError = Self.describe(error)
        }
    }

    private func detachAccount() {
        loginEpoch = UUID()
        credentials?.invalidate()
        credentials = nil
        bootstrap?.cancel()
        bootstrap = nil
        webLogin?.cancel()
        webLogin = nil
        taskMonitor?.stop()
        taskMonitor = nil
        monitorAccountID = nil
        pendingRoute = nil
        monitorPresence = [:]
        for box in secondaryStores {
            box.value?.invalidate()
        }
        secondaryStores.removeAll()
        store?.invalidate()
        store = nil
        memoryNoteAPI = nil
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

    func logout() async {
        webLogout()
        await signingOut?.value
    }

    func webLogout() {
        detachAccount()
        signingOut = Task { [authManager, signingOut] in
            await signingOut?.value
            await authManager.logout()
        }
    }

    // MARK: - Shell settings

    var lastSessionId: String? { store?.lastDraftKey?.sessionID }

    func selectSession(_ id: String) async { await store?.selectSession(id) }

    func postNotification(title: String, body: String, userInfo: [String: String] = [:]) {
        guard user != nil, settings.notificationsEnabled else { return }
        let id = UUID().uuidString
        notificationIDs.append(id)
        notificationSink.post(title: title, body: body, identifier: id, userInfo: userInfo)
    }

    /// 只在用户打开通知开关时请求系统授权；关闭开关不弹窗。
    func notificationsSettingChanged(_ enabled: Bool) {
        guard enabled else { return }
        Task { [notificationSink] in await notificationSink.requestAuthorization() }
    }

    // MARK: - Application-level TaskMonitor

    func updatePresence(token: UUID, windowVisible: Bool, appActive: Bool, botVisible: Bool) {
        let presence = TaskPresence(token: token, windowVisible: windowVisible, appActive: appActive, botVisible: botVisible)
        monitorPresence[token] = presence
        taskMonitor?.updatePresence(presence)
    }

    func removePresence(token: UUID) {
        monitorPresence.removeValue(forKey: token)
        taskMonitor?.removePresence(token: token)
    }

    func updateBotSelection(sessionId: String?, streaming: Bool) {
        taskMonitor?.updateBotSelection(sessionID: sessionId, streaming: streaming)
    }

    /// 通知点击/受限深链：必须经过登录态、账号匹配和会话所有权核验，只导航，不审批不执行。
    func handleNotificationTap(userInfo: [String: String]) {
        guard let sessionId = userInfo["sessionId"]?.trimmingCharacters(in: .whitespacesAndNewlines),
              !sessionId.isEmpty, !sessionId.contains("/") else { return }
        guard let accountID = userInfo["accountID"], !accountID.isEmpty else { return }
        guard user != nil, let store else {
            pendingRoute = (accountID: accountID, sessionId: sessionId)
            return
        }
        guard accountID == monitorAccountID else { return }
        let epoch = loginEpoch
        Task { [weak self] in
            guard let self, self.loginEpoch == epoch, self.store === store, self.user != nil else { return }
            if !store.sessions.contains(where: { $0.sessionId == sessionId }) {
                await store.loadSessions()
                guard self.loginEpoch == epoch, self.store === store else { return }
            }
            let known = store.sessions.contains { $0.sessionId == sessionId }
                || self.taskMonitor?.tasks.contains { $0.sessionId == sessionId && $0.verification == .verifiedTask } == true
            guard known else { return }
            self.requestedTab = (UUID(), true)
            await store.selectSession(sessionId)
        }
    }

    /// Bot ↔ Web Tab 安全跳转：仅接受站内相对路径（以 `/` 开头且非 `//`）。
    func openInWeb(path: String) {
        let trimmed = path.trimmingCharacters(in: .whitespacesAndNewlines)
        guard trimmed.hasPrefix("/"), !trimmed.hasPrefix("//"), !trimmed.contains("\\") else { return }
        requestedWebPath = (UUID(), trimmed)
        requestedTab = (UUID(), false)
    }

    /// `fachuan://` URL 深链入口：只做导航，不直接审批、删除或写回。
    func handleOpenURL(_ url: URL) {
        guard url.scheme?.lowercased() == "fachuan" else { return }
        let host = (url.host ?? "").lowercased()
        let parts = url.pathComponents.filter { $0 != "/" }
        switch host {
        case "task-center", "tasks":
            requestedTab = (UUID(), true)
            requestedOpenTaskCenter = UUID()
        case "session":
            guard let sessionId = parts.first, !sessionId.isEmpty,
                  let store, let accountID = monitorAccountID else { return }
            _ = store
            handleNotificationTap(userInfo: ["sessionId": sessionId, "accountID": accountID])
        case "case":
            guard let id = parts.first.flatMap(Int.init), id > 0 else { return }
            openInWeb(path: "/cases/\(id)")
        case "contract":
            guard let id = parts.first.flatMap(Int.init), id > 0 else { return }
            openInWeb(path: "/contracts/\(id)")
        case "web":
            let rel = "/" + parts.joined(separator: "/")
            openInWeb(path: rel)
        case "wechat-intake":
            requestedTab = (UUID(), true)
            requestedOpenTaskCenter = UUID()
        case "new-chat":
            requestedTab = (UUID(), true)
            store?.startDraft(scope: .chat)
        case "share-intake":
            guard let batchID = parts.first,
                  let batch = AppGroupHandoff.consumeBatch(batchID: batchID) else { return }
            requestedTab = (UUID(), true)
            if !batch.attachments.isEmpty {
                ingestEcosystemAttachments(batch.attachments)
            }
            if let text = batch.text, !text.isEmpty {
                ingestEcosystemPrompt(text, autoSend: false)
            }
        default:
            break
        }
    }

    /// 供全局热键悬浮窗 / Siri 快捷指令 / macOS Services / Share Extension 统一带入提问。
    func ingestEcosystemPrompt(_ text: String, autoSend: Bool) {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, let store else { return }
        let owner = store.draftOwner
        let existing = store.draft.text.trimmingCharacters(in: .whitespacesAndNewlines)
        let merged = existing.isEmpty ? trimmed : existing + "\n" + trimmed
        store.setDraftText(merged, for: owner)
        if autoSend, store.isScopeConfirmed, !store.isStreaming, !store.isSubmitting, !store.isCreatingSession {
            store.submit(store.intent())
        }
        requestedTab = (UUID(), true)
        #if os(macOS)
        NSApp?.activate(ignoringOtherApps: true)
        #endif
    }

    /// 供 Share Extension / macOS Services 带入受检附件。
    func ingestEcosystemAttachments(_ attachments: [OutgoingAttachment]) {
        guard !attachments.isEmpty, let store else { return }
        store.addAttachments(attachments, for: store.draftOwner)
        requestedTab = (UUID(), true)
        #if os(macOS)
        NSApp?.activate(ignoringOtherApps: true)
        #endif
    }

    func clearOfflineCache() async {
        if let account = currentAccount {
            await cacheStore.clear(for: account)
        }
        await store?.clearOfflineCache()
    }

    func spotlightSettingChanged(_ enabled: Bool) {
        guard let accountID = monitorAccountID, let rows = store?.sessions else {
            spotlightIndexer.clearAll()
            return
        }
        spotlightIndexer.sync(sessions: rows, accountID: accountID, enabled: enabled)
    }

    func handleSpotlightActivity(_ activity: NSUserActivity) {
        guard activity.activityType == CSSearchableItemActionType,
              let raw = activity.userInfo?[CSSearchableItemActivityIdentifier] as? String,
              let parsed = SpotlightIndexer.parseIdentifier(raw) else { return }
        handleNotificationTap(userInfo: ["accountID": parsed.accountID, "sessionId": parsed.sessionID])
    }

    func handleHandoffActivity(_ activity: NSUserActivity) {
        guard let route = HandoffCoordinator.extractSessionRoute(from: activity) else { return }
        handleNotificationTap(userInfo: ["accountID": route.accountID, "sessionId": route.sessionID])
    }

    func checkForUpdates(currentVersion: String) async -> String {
        let feedURL = webURL.appending(path: "releases/apple-appcast.json")
        let checker = AppUpdateChecker(feedURL: feedURL, session: session)
        switch await checker.check(currentVersion: currentVersion) {
        case .upToDate(let current):
            return "已是最新版本（v\(current)）"
        case .updateAvailable(_, let release):
            return "发现新版本 v\(release.version)"
        case .unavailable(let reason):
            return reason
        }
    }

    /// 校验某个 Store 是否仍归属当前有效登录代次（主窗口 Store 或当前账号派生的辅助窗口 Store）。
    func isOwnedStore(_ candidate: CopilotStore) -> Bool {
        if store === candidate { return true }
        secondaryStores.removeAll { $0.value == nil }
        return secondaryStores.contains { $0.value === candidate }
    }

    /// D4 多窗口支持：为额外窗口创建独立的 `CopilotStore`（独立会话选择/草稿代次），
    /// 共享同一账号命名空间、`LoginCredentials` 与应用级 `TaskMonitor`。
    /// 持久化遵循单写者原则：主窗口 `store` 独占 `ProtectedDraftStorage`，辅助窗口草稿仅驻留内存，
    /// 杜绝两窗口各自 flush 覆盖磁盘加密草稿档案。
    func makeSecondaryWindowStore() -> CopilotStore? {
        guard let credentials, let currentAccount else { return nil }
        let api = LiveCopilotAPI(baseURL: apiURL, tokenStore: credentials, session: session)
        let secondary = CopilotStore(
            api: api,
            account: currentAccount,
            storage: nil
        )
        secondaryStores.removeAll { $0.value == nil }
        secondaryStores.append(WeakStoreBox(secondary))
        if let monitor = taskMonitor {
            wire(store: secondary, monitor: monitor, account: currentAccount, epoch: loginEpoch)
        }
        Task { @MainActor in
            await secondary.loadBackends()
            await secondary.loadSessions()
            await secondary.loadScopeOptions()
        }
        return secondary
    }

    func applyAppearance() {
        #if os(macOS)
        switch settings.appearance {
        case "light": NSApp.appearance = NSAppearance(named: .aqua)
        case "dark": NSApp.appearance = NSAppearance(named: .darkAqua)
        default: NSApp.appearance = nil
        }
        #endif
    }

    // MARK: - Bot store

    private func attach(_ identity: LawyerUser, epoch: UUID) async {
        guard epoch == loginEpoch else { return }
        guard identity.isActive != false else {
            webLogout()
            loginError = "当前账号不可用，请重新登录。"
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
        let api = LiveCopilotAPI(baseURL: apiURL, tokenStore: source, session: session)
        let account = AccountNamespace(apiURL: apiURL, userID: identity.id)
        let activeCache: (any CopilotCacheStore)? = (account.isPersistent && settings.offlineCacheEnabled) ? cacheStore : nil
        let created = CopilotStore(
            api: api,
            account: account,
            storage: account.isPersistent ? makeDraftStorage() : nil,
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
        reviewSynthesisAPI = LiveReviewSynthesisAPI(baseURL: apiURL, tokenStore: source, session: session)
        docWorkspaceAPI = LiveDocWorkspaceAPI(baseURL: apiURL, tokenStore: source, session: session)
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
    }

    /// 唯一装配点：Store → TaskMonitor 回执/待办事件、监控器 → 通知闸控、恢复登录后的PendingRoute。
    private func wire(store: CopilotStore, monitor: TaskMonitor, account: AccountNamespace, epoch: UUID) {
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

    // MARK: - WebView bridge

    func refreshTokensForWeb() async -> (access: String, refresh: String)? {
        let epoch = loginEpoch
        guard let pair = try? await authManager.refreshTokens(), epoch == loginEpoch else { return nil }
        tokens = (pair.access, pair.refresh)
        return tokens
    }

    /// Web 可能已换号，不能在旧 Store 上覆盖 user。相同凭据的回声不重建会话。
    func saveWebTokens(access: String, refresh: String) {
        guard !access.isEmpty, !refresh.isEmpty else { return }
        if tokens?.access == access, tokens?.refresh == refresh,
           store != nil || isRestoring || isLoggingIn { return }
        // 上次 /me 暂时不可用时没有可复用的 Store，相同凭据也要允许重新确认身份。
        detachAccount()
        let epoch = loginEpoch
        isRestoring = true
        loginError = nil
        tokens = (access, refresh)
        webLogin = Task { [weak self, authManager] in
            guard let self else { return }
            defer {
                if self.loginEpoch == epoch {
                    self.isRestoring = false
                    self.webLogin = nil
                }
            }
            await self.signingOut?.value
            guard self.loginEpoch == epoch else { return }
            await self.observeTokens(epoch)
            guard self.loginEpoch == epoch else { return }
            await authManager.save(tokens: TokenPair(access: access, refresh: refresh))
            guard self.loginEpoch == epoch else { return }
            guard let me = await authManager.restoreSession() else {
                if self.loginEpoch == epoch { self.loginError = "未能确认 Web 登录身份，请重新登录。" }
                return
            }
            await self.attach(me, epoch: epoch)
        }
    }

    private static func describe(_ error: Error) -> String {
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
