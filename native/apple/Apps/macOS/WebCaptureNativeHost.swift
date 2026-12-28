//
//  WebCaptureNativeHost.swift
//  法穿SI Copilot
//
//  MAC-11：浏览器扩展 / Chrome Native Messaging「网页一键固证」本机宿主模型。
//
//  职责边界：
//  - 纯值 `WebCapturePayload`（Codable / Sendable）承载扩展提取的 URL、标题、选段、
//    清洗正文、可视区快照与 `status=complete|degraded`；
//  - `WebCaptureStaging` 把载荷写入 macOS App Group 容器（`WebCaptureInbox/*.json`，
//    目录 0700 / 文件 0600 / 排除 iCloud 备份），由主 App 读取后经现有登录态上传；
//  - `WebCaptureHostBridge` 处理 Native Messaging 消息（支持长度前缀 stdio 帧），
//    返回 `{ok, staged, captureID, error}`；扩展内 0 JWT 存储。
//
//  诚实降级红线：URL 只允许 http/https；`degraded` 必须保留非空 URL/标题/选段；
//  `complete` 不得是空正文。校验失败一律 fail-closed，不静默产出"成功但空内容"。
//

#if os(macOS)
import Foundation

// MARK: - Payload

public struct WebCapturePayload: Codable, Equatable, Sendable {
    public enum Status: String, Codable, Equatable, Sendable {
        case complete
        case degraded
    }

    public let canonicalURL: String
    public let pageTitle: String
    public let siteName: String
    public let selectedExcerpt: String
    public let contentMarkdown: String
    public let screenshotFile: String?
    public let contentSHA256: String?
    public let status: Status
    public let capturedAt: Date
    public let screenshotDataURL: String?
    public let caseID: Int?
    public let contractID: Int?

    public init(
        canonicalURL: String,
        pageTitle: String,
        siteName: String = "",
        selectedExcerpt: String = "",
        contentMarkdown: String = "",
        screenshotFile: String? = nil,
        contentSHA256: String? = nil,
        status: Status = .complete,
        capturedAt: Date = Date(),
        screenshotDataURL: String? = nil,
        caseID: Int? = nil,
        contractID: Int? = nil
    ) {
        self.canonicalURL = canonicalURL
        self.pageTitle = pageTitle
        self.siteName = siteName
        self.selectedExcerpt = selectedExcerpt
        self.contentMarkdown = contentMarkdown
        self.screenshotFile = screenshotFile
        self.contentSHA256 = contentSHA256
        self.status = status
        self.capturedAt = capturedAt
        self.screenshotDataURL = screenshotDataURL
        self.caseID = caseID
        self.contractID = contractID
    }

    /// 服务端/客户端共用的正文长度上限（约 200KB）。
    public static let maxContentCharacters = 200_000

    enum CodingKeys: String, CodingKey {
        case canonicalURL = "canonical_url"
        case pageTitle = "page_title"
        case siteName = "site_name"
        case selectedExcerpt = "selected_excerpt"
        case contentMarkdown = "content_markdown"
        case screenshotFile = "screenshot_file"
        case contentSHA256 = "content_sha256"
        case status
        case capturedAt = "captured_at"
        case screenshotDataURL = "screenshot_data_url"
        case caseID = "case_id"
        case contractID = "contract_id"
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        canonicalURL = try container.decodeIfPresent(String.self, forKey: .canonicalURL) ?? ""
        pageTitle = try container.decodeIfPresent(String.self, forKey: .pageTitle) ?? ""
        siteName = try container.decodeIfPresent(String.self, forKey: .siteName) ?? ""
        selectedExcerpt = try container.decodeIfPresent(String.self, forKey: .selectedExcerpt) ?? ""
        contentMarkdown = try container.decodeIfPresent(String.self, forKey: .contentMarkdown) ?? ""
        screenshotFile = try container.decodeIfPresent(String.self, forKey: .screenshotFile)
        contentSHA256 = try container.decodeIfPresent(String.self, forKey: .contentSHA256)
        status = try container.decodeIfPresent(Status.self, forKey: .status) ?? .complete
        if let rawDate = try container.decodeIfPresent(String.self, forKey: .capturedAt),
           let parsed = WebCapturePayload.parseISO8601(rawDate) {
            capturedAt = parsed
        } else {
            capturedAt = Date(timeIntervalSince1970: 0)
        }
        screenshotDataURL = try container.decodeIfPresent(String.self, forKey: .screenshotDataURL)
        caseID = try container.decodeIfPresent(Int.self, forKey: .caseID)
        contractID = try container.decodeIfPresent(Int.self, forKey: .contractID)
    }

