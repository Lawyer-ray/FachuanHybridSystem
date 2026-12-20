import Foundation
import Observation
import WebKit
import FachuanKit
#if os(macOS)
import AppKit
#endif

/// 应用级模型：登录态（AuthManager）、Bot 会话状态（CopilotStore）与 Web Tab 共用的 token 读取。
///
/// **Token 单点**：只有 `AuthManager` 调 `/token/refresh`（后端 refresh 轮换 + 黑名单）。
/// WebView 里的前端把刷新请求经 `nativeAuth` 桥交给原生（`refreshHandler`），
/// 原生刷新完成后经 `AuthManager.setTokenChangeHandler` 回调这里更新 `tokens`，
/// 再由 WebTabView 重新注入 localStorage。
@MainActor
@Observable
final class AppModel {
    let settings: SettingsStore
    // 一次运行使用固定的服务对，避免修改设置的过程中把凭证发到另一台服务器。
    let apiURL: URL
    let webURL: URL
    let session: URLSession
    let webDataStore = WKWebsiteDataStore.nonPersistent()
    var needsAccessVerification = false
    private let authManager: AuthManager

    private(set) var user: LawyerUser?
    private(set) var store: CopilotStore?
    private(set) var isRestoring = true
    /// WebView 注入用的最新 token（来源：Keychain / AuthManager 回调）。
    private(set) var tokens: (access: String, refresh: String)?
    var isLoggingIn = false
    var loginError: String?

    init(settings: SettingsStore) {
        self.settings = settings
        apiURL = settings.apiBaseURLValue
        webURL = settings.webURLValue
        session = URLSession(configuration: .ephemeral)
        // 保留正式站既有钥匙串；本机开发和其他部署不得复用正式站的 JWT。
        let account = apiURL.absoluteString == "https://app.xlaw.top/api/v1"
            ? KeychainStore.defaultAccount : "tokens:\(apiURL.absoluteString)"
        authManager = AuthManager(store: KeychainStore(account: account), baseURL: apiURL, session: session)
    }

    // MARK: - Session lifecycle

    func restore() async {
        guard isRestoring else { return }
        await authManager.setTokenChangeHandler { [weak self] pair in
            Task { @MainActor in
                self?.tokens = pair.map { (access: $0.access, refresh: $0.refresh) }
            }
        }
        let restored = await authManager.restoreSession()
        user = restored
        if restored != nil {
            await refreshTokensFromKeychain()
            makeStore()
        }
        isRestoring = false
    }

    func login(username: String, password: String) async {
        guard !isLoggingIn else { return }
        isLoggingIn = true
        loginError = nil
        defer { isLoggingIn = false }
        do {
            let loggedIn = try await authManager.login(username: username, password: password)
            user = loggedIn
            await refreshTokensFromKeychain()
            makeStore()
        } catch {
            needsAccessVerification = (error as? FachuanAPIError) == .accessVerificationRequired
            loginError = Self.describe(error)
        }
    }

    func logout() async {
        await authManager.logout()
        user = nil
        store = nil
        tokens = nil
    }

    // MARK: - Shell settings

    /// 上次打开的会话 id（存在 `SettingsStore`，重启后恢复）。
    var lastSessionId: String? {
        get { settings.lastSessionId }
        set { settings.lastSessionId = newValue }
    }

    /// 主会话在 BotTabView 选会话后调用：切会话并记住它（重启后恢复这个会话）。
    func selectSession(_ id: String) async {
        guard let store else { return }
        await store.selectSession(id)
        settings.lastSessionId = id
    }

    /// 任务完成等需要提醒时发本地通知；设置里关了「系统通知」就静默。
    func postNotification(title: String, body: String) {
        guard settings.notificationsEnabled else { return }
        NotificationCenterBridge.post(title: title, body: body)
    }

    /// 把设置里的外观选择落到 App 级（`NSApp.appearance`）。
    /// iOS 无此概念：SwiftUI 侧靠 `.preferredColorScheme` 应用，所以这里空操作。
    func applyAppearance() {
        #if os(macOS)
        switch settings.appearance {
        case "light":
            NSApp.appearance = NSAppearance(named: .aqua)
        case "dark":
            NSApp.appearance = NSAppearance(named: .darkAqua)
        default:
            NSApp.appearance = nil
        }
        #endif
    }

    /// 供 WebTab 的 refreshHandler 调用：走 AuthManager 的单飞刷新（唯一刷新方）。
    func refreshTokensForWeb() async -> (access: String, refresh: String)? {
        guard let pair = try? await authManager.refreshTokens() else { return nil }
        let value = (access: pair.access, refresh: pair.refresh)
        tokens = value
        return value
    }

    private func refreshTokensFromKeychain() async {
        if let access = await authManager.accessToken(),
           let refresh = await authManager.refreshToken(),
           !access.isEmpty, !refresh.isEmpty {
            tokens = (access: access, refresh: refresh)
        } else {
            tokens = nil
        }
    }

    // MARK: - Bot store

    private func makeStore() {
        let api = LiveCopilotAPI(baseURL: apiURL, tokenStore: authManager, session: session)
        let created = CopilotStore(api: api)
        store = created
        Task { [weak self] in
            await created.loadBackends()
            await created.loadSessions()
            await created.loadScopeOptions()
            if created.currentSessionId == nil {
                // 先回上次的会话，不在了（或没存过）再回落第一条。
                let preferred = self?.settings.lastSessionId
                if let preferred, created.sessions.contains(where: { $0.sessionId == preferred }) {
                    await created.selectSession(preferred)
                } else if let first = created.sessions.first {
                    await created.selectSession(first.sessionId)
                }
            }
            // 只在真的选中了会话时记住它：会话列表拉取失败（空列表）不能把存过的值抹掉。
            if let current = created.currentSessionId {
                self?.settings.lastSessionId = current
            }
        }
    }

    // MARK: - WebView bridge

    /// Web Tab 登录成功（nativeAuth 桥 tokenUpdate）：把 token 写进 Keychain **并**
    /// 拉 /organization/me + 建 store —— 否则 Bot Tab 仍 user == nil，再要求登录一次。
    func saveWebTokens(access: String, refresh: String) {
        tokens = (access: access, refresh: refresh)
        Task { [weak self, authManager] in
            await authManager.save(tokens: TokenPair(access: access, refresh: refresh))
            if let me = await authManager.restoreSession() {
                await MainActor.run {
                    guard let self else { return }
                    self.user = me
                    if self.store == nil { self.makeStore() }
                }
            }
        }
    }

    func webLogout() {
        user = nil
        store = nil
        tokens = nil
        Task { [authManager] in
            await authManager.logout()
        }
    }

    /// 登录态变化时（Web 侧 refresh 成功）刷新 user 与 store 的引用
    func ensureStoreIfNeeded() {
        if user != nil && store == nil { makeStore() }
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
