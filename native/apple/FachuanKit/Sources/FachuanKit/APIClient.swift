import Foundation

/// 统一的相对路径 → URL 拼装（`baseURL` 已含 `/api/v1`）。
enum FachuanEndpoint {
    static func url(baseURL: URL, path: String, query: [String: String] = [:]) -> URL {
        var components = URLComponents(url: baseURL, resolvingAgainstBaseURL: false) ?? URLComponents()
        var basePath = components.path
        if !basePath.hasSuffix("/") { basePath += "/" }
        let trimmed = path.hasPrefix("/") ? String(path.dropFirst()) : path
        components.path = basePath + trimmed
        if !query.isEmpty {
            components.queryItems = query.keys.sorted().map { URLQueryItem(name: $0, value: query[$0]) }
        }
        return components.url ?? baseURL.appendingPathComponent(trimmed)
    }
}

/// `/api/v1` JSON 客户端：自动注入 Bearer token，401 刷新后重放一次。
public struct APIClient: Sendable {
    public let baseURL: URL
    public let tokenStore: any RequestCredentials
    public let session: URLSession
    /// 可选的 App 级网络监视器：只上报传输失败分类/成功时间，不改变请求与错误语义。
    public let monitor: NetworkMonitor?

    public init(
        baseURL: URL,
        tokenStore: any RequestCredentials,
        session: URLSession = .shared,
        monitor: NetworkMonitor? = nil
    ) {
        self.baseURL = baseURL
        self.tokenStore = tokenStore
        self.session = session
        self.monitor = monitor
    }

    // MARK: - Public verbs

    public func get<T: Decodable>(_ path: String, query: [String: String] = [:]) async throws -> T {
        let request = makeRequest(method: "GET", path: path, query: query)
        return try await execute(request)
    }

    /// 原始字节下载（用于受权原件预览，如 `folder-file`）：同样走 401 单飞刷新，并限制最大体量。
    public func getRaw(
        _ path: String,
        query: [String: String] = [:],
        maxBytes: Int = 50 * 1024 * 1024
    ) async throws -> (Data, HTTPURLResponse) {
        let request = makeRequest(method: "GET", path: path, query: query, accept: "*/*")
        var attempt = try await authorizedRequest(request)
        var (data, http) = try await perform(attempt)

        if http.statusCode == 401 {
            let refreshed = try await tokenStore.refreshTokens()
            attempt = authorizedRequest(request, accessToken: refreshed.access)
            (data, http) = try await perform(attempt)
            if http.statusCode == 401 {
                throw FachuanAPIError.unauthorized
            }
        }

        guard (200..<300).contains(http.statusCode) else {
            throw FachuanAPIError.http(
                status: http.statusCode,
                body: String(decoding: data.prefix(2000), as: UTF8.self)
            )
        }
        guard data.count <= maxBytes else {
            throw FachuanAPIError.network("文件过大（超过 \(maxBytes / (1024 * 1024))MB），请使用系统浏览器或访达打开")
        }
        await monitor?.markSuccess()
        return (data, http)
    }

    public func post<T: Decodable, B: Encodable>(_ path: String, body: B) async throws -> T {
        let data = try encodeBody(body)
        let request = makeRequest(method: "POST", path: path, body: data)
        return try await execute(request)
    }

    /// 与 `post` 相同，但把成功响应的 HTTP 状态一并带回（仅作回执辅助信息，
    /// 不得用于推断业务成功；非 2xx 仍抛 `FachuanAPIError.http`）。
    public func postWithStatus<T: Decodable, B: Encodable>(
        _ path: String,
        body: B
    ) async throws -> (value: T, httpStatus: Int) {
        let data = try encodeBody(body)
        let request = makeRequest(method: "POST", path: path, body: data)
        return try await executeWithStatus(request)
    }

    public func post<T: Decodable>(_ path: String) async throws -> T {
        let request = makeRequest(method: "POST", path: path)
        return try await execute(request)
    }

    public func patch<T: Decodable, B: Encodable>(_ path: String, body: B) async throws -> T {
        let data = try encodeBody(body)
        let request = makeRequest(method: "PATCH", path: path, body: data)
        return try await execute(request)
    }

    public func put<T: Decodable, B: Encodable>(_ path: String, body: B) async throws -> T {
        let data = try encodeBody(body)
        let request = makeRequest(method: "PUT", path: path, body: data)
        return try await execute(request)
    }

