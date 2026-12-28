import CryptoKit
import Foundation

/// 冷启动恢复登录态的三态结果（MAC-R1 P1-2）。
///
/// - `authenticated`：`/organization/me` 已确认在线身份（或 401 刷新后重试确认），并已刷新身份缓存。
/// - `offline`：传输/超时/服务端暂不可用等**可恢复**失败——保留 token 与身份缓存，允许进入离线只读壳。
/// - `unauthenticated`：凭证缺失，或 refresh / `/organization/me` 被 401 拒绝——token 与身份缓存已清，回登录页。
/// - `accessVerificationRequired`：被 Cloudflare Access 拦到登录页——凭证保留，提示用户在 Web 完成访问验证。
public enum AuthRestoreOutcome: Equatable, Sendable {
    case authenticated(LawyerUser)
    case offline(cachedUser: LawyerUser?)
    case unauthenticated
    case accessVerificationRequired
}

/// 登录、会话恢复与 token 单飞刷新。Keychain 是凭证的落盘处（WebView 桥共用）。
public actor AuthManager: TokenStore {
    private let store: KeychainStore
    /// 离线恢复用的最小身份缓存（与 token 同 service、按 apiURL 独立 account；与 token 命名空间隔离）。
    private let identityStore: KeychainStore
    private let baseURL: URL
    private let session: URLSession
    /// 身份缓存记录的标记：避开 `TokenPair` 的 `access/refresh` 语义歧义。
    private static let cachedIdentityMarker = "fachuan.identity.v1"
    private var refreshTask: Task<TokenPair, Error>?
    /// 刷新代际：clear/logout/login 时递增。刷新完成回来若代际已变（会话已登出/换号），
    /// 丢弃结果不落盘——否则会把已登出会话的旧 token 写回钥匙串（把登出「复活」）。
    private var epoch: Int = 0
    /// 钥匙串不可写时的内存兜底（例如受限测试环境）。
    private var memoryFallback: TokenPair?
    /// token 变化通知（登录 / 刷新 / 登出）——AppModel 用它把新 token 重新注入 WebView。
    private var tokenChangeHandler: (@Sendable (TokenPair?) -> Void)?

    public init(
        store: KeychainStore,
        baseURL: URL,
        session: URLSession = .shared,
        identityStore: KeychainStore? = nil
    ) {
        self.store = store
        self.baseURL = baseURL
        self.session = session
        if let identityStore {
            self.identityStore = identityStore
        } else {
            self.identityStore = KeychainStore(
                service: store.service,
                account: DeploymentIdentity.cachedIdentityKeychainAccount(for: baseURL),
                useDataProtectionKeychain: store.useDataProtectionKeychain
            )
        }
    }

    // MARK: - TokenStore

    public func setTokenChangeHandler(_ handler: (@Sendable (TokenPair?) -> Void)?) {
        tokenChangeHandler = handler
    }

    public func accessToken() async -> String? {
        guard let tokens = currentTokens() else { return nil }
        if Self.isExpired(tokens.access) {
            do {
                return try await refreshTokens().access
            } catch let error as FachuanAPIError where error == .unauthorized || error == .cancelled {
                return nil
            } catch is CancellationError {
                return nil
            } catch {
                // 离线/超时/5xx：保留 token；把可能过期的 access 交给上层请求，
                // 由真实传输失败（或联网后的 401 → 刷新）分类，而不是误报为未登录。
                return tokens.access.isEmpty ? nil : tokens.access
            }
        }
        return tokens.access
    }

    public func refreshToken() async -> String? {
        currentTokens()?.refresh
    }

    public func save(tokens: TokenPair) async {
        epoch &+= 1
        refreshTask?.cancel()
        refreshTask = nil
        persist(tokens)
        // 新一组凭据在拿到 /organization/me 之前身份未知：先清掉旧账号的离线身份，避免错配。
        clearCachedUser()
        tokenChangeHandler?(tokens)
    }

    public func clear() async {
        epoch &+= 1
        refreshTask?.cancel()
        refreshTask = nil
        memoryFallback = nil
        store.clear(); FileProviderTokenMirror.clear(apiURL: baseURL)
        clearCachedUser()
        tokenChangeHandler?(nil)
    }

    // MARK: - Cached identity (offline restore)

    /// 读取上次在线确认过的账号身份（离线冷启动用）；没有或无效时返回 nil。
    public func loadCachedUser() async -> LawyerUser? { cachedUserSnapshot() }

    /// 写入账号身份缓存；id 缺失/非正或停用账号会清掉旧缓存（不落盘）。
    public func saveCachedUser(_ user: LawyerUser) async { storeCachedUser(user) }

    /// 当前存储的 token 原样返回（**不触发刷新/网络**）；离线只读壳构造凭据时使用。
    public func storedTokens() async -> TokenPair? { currentTokens() }

    // MARK: - Session lifecycle

    public func login(username: String, password: String) async throws -> LawyerUser {
        struct LoginBody: Encodable {
            let username: String
            let password: String
        }
        let loginEpoch = epoch
        let response: LoginResponse = try await Self.sendJSON(
            baseURL: baseURL,
            session: session,
            method: "POST",
            path: "token/pair",
            bodyData: try Self.encode(LoginBody(username: username, password: password)),
            accessToken: nil
        )
        guard epoch == loginEpoch, !Task.isCancelled else { throw CancellationError() }
        guard !response.access.isEmpty, !response.refresh.isEmpty else {
            throw FachuanAPIError.invalidResponse
        }
        epoch &+= 1
        refreshTask?.cancel()
        refreshTask = nil
        let pair = TokenPair(access: response.access, refresh: response.refresh)
        persist(pair)
        clearCachedUser()
        tokenChangeHandler?(pair)

        let profileEpoch = epoch
        let user: LawyerUser
        do {
            user = try await Self.sendJSON(
                baseURL: baseURL,
                session: session,
                method: "GET",
                path: "organization/me",
                bodyData: nil,
                accessToken: response.access
            )
        } catch is CancellationError {
            throw CancellationError()
        } catch {
            // 拉 /organization/me 失败时只允许临时内存草稿，不猜测账号 ID。
            user = LawyerUser(username: response.username ?? username)
        }
        guard profileEpoch == epoch, !Task.isCancelled else { throw CancellationError() }
        storeCachedUser(user)
        return user
    }

    /// 注册账号（`POST /organization/register`，匿名接口，后端 AUTH 限流）。
    ///
    /// 不写 Keychain、不触发 token 回调：注册只负责建号。首位用户（`requiresApproval=false`）
    /// 由上层接着调 `login` 进入系统；后续用户停在待审批。
    public func register(
        username: String,
        password: String,
        realName: String? = nil,
        phone: String? = nil
    ) async throws -> RegisterResponse {
        struct RegisterBody: Encodable {
            let username: String
            let password: String
            let realName: String?
            let phone: String?
        }
        let body = RegisterBody(username: username, password: password, realName: realName, phone: phone)
        return try await Self.sendJSON(
            baseURL: baseURL,
            session: session,
            method: "POST",
            path: "organization/register",
            bodyData: try Self.encode(body),
            accessToken: nil
        )
    }

    /// 兼容旧接口：只在在线确认身份时返回用户；离线（`.offline`）与未登录返回 nil。
    public func restoreSession() async -> LawyerUser? {
        if case .authenticated(let user) = await restoreSessionOutcome() { return user }
        return nil
    }

    /// 区分三态恢复：401/refresh 被拒才清凭证并回登录；传输/超时/5xx 保留 token 与缓存身份。
    public func restoreSessionOutcome() async -> AuthRestoreOutcome {
        let restoring = epoch
        guard let tokens = currentTokens() else {
            // 凭证已不在：清掉残留身份，避免把旧 PII 留在钥匙串里。
            clearCachedUser()
            return .unauthenticated
        }
        let access: String
        if Self.isExpired(tokens.access) || tokens.access.isEmpty {
            guard !tokens.refresh.isEmpty else {
                await clear()
                return .unauthenticated
            }
            do {
                access = try await refreshTokens().access
            } catch {
                guard epoch == restoring else { return .unauthenticated }
                if let apiError = error as? FachuanAPIError, apiError == .unauthorized {
                    // refreshTokens 已清 token/身份；再 clear() 统一代际与回调通知。
                    await clear()
                    return .unauthenticated
                }
                return Self.transientRestoreOutcome(error, cachedUser: cachedUserSnapshot())
            }
        } else {
            access = tokens.access
        }
        guard !access.isEmpty else { return .unauthenticated }
        return await restoreProfile(access: access, restoring: restoring, allowRefreshOn401: true)
    }

    private func restoreProfile(
        access: String,
        restoring: Int,
        allowRefreshOn401: Bool
    ) async -> AuthRestoreOutcome {
        do {
            let user: LawyerUser = try await Self.sendJSON(
                baseURL: baseURL,
                session: session,
                method: "GET",
                path: "organization/me",
                bodyData: nil,
                accessToken: access
            )
            guard epoch == restoring else { return .unauthenticated }
            storeCachedUser(user)
            return .authenticated(user)
        } catch let error as FachuanAPIError where error == .unauthorized {
            // 旧身份的 401 不能刷新或清除后来登录的账号。
            guard epoch == restoring else { return .unauthenticated }
            guard allowRefreshOn401 else {
                await clear()
                return .unauthenticated
            }
            let refreshed: TokenPair
            do {
                refreshed = try await refreshTokens()
            } catch {
                guard epoch == restoring else { return .unauthenticated }
                if let apiError = error as? FachuanAPIError, apiError == .unauthorized {
                    // refresh 被轮换/黑名单/停用拒绝：refreshTokens 已清 token/身份，这里统一代际与回调。
                    await clear()
                    return .unauthenticated
                }
                // 刷新失败是离线/超时/5xx：保留 token，不得清凭证或回登录页。
                return Self.transientRestoreOutcome(error, cachedUser: cachedUserSnapshot())
            }
            guard epoch == restoring else { return .unauthenticated }
            return await restoreProfile(
                access: refreshed.access,
                restoring: restoring,
                allowRefreshOn401: false
            )
        } catch {
            guard epoch == restoring else { return .unauthenticated }
            return Self.transientRestoreOutcome(error, cachedUser: cachedUserSnapshot())
        }
    }

    /// 可恢复失败（传输/超时/5xx/无法解析）→ `.offline(cachedUser)`；
    /// 401/取消不进入离线壳；Cloudflare 访问验证要求单列（保留 token，引导 Web 验证）。
    private static func transientRestoreOutcome(_ error: Error, cachedUser: LawyerUser?) -> AuthRestoreOutcome {
        if error is CancellationError { return .unauthenticated }
        if let apiError = error as? FachuanAPIError {
            switch apiError {
            case .unauthorized, .cancelled:
                return .unauthenticated
            case .accessVerificationRequired:
                return .accessVerificationRequired
            default:
                return .offline(cachedUser: cachedUser)
            }
        }
        if let urlError = error as? URLError, urlError.code == .cancelled { return .unauthenticated }
        return .offline(cachedUser: cachedUser)
    }

    public func logout() async {
        epoch &+= 1
        refreshTask?.cancel()
        refreshTask = nil
        memoryFallback = nil
        store.clear(); FileProviderTokenMirror.clear(apiURL: baseURL)
        clearCachedUser()
        tokenChangeHandler?(nil)
    }

    // MARK: - Single-flight refresh

    public func refreshTokens() async throws -> TokenPair {
        if let inFlight = refreshTask {
            let joinEpoch = epoch
            let pair = try await inFlight.value
            if epoch == joinEpoch { return pair }
            // join 期间换了账号/登出：不能用旧账号的 pair
            throw FachuanAPIError.cancelled
        }
        guard let current = currentTokens(), !current.refresh.isEmpty else {
            throw FachuanAPIError.unauthorized
        }

        let refreshValue = current.refresh
        let startEpoch = epoch
        let baseURL = self.baseURL
        let session = self.session
        let task = Task<TokenPair, Error> {
            try await Self.requestRefresh(baseURL: baseURL, session: session, refresh: refreshValue)
        }
        refreshTask = task

        do {
            let pair = try await task.value
            if epoch == startEpoch {
                refreshTask = nil
                persist(pair)
                tokenChangeHandler?(pair)
                return pair
            }
            // 期间发生了 logout/clear/login：只把结果交回调用方，不落盘
            throw FachuanAPIError.cancelled
        } catch {
            // 旧账号的任务不得清除新账号已经启动的单飞刷新。
            if epoch == startEpoch {
                refreshTask = nil
                if let apiError = error as? FachuanAPIError, apiError == .unauthorized {
                    // refresh 被轮换/黑名单拒绝：只有「当前存的 refresh 仍是失败的那把」才清，
                    // 避免把另一条路径刚写入的新 pair 误清。
                    if currentTokens()?.refresh == refreshValue {
                        memoryFallback = nil
                        store.clear()
                        clearCachedUser()
                        tokenChangeHandler?(nil)
                    }
                }
            }
            throw error
        }
    }

    // MARK: - Storage helpers

    private func currentTokens() -> TokenPair? {
        // memoryFallback 只在「刚写钥匙串失败」时存在，此时它比钥匙串里的旧值更新，
        // 必须优先返回（否则会用旧 refresh 去刷，已被轮换拉黑 → 401 → 清凭证）。
        if let memoryFallback { return memoryFallback }
        return store.load()
    }

    private func persist(_ tokens: TokenPair) {
        do {
            try store.save(tokens)
            memoryFallback = nil
        } catch { memoryFallback = tokens }
        // MAC-09：仅把 Access Token 镜像到 FileProvider 共享钥匙串组（绝不写 Refresh Token）。
        FileProviderTokenMirror.write(accessToken: tokens.access, apiURL: baseURL)
    }

    private func cachedUserSnapshot() -> LawyerUser? {
        guard DeploymentIdentity(apiURL: baseURL) != nil,
              let pair = identityStore.load(),
              pair.refresh == Self.cachedIdentityMarker,
              let data = Data(base64Encoded: pair.access),
              let user = try? FachuanJSON.decoder().decode(LawyerUser.self, from: data),
              let id = user.id, id > 0,
              user.isActive != false else { return nil }
        return user
    }

    private func storeCachedUser(_ user: LawyerUser) {
        // 仅有效的持久部署可缓存身份（与 AccountNamespace.isPersistent 同口径）；无效 URL fail-closed。
        guard DeploymentIdentity(apiURL: baseURL) != nil,
              let id = user.id, id > 0, user.isActive != false,
              let data = try? FachuanJSON.encoder().encode(user) else {
            // 临时身份（id 缺失）或停用账号不得进入离线恢复；清掉旧缓存避免错配。
            clearCachedUser()
            return
        }
        let pair = TokenPair(access: data.base64EncodedString(), refresh: Self.cachedIdentityMarker)
        do {
            try identityStore.save(pair)
        } catch {
            // 身份缓存是离线增强，写失败不能阻塞登录；清掉可能过期的旧项。
            identityStore.clear()
        }
    }

    private func clearCachedUser() {
        identityStore.clear()
    }

    // MARK: - JWT expiry

    /// 提前 30 秒视为过期，避免请求发出瞬间失效。
    static func isExpired(_ token: String, now: Date = Date()) -> Bool {
        // 解析不出 exp（非 JWT / 损坏）按「未知」处理不主动刷新，由 401 兜底
        // （APIClient / SSE / restoreSession 的 401 → refresh → 重放一次）。
        guard let exp = expiration(of: token) else { return false }
        return now.timeIntervalSince1970 + 30 >= exp
    }

    static func expiration(of token: String) -> Double? {
        let parts = token.split(separator: ".", omittingEmptySubsequences: false)
        guard parts.count >= 2 else { return nil }
        var payload = String(parts[1])
            .replacingOccurrences(of: "-", with: "+")
            .replacingOccurrences(of: "_", with: "/")
        let remainder = payload.count % 4
        if remainder > 0 {
            payload += String(repeating: "=", count: 4 - remainder)
        }
        guard let data = Data(base64Encoded: payload),
              let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let exp = object["exp"] as? NSNumber else {
            return nil
        }
        return exp.doubleValue
    }

    // MARK: - HTTP helpers

    private static func encode<B: Encodable>(_ body: B) throws -> Data {
        do {
            return try FachuanJSON.encoder().encode(body)
        } catch {
            throw FachuanAPIError.decoding("请求体编码失败：\(error.localizedDescription)")
        }
    }

    private static func requestRefresh(
        baseURL: URL,
        session: URLSession,
        refresh: String
    ) async throws -> TokenPair {
        struct RefreshBody: Encodable {
            let refresh: String
        }
        let bodyData = try encode(RefreshBody(refresh: refresh))
        let response: TokenRefreshResponse = try await sendJSON(
            baseURL: baseURL,
            session: session,
            method: "POST",
            path: "token/refresh",
            bodyData: bodyData,
            accessToken: nil
        )
        guard let access = response.access, !access.isEmpty else {
            throw FachuanAPIError.unauthorized
        }
        return TokenPair(access: access, refresh: response.refresh ?? refresh)
    }

    private static func sendJSON<T: Decodable>(
        baseURL: URL,
        session: URLSession,
        method: String,
        path: String,
        bodyData: Data?,
        accessToken: String?
    ) async throws -> T {
        var request = URLRequest(url: FachuanEndpoint.url(baseURL: baseURL, path: path))
        request.httpMethod = method
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        if let bodyData {
            request.httpBody = bodyData
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        if let accessToken, !accessToken.isEmpty {
            request.setValue("Bearer \(accessToken)", forHTTPHeaderField: "Authorization")
        }

        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await session.data(for: request, delegate: AuthRedirectPolicy())
        } catch is CancellationError {
            throw CancellationError()
        } catch let error as URLError where error.code == .cancelled {
            throw CancellationError()
        } catch let error as URLError {
            throw FachuanAPIError.network(error.localizedDescription)
        } catch {
            throw FachuanAPIError.network(error.localizedDescription)
        }

        guard let http = response as? HTTPURLResponse else {
            throw FachuanAPIError.invalidResponse
        }
        if (300..<400).contains(http.statusCode),
           let location = http.value(forHTTPHeaderField: "Location"),
           let target = URL(string: location, relativeTo: baseURL),
           OriginPolicy.isAccessLogin(target, for: baseURL) {
            throw FachuanAPIError.accessVerificationRequired
        }
        if http.statusCode == 401 {
            throw FachuanAPIError.unauthorized
        }
        guard (200..<300).contains(http.statusCode) else {
            throw FachuanAPIError.http(
                status: http.statusCode,
                body: String(decoding: data.prefix(2000), as: UTF8.self)
            )
        }
        guard http.mimeType != "text/html" else { throw FachuanAPIError.invalidResponse }
        do {
            return try FachuanJSON.decoder().decode(T.self, from: data)
        } catch {
            throw FachuanAPIError.invalidResponse
        }
    }
}