    public func encode(to encoder: Encoder) throws {
        var container = encoder.container(keyedBy: CodingKeys.self)
        try container.encode(canonicalURL, forKey: .canonicalURL)
        try container.encode(pageTitle, forKey: .pageTitle)
        try container.encode(siteName, forKey: .siteName)
        try container.encode(selectedExcerpt, forKey: .selectedExcerpt)
        try container.encode(contentMarkdown, forKey: .contentMarkdown)
        try container.encodeIfPresent(screenshotFile, forKey: .screenshotFile)
        try container.encodeIfPresent(contentSHA256, forKey: .contentSHA256)
        try container.encode(status, forKey: .status)
        try container.encode(WebCapturePayload.iso8601String(from: capturedAt), forKey: .capturedAt)
        try container.encodeIfPresent(screenshotDataURL, forKey: .screenshotDataURL)
        try container.encodeIfPresent(caseID, forKey: .caseID)
        try container.encodeIfPresent(contractID, forKey: .contractID)
    }

    private static func parseISO8601(_ raw: String) -> Date? {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return nil }
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        if let date = formatter.date(from: trimmed) { return date }
        formatter.formatOptions = [.withInternetDateTime]
        return formatter.date(from: trimmed)
    }

    private static func iso8601String(from date: Date) -> String {
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return formatter.string(from: date)
    }
}

// MARK: - Validation

public enum WebCaptureValidationError: Error, Equatable, Sendable {
    case invalidURLScheme
    case missingCanonicalURL
    case contentTooLarge
    case degradedMissingPageTitle
    case degradedMissingSelectedExcerpt
    case completeMissingContent

    public var message: String {
        switch self {
        case .invalidURLScheme:
            return "仅允许 http/https 网页链接"
        case .missingCanonicalURL:
            return "固证链接不能为空"
        case .contentTooLarge:
            return "正文超过 200KB 上限"
        case .degradedMissingPageTitle:
            return "降级固证必须保留页面标题"
        case .degradedMissingSelectedExcerpt:
            return "降级固证必须保留用户选段"
        case .completeMissingContent:
            return "正文为空时必须标记为 degraded"
        }
    }
}

public extension WebCapturePayload {
    /// 校验载荷是否符合诚实降级红线与 URL scheme 限制；失败抛 `WebCaptureValidationError`。
    func validated() throws -> WebCapturePayload {
        let trimmedURL = canonicalURL.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmedURL.isEmpty else { throw WebCaptureValidationError.missingCanonicalURL }
        guard let url = URL(string: trimmedURL),
              let scheme = url.scheme?.lowercased(),
              scheme == "http" || scheme == "https",
              let host = url.host, !host.isEmpty else {
            throw WebCaptureValidationError.invalidURLScheme
        }
        if contentMarkdown.count > Self.maxContentCharacters {
            throw WebCaptureValidationError.contentTooLarge
        }
        switch status {
        case .degraded:
            guard !pageTitle.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
                throw WebCaptureValidationError.degradedMissingPageTitle
            }
            guard !selectedExcerpt.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
                throw WebCaptureValidationError.degradedMissingSelectedExcerpt
            }
        case .complete:
            guard !contentMarkdown.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
                throw WebCaptureValidationError.completeMissingContent
            }
        }
        return self
    }

    /// 生成去掉内联快照数据、仅保留落盘文件名的副本（用于写入 App Group JSON）。
    func replacingScreenshot(dataURL: String?, storedFile: String?) -> WebCapturePayload {
        WebCapturePayload(
            canonicalURL: canonicalURL,
            pageTitle: pageTitle,
            siteName: siteName,
            selectedExcerpt: selectedExcerpt,
            contentMarkdown: contentMarkdown,
            screenshotFile: storedFile ?? screenshotFile,
            contentSHA256: contentSHA256,
            status: status,
            capturedAt: capturedAt,
            screenshotDataURL: dataURL,
            caseID: caseID,
            contractID: contractID
        )
    }
}

// MARK: - Staging (App Group container JSON)

public enum WebCaptureStaging {
    /// App Group 标识从 Info.plist 读取（macOS 必须为 `$(TeamIdentifierPrefix)top.xlaw.fachuan`）。
    public static let appGroupIdentifierInfoPlistKey = "FachuanAppGroupIdentifier"
    public static let inboxFolderName = "WebCaptureInbox"
    public static let stagedJSONExtension = "json"