    public func delete<T: Decodable>(_ path: String) async throws -> T {
        let request = makeRequest(method: "DELETE", path: path)
        return try await execute(request)
    }

    public func deleteVoid(_ path: String) async throws {
        let request = makeRequest(method: "DELETE", path: path)
        try await executeVoid(request)
    }

    public func upload<T: Decodable>(_ path: String, filename: String, mime: String, data: Data) async throws -> T {
        try await upload(path, query: [:], fieldName: "file", filename: filename, mime: mime, data: data)
    }

    /// 通用受权 multipart 文件上传（支持 query 与自定义表单字段名，如案卷目录的 `files` / `file`）。
    public func upload<T: Decodable>(
        _ path: String,
        query: [String: String] = [:],
        fieldName: String = "file",
        filename: String,
        mime: String,
        data: Data
    ) async throws -> T {
        let boundary = "FachuanKit-\(UUID().uuidString)"
        let safeFilename = filename
            .replacingOccurrences(of: "\"", with: "\\\"")
            .replacingOccurrences(of: "\r", with: "")
            .replacingOccurrences(of: "\n", with: "")
        let safeMime = mime.isEmpty
            ? "application/octet-stream"
            : mime.replacingOccurrences(of: "\r", with: "").replacingOccurrences(of: "\n", with: "")

        var body = Data()
        body.append(Data("--\(boundary)\r\n".utf8))
        body.append(Data("Content-Disposition: form-data; name=\"\(fieldName)\"; filename=\"\(safeFilename)\"\r\n".utf8))
        body.append(Data("Content-Type: \(safeMime)\r\n\r\n".utf8))
        body.append(data)
        body.append(Data("\r\n--\(boundary)--\r\n".utf8))

        let request = makeRequest(
            method: "POST",
            path: path,
            query: query,
            body: body,
            contentType: "multipart/form-data; boundary=\(boundary)"
        )
        return try await execute(request)
    }

    /// 原始 JSON POST（调用方自行控制蛇形编码/解码，仍共用 Bearer 注入与 401 单飞刷新）。
    public func postRawJSON(_ path: String, query: [String: String] = [:], bodyData: Data) async throws -> Data {
        let request = makeRequest(method: "POST", path: path, query: query, body: bodyData)
        var attempt = try await authorizedRequest(request)
        var (data, http) = try await perform(attempt)
        if http.statusCode == 401 {
            let refreshed = try await tokenStore.refreshTokens()
            attempt = authorizedRequest(request, accessToken: refreshed.access)
            (data, http) = try await perform(attempt)
            if http.statusCode == 401 { throw FachuanAPIError.unauthorized }
        }
        guard (200..<300).contains(http.statusCode) else {
            throw FachuanAPIError.http(status: http.statusCode, body: String(decoding: data.prefix(2000), as: UTF8.self))
        }
        await monitor?.markSuccess()
        return data
    }

    // MARK: - Request building (shared with LiveCopilotAPI for SSE)

    func makeRequest(
        method: String,
        path: String,
        query: [String: String] = [:],
        body: Data? = nil,
        contentType: String? = "application/json",
        accept: String = "application/json"
    ) -> URLRequest {
        var request = URLRequest(url: FachuanEndpoint.url(baseURL: baseURL, path: path, query: query))
        request.httpMethod = method
        request.setValue(accept, forHTTPHeaderField: "Accept")
        if let body {
            request.httpBody = body
            if let contentType {
                request.setValue(contentType, forHTTPHeaderField: "Content-Type")
            }
        }
        return request
    }

    func authorizedRequest(_ baseRequest: URLRequest, accessToken: String?) -> URLRequest {
        var request = baseRequest
        if let accessToken, !accessToken.isEmpty {
            request.setValue("Bearer \(accessToken)", forHTTPHeaderField: "Authorization")
        }
        return request
    }

    func authorizedRequest(_ baseRequest: URLRequest) async throws -> URLRequest {
        let token = try await tokenStore.accessToken()
        return authorizedRequest(baseRequest, accessToken: token)
    }

    private func encodeBody<B: Encodable>(_ body: B) throws -> Data {
        do {
            return try FachuanJSON.encoder().encode(body)
        } catch {
            throw FachuanAPIError.decoding("请求体编码失败：\(error.localizedDescription)")
        }
    }

    // MARK: - Execution