extension DeploymentIdentity {
    /// 离线身份缓存的钥匙串 account：与 token 的 `tokens` / `tokens:<key>` 平行且隔离，
    /// 生产变体归一到 `identity`；其它部署 `identity:<key>`；无效 URL fail-closed 用摘要，绝不碰共享项。
    static func cachedIdentityKeychainAccount(for apiURL: URL) -> String {
        guard let deployment = DeploymentIdentity(apiURL: apiURL) else {
            let digest = SHA256.hash(data: Data(apiURL.absoluteString.utf8))
                .map { String(format: "%02x", $0) }
                .joined()
            return "identity:invalid:\(digest)"
        }
        return deployment.isProduction ? "identity" : "identity:\(deployment.key)"
    }
}

/// 认证请求不携带密码、刷新凭证或 Bearer 跟随跳转到其他站点。
private final class AuthRedirectPolicy: NSObject, URLSessionTaskDelegate {
    func urlSession(
        _ session: URLSession,
        task: URLSessionTask,
        willPerformHTTPRedirection response: HTTPURLResponse,
        newRequest request: URLRequest,
        completionHandler: @escaping @Sendable (URLRequest?) -> Void
    ) {
        guard let source = task.originalRequest?.url, let target = request.url,
              let origin = OriginPolicy.key(of: source), origin == OriginPolicy.key(of: target) else {
            completionHandler(nil)
            return
        }
        completionHandler(request)
    }
}
