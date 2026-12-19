import Foundation
import Observation
import FachuanKit

/// 应用级模型：登录态（AuthManager）、Bot 会话状态（CopilotStore）与 Web Tab 共用的 token 读取。
///
/// **Token 单点**：只有 `AuthManager` 调 `/token/refresh`（后端 refresh 轮换 + 黑名单）。
/// WebView 里的前端刷新后经 `nativeAuth` 桥把新 token 写回这里；Bot Tab 的请求走 `APIClient` 自动刷新。
@MainActor
@Observable
final class AppModel {
    let settings: SettingsStore
    private let keychain = KeychainStore()
    private let authManager: AuthManager

    private(set) var user: LawyerUser?
    private(set) var store: CopilotStore?
    private(set) var isRestoring = true
    var isLoggingIn = false
    var loginError: String?

    /// WebView 用来感知原生侧 token 变化（登录后重注 localStorage）。
    private(set) var tokenRevision = 0

    init(settings: SettingsStore) {
        self.settings = settings
        self.authManager = AuthManager(store: keychain, baseURL: settings.apiBaseURLValue)
    }

    // MARK: - Session lifecycle

    func restore() async {
        let restored = await authManager.restoreSession()
        user = restored
        if restored != nil {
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
            tokenRevision += 1
            makeStore()
        } catch {
            loginError = Self.describe(error)
        }
    }

    func logout() async {
        await authManager.logout()
        user = nil
        store = nil
        tokenRevision += 1
    }

    // MARK: - Bot store

    private func makeStore() {
        let api = LiveCopilotAPI(baseURL: settings.apiBaseURLValue, tokenStore: authManager)
        let created = CopilotStore(api: api)
        store = created
        Task { [weak self] in
            await created.loadBackends()
            await created.loadSessions()
            if created.currentSessionId == nil, let first = created.sessions.first {
                await created.selectSession(first.sessionId)
            }
            _ = self
        }
    }

    // MARK: - WebView bridge

    /// WebView 的 `documentStart` 脚本需要同步读 token；Keychain 是唯一来源。
    func currentTokensSync() -> (access: String, refresh: String)? {
        guard let pair = keychain.load() else { return nil }
        return (access: pair.access, refresh: pair.refresh)
    }

    func saveWebTokens(access: String, refresh: String) {
        tokenRevision += 1
        Task { [authManager] in
            await authManager.save(tokens: TokenPair(access: access, refresh: refresh))
        }
    }

    func webLogout() {
        user = nil
        store = nil
        tokenRevision += 1
        Task { [authManager] in
            await authManager.logout()
        }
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
