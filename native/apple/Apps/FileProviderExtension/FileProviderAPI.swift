#if os(macOS)
import Foundation
import Security
import UniformTypeIdentifiers
import FachuanKit

/// 扩展当前请求使用的只读凭据快照。
struct FileProviderSession: Sendable {
    let baseURL: URL
    let accessToken: String
}

/// 只读 Access Token 来源：只查主 App 写入共享 Keychain 组的凭据，绝不刷新、绝不回写。
enum FileProviderCredentials {
    /// 扩展的默认 keychain access group 即 entitlements 的 `$(AppIdentifierPrefix)top.xlaw.fachuan.shared`，
    /// 因此查询不带 `kSecAttrAccessGroup`，只使用 Data Protection Keychain（不迁移、不写回）。
    static func current() -> FileProviderSession? {
        guard let baseURL = resolvedBaseURL(), let token = readAccessToken(baseURL: baseURL) else { return nil }
        return FileProviderSession(baseURL: baseURL, accessToken: token)
    }

    static func resolvedBaseURL() -> URL? {
        if let suiteName = AppGroupHandoff.effectiveSuiteName,
           let defaults = UserDefaults(suiteName: suiteName),
           let raw = defaults.string(forKey: FileProviderExtensionConfiguration.apiBaseURLDefaultsKey),
           let url = DeploymentURLValidator.validatedURL(raw) {
            return url
        }
        return DeploymentURLValidator.validatedURL(DeploymentIdentity.productionAPIBaseURLString)
    }

    private static func readAccessToken(baseURL: URL) -> String? {
        guard DeploymentIdentity(apiURL: baseURL) != nil else { return nil }
        // FIX-3：主 App 只把纯 Access Token 写到共享钥匙串组（`top.xlaw.fachuan.shared`），
        // 扩展优先读该镜像（Refresh Token 永不进入共享组）。
        if let mirrored = FileProviderTokenMirror.read(apiURL: baseURL) {
            return mirrored
        }
        // 回退：扩展的默认 access group 内旧条目 / 本地调试直接写入的 TokenPair（只取 access）。
        let plan = DeploymentIdentity.keychainPlan(apiURL: baseURL)
        for account in [plan.account] + plan.legacyAccounts {
            if let token = readAccessToken(service: KeychainStore.defaultService, account: account) {
                return token
            }
        }
        return nil
    }

    private static func readAccessToken(service: String, account: String) -> String? {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
            kSecReturnData as String: true,
            kSecMatchLimit as String: kSecMatchLimitOne,
            kSecUseDataProtectionKeychain as String: true,
        ]
        var item: CFTypeRef?
        guard SecItemCopyMatching(query as CFDictionary, &item) == errSecSuccess,
              let data = item as? Data else { return nil }
        if let pair = try? JSONDecoder().decode(TokenPair.self, from: data), !pair.access.isEmpty {
            return pair.access
        }
        if let plain = String(data: data, encoding: .utf8) {
            let trimmed = plain.trimmingCharacters(in: .whitespacesAndNewlines)
            if !trimmed.isEmpty, !trimmed.hasPrefix("{") { return trimmed }
        }
        return nil
    }
}

/// 扩展网络错误分类（到 `NSFileProviderErrorDomain` 的映射见 `FileProviderErrorFactory`）。
enum FileProviderAPIError: Error, Equatable, Sendable {
    case notAuthenticated
    case noSuchItem
    case serverUnreachable
    case cancelled
    case unsupported
    case rejected(status: Int)
    case invalidResponse
    case tooLarge
}

struct FileProviderOwnerSummary: Equatable, Sendable {
    let id: Int
    let name: String
}

struct FileProviderDownloadedFile: Sendable {
    let data: Data
    let filename: String
    let lastModified: String?
    let etag: String?
}

struct FileProviderSavedEntry: Equatable, Sendable {
    let name: String
    let subpath: String
    let modifiedAt: Date?
}

struct FileProviderSaveOutcome: Sendable {
    let httpStatus: Int
    let saved: FileProviderSavedEntry?
    let lastModified: String?
}

private struct OwnerListItem: Decodable {
    let id: Int?
    let name: String
}

private struct OwnerListPage: Decodable {
    let items: [OwnerListItem]
}

private struct OwnerNameOut: Decodable {
    let name: String
}

private struct FileSaveOut: Decodable {
    let name: String
    let subpath: String
    let modifiedAt: String?
}

private struct FileUploadOut: Decodable {
    struct Item: Decodable {
        let name: String
        let subpath: String
    }
    let saved: [Item]
}

