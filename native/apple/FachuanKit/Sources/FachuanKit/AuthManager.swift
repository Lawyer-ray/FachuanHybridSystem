import Foundation

/// 登录、会话恢复与 token 单飞刷新。Keychain 是凭证的落盘处（WebView 桥共用）。
public actor AuthManager: TokenStore {
    private let store: KeychainStore
    private let baseURL: URL
    private let session: URLSession
    private var refreshTask: Task<TokenPair, Error>?
    /// 刷新代际：clear/logout/login 时递增。刷新完成回来若代际已变（会话已登出/换号），
    /// 丢弃结果不落盘——否则会把已登出会话的旧 token 写回钥匙串（把登出「复活」）。
    private var epoch: Int = 0
    /// 钥匙串不可写时的内存兜底（例如受限测试环境）。
    private var memoryFallback: TokenPair?
    /// token 变化通知（登录 / 刷新 / 登出）——AppModel 用它把新 token 重新注入 WebView。
    private var tokenChangeHandler: (@Sendable (TokenPair?) -> Void)?

    public init(store: KeychainStore, baseURL: URL, session: URLSession = .shared) {
        self.store = store
        self.baseURL = baseURL
        self.session = session
    }

    // MARK: - TokenStore

    public func setTokenChangeHandler(_ handler: (@Sendable (TokenPair?) -> Void)?) {
        tokenChangeHandler = handler
    }

    public func accessToken() async -> String? {
        guard let tokens = currentTokens() else { return nil }
        if Self.isExpired(tokens.access) {
            guard let refreshed = try? await refreshTokens() else { return nil }
            return refreshed.access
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
        tokenChangeHandler?(tokens)
    }

    public func clear() async {
        epoch &+= 1
        refreshTask?.cancel()
        refreshTask = nil
        memoryFallback = nil
        store.clear()
        tokenChangeHandler?(nil)
    }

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

    public func restoreSession() async -> LawyerUser? {
        let restoring = epoch
        guard let tokens = currentTokens() else { return nil }
        let access: String
        if Self.isExpired(tokens.access) || tokens.access.isEmpty {
            guard !tokens.refresh.isEmpty, let refreshed = try? await refreshTokens() else { return nil }
            access = refreshed.access
        } else {
            access = tokens.access
        }
        guard !access.isEmpty else { return nil }
        do {
            let user: LawyerUser = try await Self.sendJSON(
                baseURL: baseURL,
                session: session,
                method: "GET",
                path: "organization/me",
                bodyData: nil,
                accessToken: access
            )
            return epoch == restoring ? user : nil
        } catch let error as FachuanAPIError where error == .unauthorized {
            // 旧身份的 401 不能刷新或清除后来登录的账号。
            guard epoch == restoring else { return nil }
            guard let refreshed = try? await refreshTokens() else {
                if epoch == restoring { await clear() }
                return nil
            }
            if let user: LawyerUser = try? await Self.sendJSON(
                baseURL: baseURL,
                session: session,
                method: "GET",
                path: "organization/me",
                bodyData: nil,
                accessToken: refreshed.access
            ) {
                return epoch == restoring ? user : nil
            }
            if epoch == restoring { await clear() }
            return nil
        } catch {
            return nil
        }
    }

    public func logout() async {
        epoch &+= 1
        refreshTask?.cancel()
        refreshTask = nil
        memoryFallback = nil
        store.clear()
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
        } catch {
            memoryFallback = tokens
        }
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
