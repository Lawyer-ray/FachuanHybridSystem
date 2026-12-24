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
    private let spotlightIndexer = SpotlightIndexer()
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
    private let authManager: (any AppAuthentication)?
    private let makeDraftStorage: () -> any DraftStorage
    /// 当前登录代次持有的草稿存储实例（屏锁驱逐内存密钥用；不进持久化）。
    private var activeDraftStorage: (any DraftStorage)?
    private var credentials: LoginCredentials?
    private var loginEpoch = UUID()
    private var bootstrap: Task<Void, Never>?
    private var webLogin: Task<Void, Never>?
    private var signingOut: Task<Void, Never>?
    private var notificationIDs: [String] = []
    private var restoreStarted = false
    private let notificationSink: any AppNotificationSink
    private(set) var monitorAccountID: String?
    private var pendingRoute: (accountID: String, sessionId: String)?
    private var monitorPresence: [UUID: TaskPresence] = [:]

    /// 外部唤起（深链 / file:// 附件）在未登录或尚未就绪时的待处理队列；仅显式登出时清空。
    private enum PendingOpenEvent {
        case destination(FachuanDeepLink.Destination)
        case attachments([OutgoingAttachment])
    }
    private var pendingOpenEvents: [PendingOpenEvent] = []
    /// Dock 拖入 / 「打开方式」被拒附件的原因；AppRootView 展示后用 alert 清空。
    var attachmentRejectionNotice: String?

    private final class WeakStoreBox {
        weak var value: CopilotStore?
        init(_ value: CopilotStore) { self.value = value }
    }

    private(set) var user: LawyerUser?
    private(set) var store: CopilotStore?
    private var secondaryStores: [WeakStoreBox] = []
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
    private(set) var isRestoring = true
    private(set) var tokens: (access: String, refresh: String)?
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
    private var isScreenLocked = false
    private var isDisplayAsleep = false
    private var isSessionResigned = false
    private var screenLockObservers: [NSObjectProtocol] = []
    private var workspaceObservers: [NSObjectProtocol] = []
    /// 系统辅助显示开关（增强对比度 / 降低透明度）变化时重新应用外观覆盖。
    private var displayAccessibilityObservers: [NSObjectProtocol] = []
    #endif
    private var currentAccount: AccountNamespace?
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

    // MARK: - Session lifecycle

    private func observeTokens(_ epoch: UUID) async {
        guard let authManager else { return }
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
        guard let authManager else {
            // fail-closed：启动配置非法时不读取任何钥匙串、不发任何请求。
            isRestoring = false
            return
        }
        let epoch = loginEpoch
        await observeTokens(epoch)
        guard epoch == loginEpoch else { return }
        if let restored = await authManager.restoreSession() { await attach(restored, epoch: epoch) }
        if epoch == loginEpoch { isRestoring = false }
    }

    func login(username: String, password: String) async {
        guard !isLoggingIn else { return }
        guard let authManager else {
            loginError = "服务器地址配置无效，无法登录。请在设置中修正 API 地址后重新启动应用。"
            return
        }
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

    /// 进入注册表单前清掉上一次的注册结果与错误，避免回到表单时仍带着结果页或旧报错。
    func beginRegistration() {
        registrationOutcome = nil
        registerError = nil
        loginError = nil
    }

    /// 从注册表单 / 结果页返回登录：清掉注册侧状态（不动登录错误，由登录页自己重置）。
    func leaveRegistration() {
        registrationOutcome = nil
        registerError = nil
        isRegistering = false
    }

    /// 注册账号（`POST /organization/register`，匿名接口）。
    ///
    /// 对齐后端语义：
    /// - 首位用户（系统尚无已激活账号）注册即激活（`requiresApproval=false`），这里直接走登录链路进系统；
    /// - 后续用户建号后为待审批状态（`requiresApproval=true`），停在结果页等管理员审批；
    /// - 业务失败也是 HTTP 200 + `success=false`，必须看 `success` 与 `message`。
    func register(username: String, password: String, realName: String? = nil, phone: String? = nil) async {
        guard !isRegistering else { return }
        let name = username.trimmingCharacters(in: .whitespacesAndNewlines)
        let realNameTrimmed = realName?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        let phoneTrimmed = phone?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        guard name.count >= 3 else {
            registerError = "用户名至少 3 个字符"
            return
        }
        guard password.count >= 8 else {
            registerError = "密码至少 8 位"
            return
        }
        guard let authManager else {
            registerError = "服务器地址配置无效，无法注册。请在设置中修正 API 地址后重新启动应用。"
            return
        }
        isRegistering = true
        registerError = nil
        registrationOutcome = nil
        defer { isRegistering = false }
        do {
            let response = try await authManager.register(
                username: name,
                password: password,
                realName: realNameTrimmed.isEmpty ? nil : realNameTrimmed,
                phone: phoneTrimmed.isEmpty ? nil : phoneTrimmed
            )
            guard !Task.isCancelled else { return }
            guard response.success else {
                registerError = response.message.isEmpty ? "注册失败，请稍后重试" : response.message
                return
            }
            if response.requiresApproval {
                registrationOutcome = RegistrationOutcome(
                    isPendingApproval: true,
                    message: response.message.isEmpty ? "注册成功，请等待管理员审批后登录" : response.message
                )
                return
            }
            // 首位用户已激活：直接用刚注册的账密登录进系统；自动登录失败则停在结果页提示手动登录。
            await login(username: name, password: password)
            guard user == nil else { return }
            let detail = loginError ?? (response.message.isEmpty ? "账号已激活，请返回登录页使用新账号登录。" : response.message)
            registrationOutcome = RegistrationOutcome(isPendingApproval: false, message: detail)
            loginError = nil
        } catch is CancellationError {
            return
        } catch {
            needsAccessVerification = (error as? FachuanAPIError) == .accessVerificationRequired
            registerError = MenuBarErrorMessage.message(for: error)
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

    private func detachAccount() {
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

    func logout() async {
        webLogout()
        await signingOut?.value
    }

    func webLogout() {
        detachAccount()
        leaveRegistration()
        clearPendingOpenEvents()
        guard let authManager else { return }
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

    /// 设置页显式请求系统通知授权（走注入 sink，授权结束后由设置页刷新三态回显）。
    func requestNotificationPermission() async {
        await notificationSink.requestAuthorization()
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

    /// `fachuan://` 与 LaunchServices `file://` 外部唤起入口：只做导航或带入附件，不直接审批、删除或写回。
    /// 未登录 / 尚未就绪时先入队，`attach` 成功后补消费；解析与校验交给 `FachuanDeepLink`。
    func handleOpenURL(_ url: URL) {
        enqueueOpenURLs([url])
    }

    func enqueueOpenURLs(_ urls: [URL]) {
        let files = urls.filter(\.isFileURL)
        let links = urls.filter { !$0.isFileURL }
        for link in links {
            guard let destination = FachuanDeepLink.parse(link) else { continue }
            enqueueOpenEvent(.destination(destination))
        }
        guard !files.isEmpty else { return }
        Task.detached(priority: .userInitiated) {
            let intake = AttachmentIntake.load(from: files)
            await MainActor.run { [weak self] in
                self?.acceptAttachmentIntake(intake)
            }
        }
    }

    private var isReadyForOpenEvents: Bool {
        user != nil && store != nil && monitorAccountID != nil
    }

    private func enqueueOpenEvent(_ event: PendingOpenEvent) {
        guard isReadyForOpenEvents else {
            pendingOpenEvents.append(event)
            return
        }
        consume(event)
    }

    private func acceptAttachmentIntake(_ intake: AttachmentIntake.Result) {
        if !intake.rejected.isEmpty {
            attachmentRejectionNotice = intake.rejected.joined(separator: "；")
        }
        guard !intake.loaded.isEmpty else { return }
        enqueueOpenEvent(.attachments(intake.loaded))
    }

    private func consume(_ event: PendingOpenEvent) {
        switch event {
        case .attachments(let attachments):
            ingestEcosystemAttachments(attachments)
        case .destination(let destination):
            consume(destination)
        }
    }

    private func consume(_ destination: FachuanDeepLink.Destination) {
        switch destination {
        case .taskCenter:
            requestedTab = (UUID(), true)
            requestedOpenTaskCenter = UUID()
        case .session(let sessionId):
            guard let accountID = monitorAccountID else { return }
            handleNotificationTap(userInfo: ["sessionId": sessionId, "accountID": accountID])
        case .caseDetail(let id):
            openInWeb(path: "/cases/\(id)")
        case .contractDetail(let id):
            // 前端合同/项目详情规范路由是 `/projects/:id`（`frontend/src/app/paths.ts`）。
            openInWeb(path: "/projects/\(id)")
        case .web(let path):
            openInWeb(path: path)
        case .wechatIntake:
            requestedTab = (UUID(), true)
            requestedOpenTaskCenter = UUID()
        case .newChat:
            requestedTab = (UUID(), true)
            store?.startDraft(scope: .chat)
        case .shareIntake(let batchID):
            guard let batch = AppGroupHandoff.consumeBatch(batchID: batchID) else { return }
            requestedTab = (UUID(), true)
            if !batch.attachments.isEmpty {
                ingestEcosystemAttachments(batch.attachments)
            }
            if let text = batch.text, !text.isEmpty {
                ingestEcosystemPrompt(text, autoSend: false)
            }
        }
    }

    private func drainPendingOpenEvents() {
        guard isReadyForOpenEvents, !pendingOpenEvents.isEmpty else { return }
        let events = pendingOpenEvents
        pendingOpenEvents.removeAll()
        for event in events { consume(event) }
    }

    private func clearPendingOpenEvents() {
        pendingOpenEvents.removeAll()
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
        NSApp?.activate()
        #endif
    }

    /// 供 Share Extension / macOS Services / Dock 拖入带入受检附件；未登录时入队，登录后补消费。
    func ingestEcosystemAttachments(_ attachments: [OutgoingAttachment]) {
        guard !attachments.isEmpty else { return }
        guard let store else {
            enqueueOpenEvent(.attachments(attachments))
            return
        }
        store.addAttachments(attachments, for: store.draftOwner)
        requestedTab = (UUID(), true)
        #if os(macOS)
        NSApp?.activate()
        #endif
    }

    func clearOfflineCache() async {
        if let account = currentAccount {
            await cacheStore.clear(for: account)
        }
        await store?.clearOfflineCache()
    }

    /// 系统锁屏/解锁的唯一内存态处理：通知回调与壳层单测共用，测试不再广播系统通知。
    func applyMacScreenLockState(_ locked: Bool) {
        #if os(macOS)
        isScreenLocked = locked
        #endif
        guard locked else { return }
        menuBarStore?.clearSensitiveContentForPrivacyShield()
        biometricLock.noteBackgrounded(enabled: settings.biometricLockEnabled, immediateLock: true)
        evictSensitiveMemoryKeys()
    }

    /// 屏锁 / 切后台 / 生物识别锁生效时驱逐内存里的对称密钥（缓存 + 草稿）。
    /// 磁盘密文与 Keychain 项保留，解锁后读写按需重取；仅在确实会要求重新解锁（生物识别锁或
    /// 切后台遮罩）时生效，避免普通切窗多一次 Keychain 读取。
    func evictSensitiveMemoryKeys() {
        guard settings.biometricLockEnabled || settings.lockOnInactive else { return }
        if let account = currentAccount {
            Task { [cacheStore] in await cacheStore.evictKey(for: account) }
        }
        (activeDraftStorage as? ProtectedDraftStorage)?.evictMemoryKeys()
    }

    /// 账号注销 / 清除本机数据：销毁当前账号的缓存与草稿密文及 Keychain 密钥。
    /// 注意：普通退登保留加密草稿（既有契约：同账号重登恢复草稿），此方法供显式清本机数据路径调用。
    func destroyLocalEncryptedData() async throws {
        guard let account = currentAccount else { return }
        await cacheStore.destroyKey(for: account)
        if let drafts = activeDraftStorage as? ProtectedDraftStorage {
            try drafts.wipe(for: account)
        }
    }

    func spotlightSettingChanged(_ enabled: Bool) {
        guard let accountID = monitorAccountID, let rows = store?.sessions else {
            spotlightIndexer.clearAll()
            return
        }
        spotlightIndexer.sync(sessions: rows, accountID: accountID, enabled: enabled)
    }

    /// 隐私遮罩（系统锁屏 / 切后台遮挡 / 生物识别锁）出现与撤下时同步 Spotlight 域。
    /// 遮罩期间只清当前账号域并拦截后续写回；遮罩真正撤下后才重建。
    func setSpotlightPrivacyShielded(_ shielded: Bool, accountID: String) {
        guard accountID == monitorAccountID else { return }
        if shielded {
            spotlightIndexer.maskForLock(accountID: accountID)
        } else {
            spotlightIndexer.resume(
                sessions: store?.sessions ?? [],
                accountID: accountID,
                enabled: settings.spotlightIndexingEnabled
            )
        }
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

    /// 更新检查返回三态结果（不再压成 String），设置页据此区分「已是最新 / 有新版」与「失败 + 重试」。
    func checkForUpdates(currentVersion: String) async -> AppUpdateCheckResult {
        let feedURL = webURL.appending(path: "releases/apple-appcast.json")
        let checker = AppUpdateChecker(feedURL: feedURL, session: session)
        return await checker.check(currentVersion: currentVersion)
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
        guard let credentials, let currentAccount, let apiURL else { return nil }
        let api = LiveCopilotAPI(baseURL: apiURL, tokenStore: credentials, session: session, monitor: networkMonitor)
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
        // 高对比度开关开启时保留 .accessibilityHighContrast* 变体，不写死 .aqua / .darkAqua。
        let highContrast = NSWorkspace.shared.accessibilityDisplayShouldIncreaseContrast
        let name = FachuanSystemAppearance.name(for: settings.appearance, increaseContrast: highContrast)
        NSApp.appearance = name.flatMap { NSAppearance(named: $0) }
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
        guard let authManager,
              let pair = try? await authManager.refreshTokens(), epoch == loginEpoch else { return nil }
        tokens = (pair.access, pair.refresh)
        return tokens
    }

    /// Web 可能已换号，不能在旧 Store 上覆盖 user。相同凭据的回声不重建会话。
    func saveWebTokens(access: String, refresh: String) {
        guard !access.isEmpty, !refresh.isEmpty else { return }
        guard let authManager, apiURL != nil else {
            loginError = "服务器地址配置无效，无法使用 Web 登录。请在设置中修正 API 地址后重新启动应用。"
            return
        }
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