/// 访达云盘的只读/受控写回 HTTP 客户端（Bearer 来自主 App 的 Access Token）。
struct FileProviderAPI: Sendable {
    let baseURL: URL
    let accessToken: String
    private let urlSession: URLSession

    init(credentials: FileProviderSession, session: URLSession = .shared) {
        self.baseURL = credentials.baseURL
        self.accessToken = credentials.accessToken
        self.urlSession = session
    }

    static func current(session: URLSession = .shared) throws -> FileProviderAPI {
        guard let credentials = FileProviderCredentials.current() else {
            throw FileProviderAPIError.notAuthenticated
        }
        return FileProviderAPI(credentials: credentials, session: session)
    }

    // MARK: - 读

    func listContracts() async throws -> [FileProviderOwnerSummary] {
        let request = try makeRequest(
            method: "GET",
            path: "contracts/contracts",
            query: ["page_size": "200", "slim": "true", "include_facets": "false"]
        )
        let (data, http) = try await perform(request)
        guard (200..<300).contains(http.statusCode) else { throw Self.httpError(status: http.statusCode) }
        guard let page = try? FachuanJSON.decoder().decode(OwnerListPage.self, from: data) else {
            throw FileProviderAPIError.invalidResponse
        }
        return page.items.compactMap { Self.summary(id: $0.id, name: $0.name) }
    }

    func listCases() async throws -> [FileProviderOwnerSummary] {
        let request = try makeRequest(
            method: "GET",
            path: "cases/cases",
            query: ["slim": "true", "limit": "200"]
        )
        let (data, http) = try await perform(request)
        guard (200..<300).contains(http.statusCode) else { throw Self.httpError(status: http.statusCode) }
        guard let items = try? FachuanJSON.decoder().decode([OwnerListItem].self, from: data) else {
            throw FileProviderAPIError.invalidResponse
        }
        return items.compactMap { Self.summary(id: $0.id, name: $0.name) }
    }

    func fetchOwnerName(ownerKind: WorkspaceOwnerKind, ownerID: Int) async throws -> String {
        let path = ownerKind == .contract
            ? "contracts/contracts/\(ownerID)"
            : "cases/cases/\(ownerID)"
        let request = try makeRequest(method: "GET", path: path, query: [:])
        let (data, http) = try await perform(request)
        guard (200..<300).contains(http.statusCode) else { throw Self.httpError(status: http.statusCode) }
        guard let owner = try? FachuanJSON.decoder().decode(OwnerNameOut.self, from: data),
              !owner.name.isEmpty else {
            throw FileProviderAPIError.invalidResponse
        }
        return owner.name
    }

    func listFolderEntries(
        ownerKind: WorkspaceOwnerKind,
        ownerID: Int,
        subpath: String
    ) async throws -> FolderEntries {
        if !subpath.isEmpty, DocumentKey.trustedSubpath(subpath) != subpath {
            throw FileProviderAPIError.rejected(status: 400)
        }
        var query: [String: String] = [:]
        if !subpath.isEmpty { query["subpath"] = subpath }
        let request = try makeRequest(
            method: "GET",
            path: "\(Self.ownerSegment(ownerKind))/\(ownerID)/folder-entries",
            query: query
        )
        let (data, http) = try await perform(request)
        guard (200..<300).contains(http.statusCode) else { throw Self.httpError(status: http.statusCode) }
        guard let entries = try? FachuanJSON.decoder().decode(FolderEntries.self, from: data) else {
            throw FileProviderAPIError.invalidResponse
        }
        return entries
    }

    func downloadFile(
        ownerKind: WorkspaceOwnerKind,
        ownerID: Int,
        subpath: String
    ) async throws -> FileProviderDownloadedFile {
        guard let trusted = DocumentKey.trustedSubpath(subpath), trusted == subpath else {
            throw FileProviderAPIError.rejected(status: 400)
        }
        let request = try makeRequest(
            method: "GET",
            path: "\(Self.ownerSegment(ownerKind))/\(ownerID)/folder-file",
            query: ["subpath": trusted],
            accept: "*/*"
        )
        let (data, http) = try await perform(request)
        guard (200..<300).contains(http.statusCode) else { throw Self.httpError(status: http.statusCode) }
        guard data.count <= FileProviderUploadPlan.maxBytes else { throw FileProviderAPIError.tooLarge }
        return FileProviderDownloadedFile(
            data: data,
            filename: (trusted as NSString).lastPathComponent,
            lastModified: http.value(forHTTPHeaderField: "Last-Modified"),
            etag: http.value(forHTTPHeaderField: "ETag")
        )
    }

    // MARK: - 受控写回