    /// fail-closed：缺失 / 空白 / 误填 iOS 的 `group.*` / 含路径分隔符一律拒绝。
    static func resolveAppGroupIdentifier(infoPlistValue: String?) -> String? {
        guard let raw = infoPlistValue?.trimmingCharacters(in: .whitespacesAndNewlines),
              !raw.isEmpty,
              !raw.lowercased().hasPrefix("group."),
              !raw.contains("/") else {
            return nil
        }
        return raw
    }

    public static var effectiveAppGroupIdentifier: String? {
        resolveAppGroupIdentifier(
            infoPlistValue: Bundle.main.object(forInfoDictionaryKey: appGroupIdentifierInfoPlistKey) as? String
        )
    }

    public static func defaultContainerURL() -> URL? {
        guard let identifier = effectiveAppGroupIdentifier,
              let url = FileManager.default.containerURL(forSecurityApplicationGroupIdentifier: identifier) else {
            return nil
        }
        var isDirectory: ObjCBool = false
        guard FileManager.default.fileExists(atPath: url.path, isDirectory: &isDirectory),
              isDirectory.boolValue,
              FileManager.default.isWritableFile(atPath: url.path) else {
            return nil
        }
        return url
    }

    /// 把已校验的固证载荷暂存到 App Group 容器 JSON；返回写入的 JSON 文件 URL。
    @discardableResult
    public static func stage(
        payload: WebCapturePayload,
        containerURL: URL? = WebCaptureStaging.defaultContainerURL()
    ) throws -> URL {
        let valid = try payload.validated()
        guard let root = containerURL else { throw CocoaError(.fileNoSuchFile) }

        let inbox = root.appending(path: inboxFolderName, directoryHint: .isDirectory)
        try preparePrivateDirectory(inbox)

        let captureID = UUID().uuidString.lowercased()
        var stagedPayload = valid
        if let dataURL = valid.screenshotDataURL,
           let imageData = decodeScreenshotDataURL(dataURL), !imageData.isEmpty {
            let screenshotName = "screenshot-\(captureID).png"
            let screenshotURL = inbox.appending(path: screenshotName)
            try imageData.write(to: screenshotURL, options: [.atomic])
            protectStagedFile(screenshotURL)
            stagedPayload = valid.replacingScreenshot(dataURL: nil, storedFile: screenshotName)
        }

        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys]
        let json = try encoder.encode(stagedPayload)
        let jsonURL = inbox.appending(path: "\(captureID).\(stagedJSONExtension)")
        try json.write(to: jsonURL, options: [.atomic])
        protectStagedFile(jsonURL)
        return jsonURL
    }

    /// 暂存目录 URL（主 App 读取 JSON 后，旁路快照位于同目录）。
    public static func inboxDirectoryURL(containerURL: URL? = WebCaptureStaging.defaultContainerURL()) -> URL? {
        guard let root = containerURL else { return nil }
        return root.appending(path: inboxFolderName, directoryHint: .isDirectory)
    }

    /// 待主 App 消费的固证 JSON 文件（按文件名排序，保证先入先出）。
    public static func pendingFileURLs(containerURL: URL? = WebCaptureStaging.defaultContainerURL()) -> [URL] {
        guard let inbox = inboxDirectoryURL(containerURL: containerURL),
              let files = try? FileManager.default.contentsOfDirectory(
                  at: inbox,
                  includingPropertiesForKeys: nil
              ) else { return [] }
        return files
            .filter { $0.pathExtension == stagedJSONExtension }
            .sorted { $0.lastPathComponent < $1.lastPathComponent }
    }

    /// 读取单个暂存 JSON；损坏/非法文件返回 nil（不抛出，主 App 可跳过并清理）。
    public static func loadPayload(from fileURL: URL) -> WebCapturePayload? {
        guard let data = try? Data(contentsOf: fileURL) else { return nil }
        return try? JSONDecoder().decode(WebCapturePayload.self, from: data)
    }

    /// 消费完成后删除暂存 JSON 及同目录旁路快照（快照文件名仅允许末段、禁目录穿越）。
    public static func removeStaged(jsonURL: URL) {
        let payload = loadPayload(from: jsonURL)
        try? FileManager.default.removeItem(at: jsonURL)
        if let screenshotName = payload?.screenshotFile,
           !screenshotName.isEmpty,
           !screenshotName.contains("/"),
           !screenshotName.contains("..") {
            let screenshotURL = jsonURL.deletingLastPathComponent().appending(path: screenshotName)
            try? FileManager.default.removeItem(at: screenshotURL)
        }
    }

    private static func preparePrivateDirectory(_ url: URL) throws {
        try FileManager.default.createDirectory(
            at: url,
            withIntermediateDirectories: true,
            attributes: [.posixPermissions: 0o700]
        )
        try? FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: url.path)
        excludeFromBackup(url)
    }

    private static func protectStagedFile(_ url: URL) {
        try? FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: url.path)
        excludeFromBackup(url)
    }

    private static func excludeFromBackup(_ url: URL) {
        var mutable = url
        var values = URLResourceValues()
        values.isExcludedFromBackup = true
        try? mutable.setResourceValues(values)
    }

    private static func decodeScreenshotDataURL(_ raw: String) -> Data? {
        guard let comma = raw.firstIndex(of: ",") else { return nil }
        let header = raw[..<comma].lowercased()
        guard header.hasPrefix("data:image/"), header.contains(";base64") else { return nil }
        let encoded = String(raw[raw.index(after: comma)...])
        return Data(base64Encoded: encoded, options: [.ignoreUnknownCharacters])
    }
}

