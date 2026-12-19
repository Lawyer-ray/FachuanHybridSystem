import Foundation

/// 登录、会话恢复与 token 单飞刷新。Keychain 是凭证的落盘处（WebView 桥共用）。
public actor AuthManager: TokenStore {
    private let store: KeychainStore
    private let baseURL: URL
    private let session: URLSession
    private var refreshTask: Task<TokenPair, Error>?
    /// 钥匙串不可写时的内存兜底（例如受限测试环境）。
    private var memoryFallback: TokenPair?

    public init(store: KeychainStore, baseURL: URL, session: URLSession = .shared) {
        self.store = store
        self.baseURL = baseURL
        self.session = session
    }

    // MARK: - TokenStore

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
        persist(tokens)
    }

    public func clear() async {
        refreshTask?.cancel()
        refreshTask = nil
        memoryFallback = nil
        store.clear()
    }

    // MARK: - Session lifecycle

    public func login(username: String, password: String) async throws -> LawyerUser {
        struct LoginBody: Encodable {
            let username: String
            let password: String
        }
        let response: LoginResponse = try await Self.sendJSON(
            baseURL: baseURL,
            session: session,
            method: "POST",
            path: "token/pair",
            bodyData: try Self.encode(LoginBody(username: username, password: password)),
            accessToken: nil
        )
        persist(TokenPair(access: response.access, refresh: response.refresh))

        let fallback = LawyerUser(username: response.username ?? username)
        do {
            let user: LawyerUser = try await Self.sendJSON(
                baseURL: baseURL,
                session: session,
                method: "GET",
                path: "organization/me",
                bodyData: nil,
                accessToken: response.access
            )
            return user
        } catch is CancellationError {
            throw CancellationError()
        } catch {
            // 拉 /organization/me 失败不阻塞登录：token 已存，后续页面可再补拉。
            return fallback
        }
    }

    public func restoreSession() async -> LawyerUser? {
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
            return user
        } catch {
            return nil
        }
    }

    public func logout() async {
        refreshTask?.cancel()
        refreshTask = nil
        memoryFallback = nil
        store.clear()
    }

    // MARK: - Single-flight refresh

    public func refreshTokens() async throws -> TokenPair {
        if let inFlight = refreshTask {
            return try await inFlight.value
        }
        guard let current = currentTokens(), !current.refresh.isEmpty else {
            throw FachuanAPIError.unauthorized
        }

        let refreshValue = current.refresh
        let baseURL = self.baseURL
        let session = self.session
        let task = Task<TokenPair, Error> {
            try await Self.requestRefresh(baseURL: baseURL, session: session, refresh: refreshValue)
        }
        refreshTask = task

        do {
            let pair = try await task.value
            refreshTask = nil
            persist(pair)
            return pair
        } catch {
            refreshTask = nil
            if let apiError = error as? FachuanAPIError, apiError == .unauthorized {
                // refresh 被轮换/黑名单拒绝：旧 refresh 不可再重试，清掉本地凭证。
                memoryFallback = nil
                store.clear()
            }
            throw error
        }
    }

    // MARK: - Storage helpers

    private func currentTokens() -> TokenPair? {
        if let stored = store.load() {
            memoryFallback = nil
            return stored
        }
        return memoryFallback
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
        return TokenPair(access: response.access, refresh: response.refresh ?? refresh)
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
            (data, response) = try await session.data(for: request)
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
        if http.statusCode == 401 {
            throw FachuanAPIError.unauthorized
        }
        guard (200..<300).contains(http.statusCode) else {
            throw FachuanAPIError.http(
                status: http.statusCode,
                body: String(decoding: data.prefix(2000), as: UTF8.self)
            )
        }
        do {
            return try FachuanJSON.decoder().decode(T.self, from: data)
        } catch {
            throw FachuanAPIError.decoding("响应解析失败：\(error.localizedDescription)")
        }
    }
}