    /// 原地保存（受控写回）：`POST {kind}s/{id}/folder-save?subpath=&expect_mtime=`（multipart 字段 `file`）。
    ///
    /// 返回原始 HTTP 状态，由 `FileProviderConflictPolicy` 统一裁决（409 走冲突副本，绝不覆盖）。
    func saveFile(
        ownerKind: WorkspaceOwnerKind,
        ownerID: Int,
        subpath: String,
        baseMtime: Double?,
        filename: String,
        data: Data
    ) async throws -> FileProviderSaveOutcome {
        guard data.count <= FileProviderUploadPlan.maxBytes else { throw FileProviderAPIError.tooLarge }
        guard let trusted = DocumentKey.trustedSubpath(subpath), trusted == subpath else {
            throw FileProviderAPIError.rejected(status: 400)
        }
        var query = ["subpath": trusted]
        if let baseMtime {
            query["expect_mtime"] = String(format: "%.3f", locale: Locale(identifier: "en_US_POSIX"), baseMtime)
        }
        let boundary = "FachuanFileProvider-\(UUID().uuidString)"
        let body = Self.multipartBody(
            boundary: boundary,
            fieldName: "file",
            filename: filename,
            data: data,
            mimeType: Self.mimeType(for: filename)
        )
        var request = try makeRequest(
            method: "POST",
            path: "\(Self.ownerSegment(ownerKind))/\(ownerID)/folder-save",
            query: query
        )
        request.setValue("multipart/form-data; boundary=\(boundary)", forHTTPHeaderField: "Content-Type")
        request.httpBody = body
        let (responseData, http) = try await perform(request)
        var saved: FileProviderSavedEntry?
        if (200..<300).contains(http.statusCode) {
            if let out = try? FachuanJSON.decoder().decode(FileSaveOut.self, from: responseData) {
                saved = FileProviderSavedEntry(
                    name: out.name,
                    subpath: out.subpath,
                    modifiedAt: FileProviderDateParser.serverModifiedAt(out.modifiedAt)
                )
            } else {
                saved = FileProviderSavedEntry(name: filename, subpath: subpath, modifiedAt: Date())
            }
        }
        return FileProviderSaveOutcome(
            httpStatus: http.statusCode,
            saved: saved,
            lastModified: http.value(forHTTPHeaderField: "Last-Modified")
        )
    }

    /// 新增文件（createItem / 409 冲突副本）：`POST {kind}s/{id}/folder-upload?subpath=`（multipart 字段 `files`）。
    func uploadNewFile(
        ownerKind: WorkspaceOwnerKind,
        ownerID: Int,
        directorySubpath: String,
        filename: String,
        data: Data
    ) async throws -> FileProviderSavedEntry {
        guard data.count <= FileProviderUploadPlan.maxBytes else { throw FileProviderAPIError.tooLarge }
        if !directorySubpath.isEmpty, DocumentKey.trustedSubpath(directorySubpath) != directorySubpath {
            throw FileProviderAPIError.rejected(status: 400)
        }
        var query: [String: String] = [:]
        if !directorySubpath.isEmpty { query["subpath"] = directorySubpath }
        let boundary = "FachuanFileProvider-\(UUID().uuidString)"
        let body = Self.multipartBody(
            boundary: boundary,
            fieldName: "files",
            filename: filename,
            data: data,
            mimeType: Self.mimeType(for: filename)
        )
        var request = try makeRequest(
            method: "POST",
            path: "\(Self.ownerSegment(ownerKind))/\(ownerID)/folder-upload",
            query: query
        )
        request.setValue("multipart/form-data; boundary=\(boundary)", forHTTPHeaderField: "Content-Type")
        request.httpBody = body
        let (responseData, http) = try await perform(request)
        guard (200..<300).contains(http.statusCode) else { throw Self.httpError(status: http.statusCode) }
        guard let first = try? FachuanJSON.decoder().decode(FileUploadOut.self, from: responseData).saved.first,
              !first.subpath.isEmpty else {
            throw FileProviderAPIError.invalidResponse
        }
        return FileProviderSavedEntry(name: first.name, subpath: first.subpath, modifiedAt: Date())
    }

    /// 删除（后端移入 `_已删除/` 可恢复）：`POST {kind}s/{id}/folder-delete`（JSON `{subpath}`）。
    func deleteEntry(ownerKind: WorkspaceOwnerKind, ownerID: Int, subpath: String) async throws {
        struct Body: Encodable {
            let subpath: String
        }
        var request = try makeRequest(
            method: "POST",
            path: "\(Self.ownerSegment(ownerKind))/\(ownerID)/folder-delete",
            query: [:]
        )
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try FachuanJSON.encoder().encode(Body(subpath: subpath))
        let (_, http) = try await perform(request)
        // 已不存在视作删除成功（系统侧幂等）。
        if http.statusCode == 404 { return }
        guard (200..<300).contains(http.statusCode) else { throw Self.httpError(status: http.statusCode) }
    }

