import Foundation
import FachuanKit
import FachuanKitUI

extension AppModel {
    // MARK: - Auth lifecycle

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

    // MARK: - Multi-window store ownership

    /// 校验某个 Store 是否仍归属当前有效登录代次（主窗口 Store 或当前账号派生的辅助窗口 Store）。
    /// 纯只读：可能被 SwiftUI body 求值调用，绝不能在此清理/修改任何状态（MAC-R1-001）。
    func isOwnedStore(_ candidate: CopilotStore) -> Bool {
        if store === candidate { return true }
        return secondaryStores.contains { $0.value === candidate }
    }

    /// D4 多窗口支持：为额外窗口创建独立的 `CopilotStore`（独立会话选择/草稿代次），
    /// 共享同一账号命名空间、`LoginCredentials` 与应用级 `TaskMonitor`。
    /// 持久化遵循单写者原则：主窗口 `store` 独占 `ProtectedDraftStorage`，辅助窗口草稿仅驻留内存，
    /// 杜绝两窗口各自 flush 覆盖磁盘加密草稿档案。
    func makeSecondaryWindowStore() -> CopilotStore? {
        guard let credentials, let currentAccount, let apiURL else { return nil }
        // 已关闭副窗口的弱引用只在创建/销毁路径清理，不在 body 读取路径清理。
        secondaryStores.removeAll { $0.value == nil }
        let api = LiveCopilotAPI(baseURL: apiURL, tokenStore: credentials, session: session, monitor: networkMonitor)
        let secondary = CopilotStore(
            api: api,
            account: currentAccount,
            storage: nil
        )
        secondaryStores.append(WeakStoreBox(secondary))
        if let monitor = taskMonitor {
            wire(store: secondary, monitor: monitor, account: currentAccount, epoch: loginEpoch)
        }
        Task { @MainActor in
            // 与主窗口 bootstrap 同口径：三路互不依赖，并行发起（QUALITY §0 #4）。
            async let backends: Void = secondary.loadBackends()
            async let sessions: Void = secondary.loadSessions()
            async let scopes: Void = secondary.loadScopeOptions()
            _ = await (backends, sessions, scopes)
        }
        return secondary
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
}
