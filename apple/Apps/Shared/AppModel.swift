import Foundation
import Observation
import FachuanKit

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
    private let keychain = KeychainStore()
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
        self.authManager = AuthManager(store: keychain, baseURL: settings.apiBaseURLValue)
        Task { [weak self, authManager] in
            await authManager.setTokenChangeHandler { [weak self] pair in
                Task { @MainActor in
                    self?.tokens = pair.map { (access: $0.access, refresh: $0.refresh) }
                }
            }
            await self?.restore()
        }
    }

    // MARK: - Session lifecycle

    func restore() async {
        let stored = await authManager.accessToken() != nil
        guard stored else {
            user = nil
            tokens = nil
            isRestoring = false
            return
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
            loginError = Self.describe(error)
        }
    }

    func logout() async {
        await authManager.logout()
        user = nil
        store = nil
        tokens = nil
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
        let api = LiveCopilotAPI(baseURL: settings.apiBaseURLValue, tokenStore: authManager)
        let created = CopilotStore(api: api)
        store = created
        Task { [weak self] in
            await created.loadBackends()
            await created.loadSessions()
            await created.loadScopeOptions()
            if created.currentSessionId == nil, let first = created.sessions.first {
                await created.selectSession(first.sessionId)
            }
            _ = self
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