    // MARK: - HTTP plumbing

    private static func ownerSegment(_ kind: WorkspaceOwnerKind) -> String {
        kind == .contract ? "contracts" : "cases"
    }

    private static func summary(id: Int?, name: String) -> FileProviderOwnerSummary? {
        guard let id, id > 0, !name.isEmpty else { return nil }
        return FileProviderOwnerSummary(id: id, name: name)
    }

    private static func httpError(status: Int) -> FileProviderAPIError {
        status == 404 ? .noSuchItem : .rejected(status: status)
    }

    private func makeRequest(
        method: String,
        path: String,
        query: [String: String],
        accept: String = "application/json"
    ) throws -> URLRequest {
        let trimmed = path.hasPrefix("/") ? String(path.dropFirst()) : path
        guard var components = URLComponents(url: baseURL, resolvingAgainstBaseURL: false) else {
            throw FileProviderAPIError.invalidResponse
        }
        var basePath = components.path
        if !basePath.hasSuffix("/") { basePath += "/" }
        components.path = basePath + trimmed
        if !query.isEmpty {
            components.queryItems = query.keys.sorted().map { URLQueryItem(name: $0, value: query[$0]) }
        }
        guard let url = components.url else { throw FileProviderAPIError.invalidResponse }
        var request = URLRequest(url: url)
        request.httpMethod = method
        request.timeoutInterval = 30
        request.setValue("Bearer \(accessToken)", forHTTPHeaderField: "Authorization")
        request.setValue(accept, forHTTPHeaderField: "Accept")
        return request
    }

    private func perform(_ request: URLRequest) async throws -> (Data, HTTPURLResponse) {
        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await urlSession.data(for: request)
        } catch is CancellationError {
            throw FileProviderAPIError.cancelled
        } catch let error as URLError where error.code == .cancelled {
            throw FileProviderAPIError.cancelled
        } catch {
            throw FileProviderAPIError.serverUnreachable
        }
        guard let http = response as? HTTPURLResponse else { throw FileProviderAPIError.invalidResponse }
        if http.statusCode == 401 {
            FileProviderAuthRefreshNotifier.requestRefresh()
            throw FileProviderAPIError.notAuthenticated
        }
        return (data, http)
    }

    private static func multipartBody(
        boundary: String,
        fieldName: String,
        filename: String,
        data: Data,
        mimeType: String
    ) -> Data {
        let safeFilename = filename
            .replacingOccurrences(of: "\"", with: "\\\"")
            .replacingOccurrences(of: "\r", with: "")
            .replacingOccurrences(of: "\n", with: "")
        var body = Data()
        body.append(Data("--\(boundary)\r\n".utf8))
        body.append(Data("Content-Disposition: form-data; name=\"\(fieldName)\"; filename=\"\(safeFilename)\"\r\n".utf8))
        body.append(Data("Content-Type: \(mimeType)\r\n\r\n".utf8))
        body.append(data)
        body.append(Data("\r\n--\(boundary)--\r\n".utf8))
        return body
    }

    private static func mimeType(for filename: String) -> String {
        let ext = (filename as NSString).pathExtension
        guard !ext.isEmpty, let type = UTType(filenameExtension: ext), let mime = type.preferredMIMEType else {
            return "application/octet-stream"
        }
        return mime
    }
}

/// 扩展 → 主 App 的 Darwin 通知（无载荷，不携带任何文件名 / 路径 / 案名）。
enum FileProviderAuthRefreshNotifier {
    static let refreshRequestedNotification = "top.xlaw.fachuan.fileprovider.refresh-token-requested"
    static let conflictCopyNotification = "top.xlaw.fachuan.fileprovider.conflict-copy-created"

    /// 401 时请求主 App 单飞刷新并重写共享 Keychain；扩展自身绝不刷新 / 轮换 Refresh Token。
    static func requestRefresh() {
        post(refreshRequestedNotification)
    }

    /// 409 已另存冲突副本时通知主 App 弹本地通知（文案由主 App 统一出，扩展不传案名）。
    static func notifyConflictCopyCreated() {
        post(conflictCopyNotification)
    }

    private static func post(_ name: String) {
        let center = CFNotificationCenterGetDarwinNotifyCenter()
        CFNotificationCenterPostNotification(center, CFNotificationName(name as CFString), nil, nil, true)
    }
}
#endif