// MARK: - Native Messaging bridge

public enum WebCaptureHostBridge {
    public struct IncomingEnvelope: Codable, Sendable {
        public let type: String?
        public let payload: WebCapturePayload?

        public init(type: String?, payload: WebCapturePayload?) {
            self.type = type
            self.payload = payload
        }
    }

    public struct Response: Codable, Equatable, Sendable {
        public let ok: Bool
        public let staged: Bool
        public let captureID: String?
        public let error: String?
        public let needsAppUpload: Bool

        public init(ok: Bool, staged: Bool, captureID: String?, error: String?, needsAppUpload: Bool) {
            self.ok = ok
            self.staged = staged
            self.captureID = captureID
            self.error = error
            self.needsAppUpload = needsAppUpload
        }
    }

    /// 处理一条已解帧的 Native Messaging JSON 消息，返回可回写给扩展的 JSON 数据。
    public static func handle(messageData: Data, containerURL: URL? = WebCaptureStaging.defaultContainerURL()) -> Data {
        let response = process(messageData: messageData, containerURL: containerURL)
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys]
        return (try? encoder.encode(response)) ?? Data(#"{"ok":false,"error":"encode_failed","needsAppUpload":false,"staged":false}"#.utf8)
    }

    /// 处理消息并返回结构化响应（便于主 App/单测直接调用）。
    public static func process(messageData: Data, containerURL: URL? = WebCaptureStaging.defaultContainerURL()) -> Response {
        let decoder = JSONDecoder()
        let payload: WebCapturePayload
        if let envelope = try? decoder.decode(IncomingEnvelope.self, from: messageData),
           let unwrapped = envelope.payload {
            payload = unwrapped
        } else if let direct = try? decoder.decode(WebCapturePayload.self, from: messageData) {
            payload = direct
        } else {
            return Response(ok: false, staged: false, captureID: nil, error: "invalid_payload_json", needsAppUpload: false)
        }

        do {
            let stagedURL = try WebCaptureStaging.stage(payload: payload, containerURL: containerURL)
            return Response(
                ok: true,
                staged: true,
                captureID: stagedURL.deletingPathExtension().lastPathComponent,
                error: nil,
                needsAppUpload: true
            )
        } catch let error as WebCaptureValidationError {
            return Response(ok: false, staged: false, captureID: nil, error: error.message, needsAppUpload: false)
        } catch {
            return Response(ok: false, staged: false, captureID: nil, error: "stage_failed", needsAppUpload: false)
        }
    }

    /// Native Messaging stdio 帧循环（4 字节本机字节序长度前缀 + UTF-8 JSON）。
    public static func runStdioHost(
        input: FileHandle = .standardInput,
        output: FileHandle = .standardOutput
    ) {
        while true {
            let lengthData = input.readData(ofLength: 4)
            guard lengthData.count == 4 else { return }
            let length = lengthData.enumerated().reduce(UInt32(0)) { acc, pair in
                acc | (UInt32(pair.element) << UInt32(pair.offset * 8))
            }
            guard length > 0, length <= 8 * 1024 * 1024 else { return }
            let body = input.readData(ofLength: Int(length))
            guard body.count == Int(length) else { return }
            let reply = handle(messageData: body)
            writeFrame(reply, to: output)
        }
    }

    private static func writeFrame(_ data: Data, to handle: FileHandle) {
        let length = UInt32(data.count)
        let header = Data([
            UInt8(length & 0xFF),
            UInt8((length >> 8) & 0xFF),
            UInt8((length >> 16) & 0xFF),
            UInt8((length >> 24) & 0xFF),
        ])
        handle.write(header)
        handle.write(data)
    }
}
#endif