    private func perform(_ request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await session.data(for: request)
        } catch is CancellationError {
            throw CancellationError()
        } catch let error as URLError where error.code == .cancelled {
            throw FachuanAPIError.cancelled
        } catch let error as URLError {
            await monitor?.record(urlError: error)
            throw FachuanAPIError.network(error.localizedDescription, urlErrorCode: error.code)
        } catch {
            throw FachuanAPIError.network(error.localizedDescription)
        }
        guard let http = response as? HTTPURLResponse else {
            throw FachuanAPIError.invalidResponse
        }
        return (data, http)
    }

    func execute<T: Decodable>(_ request: URLRequest) async throws -> T {
        return try await executeWithStatus(request).value
    }

    func executeVoid(_ request: URLRequest) async throws {
        let signpost = FachuanLog.beginInterval("api_request")
        let started = ContinuousClock.now
        defer { FachuanLog.endInterval("api_request", signpost) }

        var attempt = try await authorizedRequest(request)
        var (data, http) = try await perform(attempt)

        if http.statusCode == 401 {
            FachuanLog.record(.api_401_refresh_retry, level: .info, metadata: [
                "method": request.httpMethod ?? "DELETE"
            ])
            let refreshed = try await tokenStore.refreshTokens()
            attempt = authorizedRequest(request, accessToken: refreshed.access)
            (data, http) = try await perform(attempt)
            if http.statusCode == 401 {
                FachuanLog.record(.api_401_after_refresh, level: .warning)
                throw FachuanAPIError.unauthorized
            }
        }

        let elapsedMs = Int((ContinuousClock.now - started).components.seconds * 1000)
            + Int((ContinuousClock.now - started).components.attoseconds / 1_000_000_000_000_000)
        guard (200..<300).contains(http.statusCode) else {
            FachuanLog.record(.api_http_error, level: .warning, metadata: [
                "method": request.httpMethod ?? "DELETE",
                "status": "\(http.statusCode)",
                "ms": "\(elapsedMs)"
            ])
            throw FachuanAPIError.http(
                status: http.statusCode,
                body: String(decoding: data.prefix(2000), as: UTF8.self)
            )
        }
        await monitor?.markSuccess()
    }

    /// 成功时返回解码值与真实 HTTP 状态；非 2xx 仍走 `FachuanAPIError.http(status:body:)`。
    func executeWithStatus<T: Decodable>(_ request: URLRequest) async throws -> (value: T, httpStatus: Int) {
        let signpost = FachuanLog.beginInterval("api_request")
        let started = ContinuousClock.now
        defer { FachuanLog.endInterval("api_request", signpost) }

        var attempt = try await authorizedRequest(request)
        var (data, http) = try await perform(attempt)

        if http.statusCode == 401 {
            FachuanLog.record(.api_401_refresh_retry, level: .info, metadata: [
                "method": request.httpMethod ?? "GET"
            ])
            // refresh 轮换 + 黑名单：只由 TokenStore 单飞刷新一次，然后原样重放一次。
            let refreshed = try await tokenStore.refreshTokens()
            attempt = authorizedRequest(request, accessToken: refreshed.access)
            (data, http) = try await perform(attempt)
            if http.statusCode == 401 {
                FachuanLog.record(.api_401_after_refresh, level: .warning)
                throw FachuanAPIError.unauthorized
            }
        }

        let elapsedMs = Int((ContinuousClock.now - started).components.seconds * 1000)
            + Int((ContinuousClock.now - started).components.attoseconds / 1_000_000_000_000_000)
        guard (200..<300).contains(http.statusCode) else {
            FachuanLog.record(.api_http_error, level: .warning, metadata: [
                "method": request.httpMethod ?? "GET",
                "status": "\(http.statusCode)",
                "ms": "\(elapsedMs)"
            ])
            throw FachuanAPIError.http(
                status: http.statusCode,
                body: String(decoding: data.prefix(2000), as: UTF8.self)
            )
        }
        do {
            let decoded = try FachuanJSON.decoder().decode(T.self, from: data)
            await monitor?.markSuccess()
            return (decoded, http.statusCode)
        } catch {
            FachuanLog.record(.api_decode_failed, level: .error, metadata: [
                "method": request.httpMethod ?? "GET",
                "status": "\(http.statusCode)",
                "bytes": "\(data.count)"
            ])
            throw FachuanAPIError.decoding("响应解析失败：\(error.localizedDescription)")
        }
    }
}
